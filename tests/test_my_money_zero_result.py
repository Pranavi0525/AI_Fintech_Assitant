"""Regression: a zero-result money answer must still carry its numbers so the number validator can check them."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_my_money import _fresh_category_cache, chat, make  # noqa: E402,F401  (fixture re-exported for autouse)

from test_phase6 import TXNS, env, make_token  # noqa: E402


def test_zero_result_answer_still_has_a_card_with_its_numbers(tmp_path):
    out = chat(make(tmp_path), "how much did I spend on groceries in November")
    assert out["intent"] == "my_money"
    assert out["cards"] and out["cards"][0]["type"] == "money_answer"
    data = out["cards"][0]["data"]
    assert data["total"] == 0 and data["count"] == 0 and data["rows"] == []
    assert data["period_total_spend"] > 0


def test_agent_validator_accepts_a_zero_result_reply(tmp_path):
    pytest.importorskip("langgraph")
    from test_agent import aio, make_ctx
    fake, registry, store, ag = make_ctx(tmp_path)
    fake.on("payments", "GET", "/transactions", env(TXNS))
    fake.on("budget", "POST", "/categorize", lambda req, body: {"category": "Other", "confidence": 0.5})
    store.add_entry(7, "2026-11-03", "debit", 45050, "UPI-SWIGGY-F", None)
    try:
        out = aio(ag.run("how much did I spend on groceries in November", make_token(7)))
        assert out["intent"] == "my_money"
        assert out["agent"]["validation"]["status"] == "ok"
    finally:
        aio(ag.aclose())


def test_no_data_period_reply_carries_the_months_it_quotes():
    from datetime import date

    from src.phase6 import moneyq
    from src.phase7 import numcheck
    txns = moneyq.normalise_sources([], [{"id": 1, "user_id": 7, "entry_date": "2026-11-03", "kind": "debit",
                                          "amount": "450.50", "description": "X", "category": None}], [])
    q = "how much did I spend in March 2025"
    res = moneyq.answer(q, txns, today=date(2026, 11, 30))
    data = {k: v for k, v in res.items() if k not in ("reply_text", "ok", "question", "notes")}
    assert data["data_covers"] == {"from": "2026-11", "to": "2026-11"}
    assert numcheck.validate_numbers(res["reply_text"], [[{"type": "money_answer", "data": data}], None], q)["status"] == "ok"
