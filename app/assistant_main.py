"""
Standalone Phase 4 app on port 8003.

Run from the project root:
    uvicorn app.assistant_main:app --reload --port 8003

To mount the router in another app later, add these two lines there:
    from app.routers import assistant
    app.include_router(assistant.router, prefix="/assistant")
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.routers import assistant
from src.phase4 import config
from src.phase4.llm import get_llm
from src.phase4.retriever import IndexNotBuilt, get_retriever


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.setup_console()
    try:
        r = get_retriever()
        r.embedder   # warm up the embedding model
        print(f"[phase4] index ready: {len(r.chunks)} chunks, backend={r.backend}")
    except IndexNotBuilt as exc:
        print(f"[phase4] WARNING: {exc}")
    except Exception as exc:
        print(f"[phase4] WARNING: could not warm up the index ({type(exc).__name__})")
    print(f"[phase4] LLM mode: {get_llm().mode_label}")
    yield


app = FastAPI(title="Phase 4 - Financial Q&A Assistant (RAG)", version="1.0", lifespan=lifespan,
              description=config.DISCLAIMER)
app.include_router(assistant.router)


@app.get("/health")
def health():
    llm = get_llm()
    try:
        r = get_retriever()
        index = {"index_ready": True, "index_size": len(r.chunks), "documents": len(r.sources_summary()),
                 "embedding_model": r.meta["model"], "embedding_backend": r.meta["backend"]}
    except IndexNotBuilt as exc:
        index = {"index_ready": False, "detail": str(exc), "index_size": 0, "documents": 0,
                 "embedding_model": config.EMBED_MODEL, "embedding_backend": None}
    return {"status": "ok", "phase": 4, "llm_mode": llm.mode_label, **index, "disclaimer": config.DISCLAIMER}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.assistant_main:app", host="127.0.0.1", port=8003)