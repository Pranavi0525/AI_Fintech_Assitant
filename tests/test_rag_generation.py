"""Phase 4 generation guards: heading-safe passages, one retry when citations are missing, knowledge numbers validated."""
import pytest

from src.phase4 import rag

CHUNK = {"chunk_id": "c1", "title": "Mutual Funds", "source": "amfi", "file_name": "f.pdf", "page": 6, "page_end": 6,
         "doc_date": None, "url": None, "dense_score": 0.7,
         "text": "Liquid / Overnight / Money\nMarket Funds: These funds invest in very short-term instruments and focus on "
                 "safety and liquidity. They are ideal for parking surplus money."}


class FakeRetriever:
    backend = "fake"

    def search(self, q, k=5, source=None, mode="hybrid"):
        return [dict(CHUNK)]

    def scope_note(self):
        return ""


class FakeLLM:
    available = True
    mode_label = "fake"

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    def chat(self, messages, **kw):
        self.calls += 1
        return self.replies.pop(0)


@pytest.fixture(autouse=True)
def _open_gate(monkeypatch):
    monkeypatch.setattr(rag, "_gate", lambda *a, **k: None)
    monkeypatch.setattr(rag, "_gap_check", lambda *a, **k: None)
    monkeypatch.setattr(rag, "rewrite_query", lambda q, h, l: (q, "none"))


def test_best_sentences_keeps_wrapped_headings():
    out = rag._best_sentences(CHUNK["text"], "liquid fund parking money")
    assert out.startswith("Liquid / Overnight / Money Market Funds:")


def test_missing_citations_trigger_one_retry_then_answer():
    llm = FakeLLM("Liquid funds are ideal for parking surplus money.",
                  "Liquid funds are ideal for parking surplus money [1].")
    out = rag.answer_question("which fund for parking money", retriever=FakeRetriever(), llm=llm)
    assert llm.calls == 2 and out["mode"] == "generated" and out["citations"]


def test_still_no_citations_falls_back_to_retrieval_only():
    llm = FakeLLM("no markers here", "still none")
    out = rag.answer_question("which fund for parking money", retriever=FakeRetriever(), llm=llm)
    assert llm.calls == 2 and out["mode"] == "retrieval-only"
    assert out["fallback_reason"] == "generated answer rejected: no_valid_citations"


def test_knowledge_reply_numbers_pass_the_agent_validator():
    from src.phase6.agent import validate_numbers
    reply = {"reply_text": "Equity Savings Fund: equity minimum 65%, debt minimum 10%, tenure 5 to 30 years.",
             "citations": [{"snippet": "Equity Savings Fund: Investment in equity [truncated]"}], "cards": []}
    assert validate_numbers(reply["reply_text"], [reply["cards"], reply["citations"]])["status"] == "unsupported_numbers"
    assert validate_numbers(reply["reply_text"], [reply["cards"], reply["citations"], reply["reply_text"]])["status"] == "ok"
