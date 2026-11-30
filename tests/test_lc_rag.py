"""LangChain + Chroma retrieval tests. Use a fake offline embedder, so no model download is needed."""
import hashlib
import numpy as np
import pytest

pytest.importorskip("langchain_chroma")
pytest.importorskip("rank_bm25")

from langchain_core.embeddings import Embeddings

from src.phase4.lc_rag import LCRetriever, HybridRetriever


class FakeEmb(Embeddings):
    """Hashed bag-of-words vectors: deterministic, shares words => similar."""
    D = 256

    def _v(self, t):
        v = np.zeros(self.D, dtype=np.float32)
        for w in t.lower().split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % self.D] += 1
        n = np.linalg.norm(v)
        return (v / n if n else v).tolist()

    def embed_documents(self, texts):
        return [self._v(t) for t in texts]

    def embed_query(self, text):
        return self._v(text)


class FlipRerank:
    name = "stub"

    def score(self, query, texts):           # prefers texts containing 'riskometer'
        return [10.0 if "riskometer" in t.lower() else 0.0 for t in texts]


def chunk(i, source, text, title="Doc"):
    return {"chunk_id": f"{source}-{i:04d}", "text": text, "page": i, "page_end": i, "section": None,
            "source": source, "title": title, "file_name": f"{source}.pdf", "doc_date": "unknown", "url": None, "n_words": len(text.split())}


CH = [chunk(1, "amfi", "A riskometer shows the risk level of a mutual fund scheme from low to very high."),
      chunk(2, "rbi", "The ombudsman scheme handles complaints about banks and regulated entities."),
      chunk(3, "npci", "UPI allows instant interbank transfers using a virtual payment address."),
      chunk(4, "sebi", "Investors can verify intermediaries using the SEBI check tool.")]


@pytest.fixture()
def r(tmp_path):
    return LCRetriever(embeddings=FakeEmb(), reranker=FlipRerank(), chroma_dir=tmp_path / "c", chunks=CH)


def test_dense_and_hybrid_find_the_right_chunk(r):
    for mode in ("lc_dense", "lc_hybrid"):
        h = r.search("what does a riskometer show", k=3, mode=mode)
        assert h[0]["source"] == "amfi" and h[0]["rank"] == 1 and "dense_score" in h[0]


def test_rerank_reorders_and_reports_scores(r):
    h = r.search("complaints about banks and risk", k=4, mode="lc_rerank")
    assert h[0]["chunk_id"] == "amfi-0001" and "rerank_score" in h[0]


def test_default_mode_names_from_rag_py_work(r):
    assert r.search("UPI transfers", k=2, mode="hybrid")[0]["source"] == "npci"
    assert r.search("UPI transfers", k=2, mode="dense")[0]["source"] == "npci"


def test_source_filter(r):
    hs = r.search("transfers risk complaints", k=4, source="rbi", mode="lc_hybrid")
    assert hs and all(h["source"] == "rbi" for h in hs)


def test_index_persists_and_is_reused(tmp_path):
    a = LCRetriever(embeddings=FakeEmb(), chroma_dir=tmp_path / "c", chunks=CH)
    b = LCRetriever(embeddings=FakeEmb(), chroma_dir=tmp_path / "c", chunks=CH)
    assert b.vs._collection.count() == 4
    c2 = LCRetriever(embeddings=FakeEmb(), chroma_dir=tmp_path / "c", chunks=CH[:3])   # chunks changed => rebuilt
    assert c2.vs._collection.count() == 3


def test_is_a_langchain_retriever(r):
    from langchain_core.retrievers import BaseRetriever
    hr = HybridRetriever(vectorstore=r.vs, chunks=r.chunks, bm25=r.bm25, k=2)
    assert isinstance(hr, BaseRetriever)
    docs = hr.invoke("riskometer")
    assert docs and docs[0].metadata["chunk_id"] == "amfi-0001"


def test_existing_pipeline_runs_on_top(r):
    from src.phase4.rag import answer_question
    out = answer_question("What does a riskometer show?", retriever=r, use_llm=False, retrieval_mode="lc_hybrid")
    assert out["outcome"] in ("answered", "refused_not_found")
    assert "retrieved_chunk_ids" in out
