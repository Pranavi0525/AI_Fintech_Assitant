"""Phase 7 tests: SFT data, number checker parity, explainer service and the end-to-end chain (all mocked)."""
import json
import random
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fastapi.testclient import TestClient  # noqa: E402

from src.phase7 import numcheck, sft_data  # noqa: E402
from src.phase7.llm_service import create_app, make_explainer  # noqa: E402


@pytest.fixture(scope="module")
def splits():
    return sft_data.make_splits(n_train=150, n_val=30, n_test=30, seed=3)


def test_every_teacher_target_passes_the_number_validator(splits):
    for rows in splits.values():
        for r in rows:
            v = numcheck.validate_numbers(r["messages"][-1]["content"], r["data"], r["question"])
            assert v["status"] == "ok", (r["intent"], v["unsupported"], r["messages"][-1]["content"])
            assert v["checked"] > 0 or r["intent"] == "investment_reco"


def test_an_invented_number_is_caught(splits):
    r = splits["test"][0]
    bad = r["messages"][-1]["content"] + " You will also save ₹9,87,654."
    assert numcheck.validate_numbers(bad, r["data"], r["question"])["status"] == "unsupported_numbers"


def test_numcheck_behaves_exactly_like_the_agent_validator(splits):
    agent = pytest.importorskip("src.phase6.agent")
    rng = random.Random(1)
    for r in splits["test"] + splits["val"]:
        good = r["messages"][-1]["content"]
        broken = good.replace("₹", "₹7", 1)  # corrupts the first amount
        for text in (good, broken, good + " Also 42 and 3.14."):
            assert numcheck.validate_numbers(text, r["data"], r["question"]) == \
                   agent.validate_numbers(text, r["data"], r["question"])
    assert rng  # keep rng referenced; sampling above is deterministic


def test_splits_are_disjoint_sized_and_deterministic(splits):
    assert [len(splits[k]) for k in ("train", "val", "test")] == [150, 30, 30]
    key = lambda r: json.dumps([r["intent"], r["question"], r["data"]], sort_keys=True)  # noqa: E731
    sets = {k: {key(r) for r in v} for k, v in splits.items()}
    assert not (sets["train"] & sets["test"]) and not (sets["train"] & sets["val"]) and not (sets["val"] & sets["test"])
    again = sft_data.make_splits(n_train=150, n_val=30, n_test=30, seed=3)
    assert again["test"][0]["messages"] == splits["test"][0]["messages"]
    assert {r["intent"] for r in splits["train"]} == {"loan_emi", "investment_reco", "budget_help"}


def test_compact_only_rounds_never_invents_and_prompts_hold_whole_rupees():
    from src.phase6 import loan
    card = {**loan.calculate("home", 1_000_000, 9, 60, extra_monthly=2000, include_schedule=True), "href": "/loan"}
    small = sft_data.compact("loan_emi", [card])
    allowed: list[float] = []
    numcheck.collect_allowed(card, allowed)
    mine: list[float] = []
    numcheck.collect_allowed(small, mine)
    assert all(any(abs(a - m) <= 0.5 for a in allowed) for m in mine)
    assert "yearly" not in json.dumps(small) and "schedule" not in json.dumps(small)
    assert isinstance(small["summary"]["emi"], int) and isinstance(small["summary"]["total_interest"], int)
    b = sft_data.compact("budget_help", [{"month": "2026-06", "alerts": [], "summary": {
        "total_income": 120000.0, "total_spend": 75976.7, "net_saved": 44023.3, "savings_rate_pct": 36.686,
        "spend_by_category": [{"category": "Health", "amount": 21369.39, "share_pct": 28.1389}]}}])
    assert b["summary"]["spend_by_category"][0] == {"category": "Health", "amount": 21369, "share_pct": 28.1}
    assert b["summary"]["savings_rate_pct"] == 36.7


def test_indian_rupee_format_and_deficit_never_quotes_a_negative():
    assert sft_data.inr(1234567) == "₹12,34,567" and sft_data.inr(999) == "₹999" and sft_data.inr(100000) == "₹1,00,000"
    data = {"month": "2026-05", "alert_count": 0, "forecast": {},
            "summary": {"total_income": 45000.0, "total_spend": 47000.0, "net_saved": -2000.0,
                        "savings_rate_pct": -4.44, "spend_by_category": []}}
    text = sft_data.teacher("budget_help", data, "How much did I save?")
    assert "nothing was left to save" in text and "2,000" not in text.replace("45,000", "").replace("47,000", "")


def test_teacher_declines_advice_questions():
    data = sft_data.gen_invest(random.Random(5))
    text = sft_data.teacher("investment_reco", data, "Which fund should I buy?")
    assert text.startswith("I can't tell you what to buy") and "not licensed investment advice" in text


# ---------------------------------------------------------------- the service (Ollama mocked)
def _ollama(reply_fn):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "finavatar-qwen:latest"}]})
        body = json.loads(request.content)
        assert body["options"]["temperature"] == 0 and body["stream"] is False
        user = body["messages"][1]["content"]
        data = json.loads(user.split("Data (JSON):\n", 1)[1])
        question = user.split("\n", 1)[0].removeprefix("Question: ")
        return httpx.Response(200, json={"message": {"role": "assistant", "content": reply_fn(data, question)}})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _loan_card(extra=0):
    from src.phase6 import loan
    return {**loan.calculate("personal", 500_000, 11, 36, extra_monthly=extra, include_schedule=False), "href": "/loan"}


def test_service_returns_validated_text_and_prompt_matches_training_shape():
    seen = {}

    def perfect(data, question):
        seen["data"] = data
        return sft_data.teacher("loan_emi", data, question)

    c = TestClient(create_app(_ollama(perfect)))
    r = c.post("/explain", json={"intent": "loan_emi", "question": "Explain this loan result.", "data": [_loan_card()]})
    assert r.status_code == 200 and r.json()["validation"]["status"] == "ok" and "EMI" in r.json()["text"]
    assert set(seen["data"]) == {"loan_type", "annual_rate_pct", "tenure_months", "summary", "prepayment"}
    assert c.get("/health").json()["model_installed"] is True


def test_service_rejects_unknown_intents_and_extra_fields_and_reports_model_down():
    c = TestClient(create_app(_ollama(lambda d, q: "x")))
    assert c.post("/explain", json={"intent": "payments", "question": "q", "data": []}).status_code == 422
    assert c.post("/explain", json={"intent": "loan_emi", "question": "q", "data": [], "token": "abc"}).status_code == 422

    def down(request):
        raise httpx.ConnectError("refused")
    dead = TestClient(create_app(httpx.AsyncClient(transport=httpx.MockTransport(down))))
    assert dead.post("/explain", json={"intent": "loan_emi", "question": "q", "data": [_loan_card()]}).status_code == 503
    assert dead.get("/health").json()["ollama"] is False


def test_explainer_adapter_returns_none_on_any_failure():
    import asyncio

    def boom(request):
        raise httpx.ConnectError("refused")
    ex = make_explainer("http://x", client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    assert asyncio.run(ex({"intent": "loan_emi", "question": "q", "data": []})) is None


# ---------------------------------------------------------------- end to end: agent -> adapter -> service -> (mock) model
pytest.importorskip("langgraph")
from test_agent import aio, make_ctx, run  # noqa: E402


@pytest.mark.parametrize("model_reply, expect", [
    (lambda d, q: sft_data.teacher("loan_emi", d, q), "llm"),
    (lambda d, q: "Your EMI is ₹12,345 and you will save ₹7,77,777.", "template"),
])
def test_agent_uses_model_text_only_when_numbers_validate(tmp_path, model_reply, expect):
    service = create_app(_ollama(model_reply))
    transport = httpx.ASGITransport(app=service)
    explainer = make_explainer("http://svc", client=httpx.AsyncClient(transport=transport))
    fake, registry, store, ag = make_ctx(tmp_path, explainer)
    try:
        out = run(ag, "If I take a 10 lakh loan at 9% interest for 5 years, what will my EMI be?", None)
        assert out["agent"]["answer_source"] == expect
        if expect == "template":
            assert "12,345" not in out["reply_text"]
    finally:
        aio(ag.aclose())
