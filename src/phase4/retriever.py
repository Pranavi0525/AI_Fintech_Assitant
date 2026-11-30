"""
Hybrid retrieval: NumPy cosine (dense) + BM25, merged by reciprocal rank fusion.

    from src.phase4.retriever import get_retriever
    r = get_retriever()
    hits = r.search("What is the DEA Fund?", k=5, source=None, mode="hybrid")

Every hit is the chunk dict plus: score (RRF), dense_score (cosine), bm25_score, rank.
mode: "hybrid" | "dense" | "bm25".
"""
from __future__ import annotations

import json
import pickle
import re
import threading

import numpy as np

from . import config
from .index import SimpleBM25, chunk_ids_hash, load_embedder, make_bm25, tokenize


class IndexNotBuilt(FileNotFoundError):
    pass


class Retriever:
    def __init__(self):
        for p in (config.CHUNKS_FILE, config.EMB_FILE, config.BM25_FILE, config.INDEX_META_FILE):
            if not p.exists():
                raise IndexNotBuilt(f"{p.name} not found. Run: python -m src.phase4.ingest  then  python -m src.phase4.index")
        self.chunks = [json.loads(l) for l in config.CHUNKS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.meta = json.loads(config.INDEX_META_FILE.read_text(encoding="utf-8"))
        self.emb = np.load(config.EMB_FILE)
        if len(self.chunks) != self.emb.shape[0] or chunk_ids_hash(self.chunks) != self.meta.get("chunk_ids_sha1"):
            raise IndexNotBuilt("The index is out of date (chunks.jsonl changed). Re-run: python -m src.phase4.index")
        with open(config.BM25_FILE, "rb") as f:
            bm = pickle.load(f)
        self.bm25, _ = make_bm25(bm["tokenized"])
        self.backend = self.meta["backend"]
        self.by_id = {c["chunk_id"]: c for c in self.chunks}
        self.source_arr = np.array([c["source"] for c in self.chunks])
        self._embedder = None
        self._lock = threading.Lock()

    @property
    def embedder(self):
        if self._embedder is None:
            with self._lock:
                if self._embedder is None:
                    self._embedder = load_embedder(self.meta)
        return self._embedder

    @property
    def source_names(self) -> list[str]:
        return sorted(set(self.source_arr.tolist()))

    def search(self, query: str, k: int = config.TOP_K, source: str | None = None,
               mode: str = "hybrid", candidates: int = config.CANDIDATES) -> list[dict]:
        qv = self.embedder.embed_query(query)
        dense_all = self.emb @ qv
        mask = (self.source_arr == source.lower()) if source else None
        neg = -1e9
        d = np.where(mask, dense_all, neg) if mask is not None else dense_all

        q_tokens = tokenize(query)
        b_all = np.asarray(self.bm25.get_scores(q_tokens), dtype=float) if q_tokens else np.zeros(len(self.chunks))
        b = np.where(mask, b_all, neg) if mask is not None else b_all

        d_order = [int(i) for i in np.argsort(-d)[:candidates] if d[i] > neg / 2]
        b_order = [int(i) for i in np.argsort(-b)[:candidates] if b[i] > 0]

        fused: dict[int, float] = {}
        if mode in ("hybrid", "dense"):
            for r, i in enumerate(d_order):
                fused[i] = fused.get(i, 0.0) + 1.0 / (config.RRF_K + r + 1)
        if mode in ("hybrid", "bm25"):
            for r, i in enumerate(b_order):
                fused[i] = fused.get(i, 0.0) + 1.0 / (config.RRF_K + r + 1)
        if mode == "dense":
            ranked = d_order[:k]
        elif mode == "bm25":
            ranked = b_order[:k]
        else:
            ranked = sorted(fused, key=lambda i: -fused[i])[:k]

        hits = []
        for r, i in enumerate(ranked, 1):
            h = dict(self.chunks[i])
            h.update(score=round(float(fused.get(i, 0.0)), 5), dense_score=round(float(dense_all[i]), 4),
                     bm25_score=round(float(b_all[i]), 3), rank=r)
            hits.append(h)
        return hits

    def sources_summary(self) -> list[dict]:
        docs: dict = {}
        for c in self.chunks:
            d = docs.setdefault(c["file_name"], {
                "source": c["source"], "title": c["title"], "file_name": c["file_name"],
                "date": c.get("doc_date") or "unknown", "date_source": c.get("date_source"),
                "url": c.get("url"), "n_chunks": 0, "max_page": None})
            d["n_chunks"] += 1
            if c.get("page_end"):
                d["max_page"] = max(d["max_page"] or 0, c["page_end"])
        return sorted(docs.values(), key=lambda d: (d["source"], d["file_name"]))

    def scope_note(self) -> str:
        docs = self.sources_summary()
        return f"My knowledge base currently holds {len(docs)} document(s) from: {', '.join(self.source_names)}."


_PRONOUN_RE = re.compile(r"\b(it|its|this|that|these|those|they|them|their|he|she|his|her|the same|such)\b", re.I)
_FOLLOWUP_RE = re.compile(r"^\s*(and|also|what about|how about|then|so|but)\b", re.I)


def rewrite_query(question: str, history: list[dict] | None, llm=None) -> tuple[str, str]:
    """Make a follow-up question standalone. Returns (query, method) with method none | llm | heuristic."""
    last_user = next((t["content"] for t in reversed(history or [])
                      if t.get("role") == "user" and t.get("content")), None)
    if not last_user:
        return question, "none"
    if not (_PRONOUN_RE.search(question) or _FOLLOWUP_RE.match(question)):
        return question, "none"
    if llm is not None and getattr(llm, "available", False):
        try:
            convo = "\n".join(f"{t['role']}: {t['content'][:300]}" for t in (history or [])[-6:])
            out = llm.chat([
                {"role": "system", "content": "Rewrite the user's last question as one standalone question, using the chat history to resolve pronouns. Output only the question."},
                {"role": "user", "content": f"Chat history:\n{convo}\n\nLast question: {question}"},
            ], max_tokens=80).strip().strip('"')
            if 3 <= len(out.split()) <= 60:
                return out, "llm"
        except Exception:
            pass
    return f"{last_user} {question}", "heuristic"


_singleton: Retriever | None = None
_singleton_lock = threading.Lock()


def get_retriever() -> Retriever:
    global _singleton
    if _singleton is None:
        with _singleton_lock:
            if _singleton is None:
                _singleton = Retriever()
    return _singleton