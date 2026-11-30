"""
Phase 4 router. Mount it in any FastAPI app:

    from app.routers import assistant
    app.include_router(assistant.router, prefix="/assistant")

Endpoints: POST /ask, POST /retrieve, GET /sources
"""
from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.phase4 import config
from src.phase4.rag import answer_question
from src.phase4.retriever import IndexNotBuilt, get_retriever

router = APIRouter(tags=["phase4-assistant"])


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=2000)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=1000)
    history: List[ChatTurn] = Field(default_factory=list, max_length=20)
    source: Optional[str] = Field(None, description="Restrict to one source folder, e.g. rbi")
    top_k: int = Field(5, ge=1, le=10)


class Citation(BaseModel):
    n: int
    chunk_id: str
    title: str
    source: str
    file_name: str
    date: str
    page: Optional[str] = None
    url: Optional[str] = None
    label: str
    snippet: str


class AskResponse(BaseModel):
    answer: str
    citations: List[Citation]
    intent: str
    suggested_module: Optional[str] = None
    mode: str
    outcome: str
    latency_ms: float
    retrieved_chunk_ids: List[str]
    rewritten_query: Optional[str] = None
    best_dense_score: Optional[float] = None
    fallback_reason: Optional[str] = None
    disclaimer: str


class RetrieveRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=1000)
    source: Optional[str] = None
    top_k: int = Field(5, ge=1, le=20)
    mode: Literal["hybrid", "dense", "bm25"] = "hybrid"


def _retriever():
    try:
        return get_retriever()
    except IndexNotBuilt as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def _check_source(r, source: Optional[str]) -> None:
    if source and source.lower() not in r.source_names:
        raise HTTPException(status_code=400, detail=f"Unknown source '{source}'. Indexed sources: {r.source_names}")


@router.post("/ask", response_model=AskResponse)
def ask(req: AskRequest):
    r = _retriever()
    _check_source(r, req.source)
    out = answer_question(req.question, history=[t.model_dump() for t in req.history],
                          source=req.source, k=req.top_k, retriever=r)
    return out


@router.post("/retrieve")
def retrieve(req: RetrieveRequest):
    r = _retriever()
    _check_source(r, req.source)
    hits = r.search(req.query, k=req.top_k, source=req.source, mode=req.mode)
    return {"query": req.query, "mode": req.mode, "disclaimer": config.DISCLAIMER,
            "results": [{"rank": h["rank"], "chunk_id": h["chunk_id"], "score": h["score"],
                         "dense_score": h["dense_score"], "bm25_score": h["bm25_score"], "source": h["source"],
                         "title": h["title"], "date": h.get("doc_date"), "page": h.get("page"),
                         "text": h["text"]} for h in hits]}


@router.get("/sources")
def sources():
    r = _retriever()
    docs = r.sources_summary()
    return {"n_documents": len(docs), "n_chunks": len(r.chunks), "documents": docs, "disclaimer": config.DISCLAIMER}