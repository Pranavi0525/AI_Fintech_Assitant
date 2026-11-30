"""
Build the search index.

Run: python -m src.phase4.index

Outputs (data\processed\rag\):
  embeddings.npy   float32, L2-normalised, one row per chunk (cosine = dot product)
  bm25.pkl         pickled tokenised corpus; the BM25 object is rebuilt at load time
                   (under 1 s) to avoid pickle class-path problems
  index_meta.json  backend, model, dimensions, chunk-id hash, timings
Chunk metadata is chunks.jsonl (written by ingest.py).

Pure-Python / NumPy fallbacks (Python 3.14 may lack wheels for fastembed's
dependencies): SimpleBM25 replaces rank-bm25, LsaEmbedder replaces fastembed.
"""
from __future__ import annotations

import hashlib
import json
import math
import pickle
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone

import numpy as np

from . import config

try:
    from rank_bm25 import BM25Okapi
except Exception:   # not installed or no wheel: use SimpleBM25 below
    BM25Okapi = None

STOPWORDS = set("""a an and are as at be but by can could do does did for from has have how i if in into is it its
me my of on or our so than that the their them then there these they this those to was we were what when where which
who whom why will with would you your about also any been being both each more most other some such only very""".split())
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokenize(text: str) -> list[str]:
    t = text.lower().replace("risk-o-meter", "riskometer").replace("risk o meter", "riskometer")
    return [_stem(w) for w in _TOKEN_RE.findall(t) if w not in STOPWORDS and len(w) > 1]


def embed_text(c: dict) -> str:
    """What is embedded: the title and section give each chunk its context."""
    return f"{c['title']}. {c.get('section') or ''}\n{c['text']}"


def bm25_text(c: dict) -> str:
    return f"{c['title']} {c.get('section') or ''} {c['text']}"


def chunk_ids_hash(chunks: list[dict]) -> str:
    return hashlib.sha1("\n".join(c["chunk_id"] for c in chunks).encode()).hexdigest()


def _l2(a: np.ndarray) -> np.ndarray:
    return a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-12)


class SimpleBM25:
    """Pure-Python Okapi BM25 (fallback when rank-bm25 is unavailable)."""

    def __init__(self, corpus: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b, self.n = k1, b, len(corpus)
        self.doc_len = np.array([len(d) for d in corpus], dtype=float)
        self.avgdl = float(self.doc_len.mean()) if self.n else 0.0
        self.tf = [Counter(d) for d in corpus]
        df: Counter = Counter()
        for d in corpus:
            df.update(set(d))
        self.idf = {t: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def get_scores(self, query: list[str]) -> np.ndarray:
        scores = np.zeros(self.n)
        for t in set(query):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, tf in enumerate(self.tf):
                f = tf.get(t)
                if f:
                    scores[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.doc_len[i] / self.avgdl))
        return scores


def make_bm25(tokenized: list[list[str]]):
    if BM25Okapi is not None:
        try:
            return BM25Okapi(tokenized), "rank_bm25"
        except Exception:
            pass
    return SimpleBM25(tokenized), "simple"


# ------------------------------------------------------------------ embedders
class FastEmbedder:
    backend = "fastembed"
    name = config.EMBED_MODEL

    def __init__(self):
        from fastembed import TextEmbedding   # ONNX runtime, CPU only
        config.MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.model = TextEmbedding(model_name=config.EMBED_MODEL, cache_dir=str(config.MODEL_CACHE_DIR))

    def embed_passages(self, texts: list[str]) -> np.ndarray:
        out, bs, t0 = [], config.EMBED_BATCH, time.perf_counter()
        n_batches = math.ceil(len(texts) / bs)
        for bi, i in enumerate(range(0, len(texts), bs), 1):
            out.extend(self.model.embed(texts[i:i + bs], batch_size=bs))
            if bi == 1 or bi % 10 == 0 or bi == n_batches:
                print(f"[index]   batch {bi}/{n_batches} ({time.perf_counter() - t0:.1f}s)")
        return _l2(np.asarray(out, dtype=np.float32))

    def embed_query(self, q: str) -> np.ndarray:
        # bge-small-en-v1.5 works well without the query instruction prefix
        v = np.asarray(next(iter(self.model.embed([q]))), dtype=np.float32)
        return v / max(float(np.linalg.norm(v)), 1e-12)


class LsaEmbedder:
    """NumPy-only fallback: TF-IDF followed by truncated SVD. Much weaker than bge-small."""
    backend = "lsa"
    name = "lsa-fallback (TF-IDF + SVD, NumPy only)"

    def __init__(self):
        self.vocab, self.idf, self.proj = {}, None, None

    def _vec(self, tokens: list[str]) -> np.ndarray:
        v = np.zeros(len(self.vocab), dtype=np.float32)
        for t, c in Counter(tokens).items():
            j = self.vocab.get(t)
            if j is not None:
                v[j] = (1 + math.log(c)) * self.idf[j]
        return v

    def fit(self, texts: list[str]) -> np.ndarray:
        docs = [tokenize(t) for t in texts]
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        terms = [t for t, c in df.most_common(config.LSA_MAX_VOCAB) if c >= 2]
        self.vocab = {t: i for i, t in enumerate(terms)}
        n = len(docs)
        self.idf = np.array([math.log((1 + n) / (1 + df[t])) + 1.0 for t in terms], dtype=np.float32)
        X = _l2(np.vstack([self._vec(d) for d in docs]))
        _, _, vt = np.linalg.svd(X, full_matrices=False)
        k = max(2, min(config.LSA_DIM, vt.shape[0]))
        self.proj = vt[:k].T.astype(np.float32)
        return _l2(X @ self.proj)

    def embed_query(self, q: str) -> np.ndarray:
        v = self._vec(tokenize(q))
        v = v / max(float(np.linalg.norm(v)), 1e-12)
        return _l2((v @ self.proj)[None, :])[0]

    def save(self, path) -> None:
        with open(path, "wb") as f:
            pickle.dump({"vocab": self.vocab, "idf": self.idf, "proj": self.proj}, f)

    @classmethod
    def load(cls, path) -> "LsaEmbedder":
        with open(path, "rb") as f:
            d = pickle.load(f)
        e = cls()
        e.vocab, e.idf, e.proj = d["vocab"], d["idf"], d["proj"]
        return e


def load_embedder(meta: dict):
    if meta.get("backend") == "fastembed":
        return FastEmbedder()
    return LsaEmbedder.load(config.LSA_FILE)


# ------------------------------------------------------------------ build
def build() -> int:
    config.setup_console()
    config.set_seed()
    config.ensure_dirs()
    if not config.CHUNKS_FILE.exists():
        print(f"[index] {config.CHUNKS_FILE} not found. Run: python -m src.phase4.ingest")
        return 1
    chunks = [json.loads(l) for l in config.CHUNKS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not chunks:
        print("[index] chunks.jsonl is empty.")
        return 1
    print(f"[index] {len(chunks)} chunks loaded")
    t_all = time.perf_counter()
    texts = [embed_text(c) for c in chunks]

    X, backend, t_embed = None, None, 0.0
    if config.EMBED_BACKEND != "lsa":
        try:
            t0 = time.perf_counter()
            print(f"[index] loading {config.EMBED_MODEL} (first run downloads about 130 MB)")
            emb = FastEmbedder()
            print(f"[index] model ready in {time.perf_counter() - t0:.1f}s; embedding...")
            t0 = time.perf_counter()
            X = emb.embed_passages(texts)
            t_embed = time.perf_counter() - t0
            backend = "fastembed"
        except Exception as exc:
            print(f"[index] WARNING: fastembed unavailable ({type(exc).__name__}: {str(exc)[:160]})")
            print("[index] WARNING: falling back to the weaker NumPy LSA embedder.")
    if X is None:
        t0 = time.perf_counter()
        lsa = LsaEmbedder()
        X = lsa.fit(texts)
        lsa.save(config.LSA_FILE)
        t_embed = time.perf_counter() - t0
        backend = "lsa"
    np.save(config.EMB_FILE, X.astype(np.float32))
    print(f"[index] embeddings {X.shape} saved in {t_embed:.1f}s ({1000 * t_embed / len(chunks):.1f} ms/chunk)")

    t0 = time.perf_counter()
    tokenized = [tokenize(bm25_text(c)) for c in chunks]
    _, bm25_backend = make_bm25(tokenized)
    with open(config.BM25_FILE, "wb") as f:
        pickle.dump({"tokenized": tokenized, "backend": bm25_backend}, f)
    print(f"[index] BM25 ({bm25_backend}) built in {time.perf_counter() - t0:.2f}s")

    meta = {
        "backend": backend,
        "model": config.EMBED_MODEL if backend == "fastembed" else LsaEmbedder.name,
        "dim": int(X.shape[1]),
        "n_chunks": len(chunks),
        "chunk_ids_sha1": chunk_ids_hash(chunks),
        "bm25_backend": bm25_backend,
        "seed": config.SEED,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "embed_seconds": round(t_embed, 2),
    }
    config.INDEX_META_FILE.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[index] done in {time.perf_counter() - t_all:.1f}s total. backend={backend}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())