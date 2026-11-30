"""
LangChain + Chroma retrieval for Phase 4 (additive: Phase 4 files are not changed).

Pieces
  FastEmbedLC       LangChain `Embeddings` over the same fastembed bge-small model as the baseline
  build_chroma      persistent Chroma index (cosine) built from data/processed/rag/chunks.jsonl
  HybridRetriever   LangChain `BaseRetriever`: Chroma dense + BM25, fused with RRF,
                    optional cross-encoder rerank (fastembed TextCrossEncoder, ONNX, CPU)
  LCRetriever       adapter with the same interface as Retriever (search, by_id, chunks, meta ...)
                    so rag.answer_question (refusal gate, numeric validator, citations) runs unchanged

Modes for LCRetriever.search(mode=...): "lc_dense" | "lc_hybrid" | "lc_rerank"
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.retrievers import BaseRetriever

from . import config
from .index import bm25_text, embed_text, make_bm25, tokenize

CHROMA_DIR = config.PROCESSED_DIR / "chroma"
COLLECTION = "indian_finance_kb"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
_META_KEYS = ("page", "page_end", "section", "source", "title", "file_name", "doc_date", "url", "n_words")


class FastEmbedLC(Embeddings):
    """Same model as the baseline (BAAI/bge-small-en-v1.5), exposed as a LangChain Embeddings."""

    def __init__(self, model_name: str = config.EMBED_MODEL):
        from fastembed import TextEmbedding
        config.MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.model = TextEmbedding(model_name=model_name, cache_dir=str(config.MODEL_CACHE_DIR))

    @staticmethod
    def _norm(v) -> list[float]:
        a = np.asarray(v, dtype=np.float32)
        return (a / max(float(np.linalg.norm(a)), 1e-12)).tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._norm(v) for v in self.model.embed(texts, batch_size=config.EMBED_BATCH)]

    def embed_query(self, text: str) -> list[float]:
        return self._norm(next(iter(self.model.embed([text]))))


class CrossEncoderReranker:
    """ms-marco MiniLM cross-encoder through fastembed (no PyTorch). Higher score = more relevant."""

    def __init__(self, model_name: str = RERANK_MODEL):
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        config.MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.model = TextCrossEncoder(model_name=model_name, cache_dir=str(config.MODEL_CACHE_DIR))
        self.name = model_name

    def score(self, query: str, texts: list[str]) -> list[float]:
        return [float(s) for s in self.model.rerank(query, texts)]


def load_chunks(path: Path | None = None) -> list[dict]:
    p = path or config.CHUNKS_FILE
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _chunks_hash(chunks: list[dict]) -> str:
    h = hashlib.sha1()
    for c in chunks:
        h.update(c["chunk_id"].encode())
        h.update(embed_text(c).encode())
    return h.hexdigest()


def to_document(c: dict) -> Document:
    meta = {k: c[k] for k in _META_KEYS if c.get(k) is not None}      # Chroma rejects None values
    meta["chunk_id"] = c["chunk_id"]
    return Document(page_content=embed_text(c), metadata=meta, id=c["chunk_id"])


def build_chroma(chunks: list[dict], embeddings: Embeddings, persist_dir: Path | None = None, rebuild: bool = False):
    """Create (or reuse) the persistent Chroma index. Rebuilds automatically when chunks change."""
    from langchain_chroma import Chroma
    persist_dir = Path(persist_dir or CHROMA_DIR)
    stamp = persist_dir / "chunks.sha1"
    want = _chunks_hash(chunks)
    fresh = persist_dir.exists() and stamp.exists() and stamp.read_text().strip() == want
    mk = lambda: Chroma(collection_name=COLLECTION, embedding_function=embeddings, persist_directory=str(persist_dir),
                        collection_metadata={"hnsw:space": "cosine"})
    persist_dir.mkdir(parents=True, exist_ok=True)
    vs = mk()
    if rebuild or not fresh:
        vs.delete_collection()          # drop only our collection (safe while other handles are open)
        vs = mk()
        docs = [to_document(c) for c in chunks]
        for i in range(0, len(docs), 64):
            vs.add_documents(docs[i:i + 64], ids=[d.id for d in docs[i:i + 64]])
        stamp.write_text(want)
    return vs


class HybridRetriever(BaseRetriever):
    """Chroma dense + BM25 -> RRF -> optional cross-encoder rerank. Returns LangChain Documents."""
    vectorstore: Any
    chunks: list
    bm25: Any
    reranker: Any = None
    k: int = config.TOP_K
    candidates: int = config.CANDIDATES
    rrf_k: int = config.RRF_K
    rerank_pool: int = 15
    mode: str = "lc_hybrid"
    source: str | None = None
    dense_scores_all: dict = {}

    def _dense(self, query: str, n: int) -> list[tuple[str, float]]:
        flt = {"source": self.source} if self.source else None
        res = self.vectorstore.similarity_search_with_score(query, k=n, filter=flt)
        return [(d.metadata["chunk_id"], 1.0 - float(dist)) for d, dist in res]      # cosine distance -> similarity

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun | None = None) -> list[Document]:
        n_all = len(self.chunks)
        dense = self._dense(query, n_all)                      # all scores: used for the refusal gate and for fusion
        dscore = dict(dense)
        d_order = [cid for cid, _ in dense[:self.candidates]]
        fused: dict[str, float] = {}
        for r, cid in enumerate(d_order):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (self.rrf_k + r + 1)
        bscore: dict[str, float] = {}
        if self.mode != "lc_dense":
            toks = tokenize(query)
            if toks:
                b = np.asarray(self.bm25.get_scores(toks), dtype=float)
                for i in np.argsort(-b)[:self.candidates]:
                    if b[i] > 0 and (not self.source or self.chunks[int(i)]["source"] == self.source):
                        cid = self.chunks[int(i)]["chunk_id"]
                        bscore[cid] = float(b[i])
                for r, cid in enumerate(sorted(bscore, key=lambda c: -bscore[c])):
                    fused[cid] = fused.get(cid, 0.0) + 1.0 / (self.rrf_k + r + 1)
        by_id = {c["chunk_id"]: c for c in self.chunks}
        ranked = sorted(fused, key=lambda c: -fused[c]) if self.mode != "lc_dense" else d_order
        rr_scores: dict[str, float] = {}
        if self.mode == "lc_rerank" and self.reranker is not None:
            pool = ranked[:self.rerank_pool]
            sc = self.reranker.score(query, [by_id[c]["text"] for c in pool])
            rr_scores = dict(zip(pool, sc))
            ranked = sorted(pool, key=lambda c: -rr_scores[c])
        out = []
        for r, cid in enumerate(ranked[:self.k], 1):
            c = by_id[cid]
            md = {k: c.get(k) for k in c if k != "text"}
            md.update(score=round(fused.get(cid, 0.0), 5), dense_score=round(dscore.get(cid, 0.0), 4),
                      bm25_score=round(bscore.get(cid, 0.0), 3), rank=r)
            if cid in rr_scores:
                md["rerank_score"] = round(rr_scores[cid], 4)
            out.append(Document(page_content=c["text"], metadata=md, id=cid))
        return out


class LCRetriever:
    """Drop-in for src.phase4.retriever.Retriever (same attributes rag.py / evaluate.py use)."""

    def __init__(self, embeddings: Embeddings | None = None, reranker: Any = None, chroma_dir: Path | None = None,
                 chunks: list[dict] | None = None, rebuild: bool = False):
        self.chunks = chunks or load_chunks()
        self.by_id = {c["chunk_id"]: c for c in self.chunks}
        self.embeddings = embeddings or FastEmbedLC()
        self.vs = build_chroma(self.chunks, self.embeddings, chroma_dir, rebuild)
        self.bm25, bm_backend = make_bm25([tokenize(bm25_text(c)) for c in self.chunks])
        self.reranker = reranker
        self.backend = "fastembed"
        self.meta = {"backend": "fastembed", "model": config.EMBED_MODEL, "bm25_backend": bm_backend, "store": "chroma",
                     "reranker": getattr(reranker, "name", None)}

    def search(self, query: str, k: int = config.TOP_K, source: str | None = None, mode: str = "lc_hybrid",
               candidates: int = config.CANDIDATES) -> list[dict]:
        if mode in ("hybrid", "dense"):                     # rag.py passes its own mode names by default
            mode = "lc_" + mode
        if mode == "lc_rerank" and self.reranker is None:
            mode = "lc_hybrid"
        r = HybridRetriever(vectorstore=self.vs, chunks=self.chunks, bm25=self.bm25, reranker=self.reranker, k=k,
                            candidates=candidates, mode=mode, source=source.lower() if source else None)
        hits = []
        for d in r.invoke(query):
            h = dict(self.by_id[d.id])
            h.update({k2: v for k2, v in d.metadata.items() if k2 in ("score", "dense_score", "bm25_score", "rank", "rerank_score")})
            hits.append(h)
        return hits

    def sources_summary(self) -> list[dict]:
        docs: dict = {}
        for c in self.chunks:
            d = docs.setdefault(c["file_name"], {"source": c["source"], "title": c["title"], "file_name": c["file_name"],
                                                 "n_chunks": 0})
            d["n_chunks"] += 1
        return sorted(docs.values(), key=lambda d: (d["source"], d["file_name"]))

    @property
    def source_names(self) -> list[str]:
        return sorted({c["source"] for c in self.chunks})

    def scope_note(self) -> str:
        return f"My knowledge base currently holds {len(self.sources_summary())} document(s) from: {', '.join(self.source_names)}."
