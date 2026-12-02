"""Personalised savings planner (SIMULATED data, illustrative maths). Nothing needs to be running."""
import asyncio
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.phase6 import intent, orchestrator, savings_plan as sp  # noqa: E402
from src.phase6.clients import Registry  # noqa: E402
from src.phase6.store import Store  # noqa: E402
from src.phase7.numcheck import validate_numbers  # noqa: E402
from test_phase6 import Fake, env, make_token  # noqa: E402

TODAY = date(2026, 11, 29)
QUESTION = "Looking at the income suggest me a good savings plan that gives high interest and less tenure period with liquidity"


def tx(d, kind, rupees):
    return {"date": d, "kind": kind, "amount_paise": round(rupees * 100)}


RECORDS = [tx("2026-09-03", "credit", 60000), tx("2026-09-10", "debit", 36000),
           tx("2026-10-03", "credit", 60000), tx("2026-10-09", "debit", 33000),
           tx("2026-11-03", "credit", 60000), tx("2026-11-04", "debit", 9000)]       # November is unfinished


# ---------------------------------------------------------------- maths (independent float checks)
def test_recurring_deposit_matches_an_independent_formula():
    got = float(sp.recurring_deposit_maturity(Decimal(1000), Decimal("6.5"), 12))
    want = sum(1000 * (1 + 0.065 / 4) ** ((12 - k) / 3) for k in range(12))
    assert got == pytest.approx(want, rel=1e-12)


def test_monthly_compounding_matches_an_independent_loop():
    bal = 0.0
    for _ in range(12):
        bal = (bal + 1000) * (1 + 0.063 / 12)
    assert float(sp.monthly_compound_maturity(Decimal(1000), Decimal("6.3"), 12)) == pytest.approx(bal, rel=1e-12)


def test_zero_rate_returns_exactly_what_was_deposited():
    assert sp.monthly_compound_maturity(Decimal(1000), Decimal(0), 12) == 12000
    assert sp.recurring_deposit_maturity(Decimal(1000), Decimal(0), 12) == 12000


# ---------------------------------------------------------------- reading the request
def test_parse_request_only_returns_what_the_user_typed():
    assert sp.parse_request(QUESTION) == {"monthly": None, "tenure_months": None, "rates": {}}
    r = sp.parse_request("I can save Rs 20,000 a month for 6 months, FD at 7.25% and liquid fund 6.8%")
    assert r["monthly"] == 20000 and r["tenure_months"] == 6
    assert r["rates"] == {"recurring_deposit": 7.25, "liquid_fund": 6.8}
    r = sp.parse_request("I can save 1.5 lakh monthly for 2 years; keep 6 months of expenses")
    assert r["monthly"] == 150000 and r["tenure_months"] == 24             # "6 months of expenses" is not a tenure


# ---------------------------------------------------------------- baseline from the user's own records
def test_baseline_averages_complete_months_and_skips_the_unfinished_one():
    b = sp.baseline(RECORDS, TODAY)
    assert b["months"] == ["2026-09", "2026-10"] and b["partial_month_excluded"] is True
    assert (b["avg_income"], b["avg_spend"], b["avg_surplus"], b["savings_rate_pct"]) == (60000.0, 34500.0, 25500.0, 42.5)


def test_baseline_with_no_records_is_none_and_income_may_be_unknown():
    assert sp.baseline([], TODAY) is None
    b = sp.baseline([tx("2026-10-09", "debit", 5000)], TODAY)
    assert b["income_known"] is False and b["savings_rate_pct"] is None


# ---------------------------------------------------------------- the plan
def test_plan_recommends_80_percent_of_surplus_rounded_down_and_sizes_the_emergency_fund():
    p = sp.build_plan(sp.baseline(RECORDS, TODAY))
    assert p["status"] == "ok" and p["monthly_saving"] == {"amount": 20400.0, "source": "recommended", "recommended_share_pct": 80}
    assert p["tenure_months"] == 12 and p["total_deposited"] == 244800.0
    assert p["emergency_fund"]["target"] == 207000.0 and p["emergency_fund"]["months_to_build"] == 11
    assert [o["key"] for o in p["options"]] == ["savings_account", "liquid_fund", "recurring_deposit"]
    for o in p["options"]:
        assert o["rate_low_pct"] <= o["rate_typical_pct"] <= o["rate_high_pct"]
        assert o["maturity_low"] <= o["maturity_typical"] <= o["maturity_high"]
        assert o["maturity_typical"] > p["total_deposited"] and o["interest_typical"] == pytest.approx(o["maturity_typical"] - p["total_deposited"], abs=0.01)
    assert p["primary"] == "liquid_fund"                                    # beats a 3% savings account


def test_user_rates_replace_the_assumed_band_and_are_flagged():
    p = sp.build_plan(sp.baseline(RECORDS, TODAY), None, None, {"recurring_deposit": 8.0})
    rd = {o["key"]: o for o in p["options"]}["recurring_deposit"]
    assert rd["rate_you_set"] is True and rd["rate_low_pct"] == rd["rate_typical_pct"] == rd["rate_high_pct"] == 8.0
    assert p["lock_in_difference"]["rd_is_higher"] is True


def test_no_income_or_tiny_surplus_gives_no_plan_instead_of_a_made_up_one():
    assert sp.build_plan(None)["status"] == "no_surplus"
    broke = sp.baseline([tx("2026-10-01", "credit", 20000), tx("2026-10-02", "debit", 19900)], TODAY)
    assert sp.build_plan(broke)["status"] == "no_surplus"
    assert sp.build_plan(sp.baseline([tx("2026-10-09", "debit", 5000)], TODAY))["status"] == "no_surplus"


def test_amount_the_user_names_is_used_but_flagged_when_above_surplus_and_tenure_is_clamped():
    p = sp.build_plan(sp.baseline(RECORDS, TODAY), 40000, 120)
    codes = {w["code"] for w in p["warnings"]}
    assert codes == {"requested_above_surplus", "tenure_adjusted"}
    assert p["monthly_saving"]["source"] == "you_named" and p["tenure_months"] == sp.MAX_TENURE
    assert sp.build_plan(None, 1)["warnings"] == [{"code": "amount_ignored"}]       # below the model's minimum


# ---------------------------------------------------------------- routing
def test_savings_plan_router_and_textbook_questions():
    assert intent.route(QUESTION).intent == "savings_plan"
    assert intent.route("where should I park my surplus money").intent == "savings_plan"
    for q in ("what is a liquid fund", "what is the interest rate on a fixed deposit", "which fixed deposit has the highest interest rate",
              "explain the difference between a fixed deposit and a recurring deposit"):
        assert intent.route(q).intent == "knowledge_qa", q
    assert intent.route("how can I save more").intent == "budget_help"
    assert intent.route("how much did I spend on food last month").intent == "my_money"
    assert intent.evaluate(verbose=False) == 100.0


# ---------------------------------------------------------------- chat path (mocked services)
TXNS_EMPTY = {"items": [], "total": 0, "limit": 100, "offset": 0}


def make(tmp_path, entries=True):
    fake = Fake()
    fake.on("payments", "GET", "/transactions", env(TXNS_EMPTY))
    registry = Registry(transport=httpx.MockTransport(fake.handle))
    store = Store(tmp_path / "gw.db")
    if entries:
        for d, k, paise in (("2026-09-03", "credit", 6000000), ("2026-09-10", "debit", 3600000),
                            ("2026-10-03", "credit", 6000000), ("2026-10-09", "debit", 3300000)):
            store.add_entry(7, d, k, paise, "SALARY" if k == "credit" else "SPEND", None)
        store.add_entry(8, "2026-10-03", "credit", 99900000000, "OTHER USER", None)     # never visible to user 7
    return fake, registry, store


def chat(ctx, msg, token="default"):
    _, registry, store = ctx
    token = make_token(7) if token == "default" else token
    return asyncio.run(orchestrator.handle_chat(msg, [], token, registry=registry, store=store))


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(orchestrator, "_today", lambda: TODAY)


def test_chat_builds_a_plan_from_the_users_own_records_and_every_number_is_in_the_card(tmp_path):
    out = chat(make(tmp_path), QUESTION)
    card = out["cards"][0]
    assert out["intent"] == "savings_plan" and card["type"] == "savings_plan"
    assert card["data"]["monthly_saving"]["amount"] == 20400.0 and card["data"]["basis"]["avg_income"] == 60000.0
    assert "OTHER USER" not in str(out) and "999000000" not in str(out)
    assert "assumptions, not quotes" in out["reply_text"]
    v = validate_numbers(out["reply_text"], card["data"])
    assert v["status"] == "ok" and v["checked"] > 10, v


def test_chat_with_amount_tenure_and_rates_uses_them(tmp_path):
    out = chat(make(tmp_path), "I can save 15000 a month for 6 months, recurring deposit at 7.5%, which is better a recurring deposit or a liquid fund")
    d = out["cards"][0]["data"]
    assert d["monthly_saving"] == {"amount": 15000.0, "source": "you_named", "recommended_share_pct": None}
    assert d["tenure_months"] == 6 and d["total_deposited"] == 90000.0
    assert "your rate of 7.5%" in out["reply_text"]
    assert validate_numbers(out["reply_text"], d)["status"] == "ok"


def test_chat_without_records_says_so_and_does_not_invent_a_plan(tmp_path):
    out = chat(make(tmp_path, entries=False), QUESTION)
    assert out["intent"] == "savings_plan" and out["cards"] == [] and "nothing to base a plan on" in out["reply_text"]


def test_chat_requires_login(tmp_path):
    assert chat(make(tmp_path), QUESTION, token=None).get("requires_login") is True


def test_payments_offline_before_login_check_gives_the_usual_offline_answer(tmp_path):
    ctx = make(tmp_path)
    orchestrator._identity_cache.clear()
    ctx[0].go_offline("payments")
    out = chat(ctx, QUESTION)
    assert out["intent"] == "savings_plan" and out["cards"][0]["type"] == "module_offline"


def test_payments_going_offline_after_login_still_plans_from_entries_and_says_so(tmp_path):
    ctx = make(tmp_path)
    orchestrator._identity_cache.clear()
    chat(ctx, QUESTION)                                   # verifies the token once (cached for 60 seconds)
    ctx[0].go_offline("payments")
    out = chat(ctx, QUESTION)
    assert out["cards"][0]["type"] == "savings_plan" and "payments module is offline" in out["reply_text"]
    assert validate_numbers(out["reply_text"], out["cards"][0]["data"])["status"] == "ok"


def test_agent_validator_accepts_the_savings_plan_reply(tmp_path):
    pytest.importorskip("langgraph")
    from test_agent import aio, make_ctx
    from test_phase6 import TXNS
    fake, registry, store, ag = make_ctx(tmp_path)
    fake.on("payments", "GET", "/transactions", env(TXNS_EMPTY))
    for d, k, paise in (("2026-09-03", "credit", 6000000), ("2026-09-10", "debit", 3600000),
                        ("2026-10-03", "credit", 6000000), ("2026-10-09", "debit", 3300000)):
        store.add_entry(7, d, k, paise, "X", None)
    try:
        out = aio(ag.run(QUESTION, make_token(7)))
        assert out["intent"] == "savings_plan" and out["cards"][0]["type"] == "savings_plan"
        assert out["agent"]["validation"]["status"] == "ok" and out["agent"]["validation"]["checked"] > 10
    finally:
        aio(ag.aclose())


def test_negative_surplus_reply_passes_the_number_validator(tmp_path):
    """Regression: a minus sign in the card (-1829.35) vs the text (1829.35) made validation fail with 'unsupported'."""
    _, registry, store = make(tmp_path, entries=False)
    for d, k, paise in (("2026-10-03", "credit", 2000000), ("2026-10-09", "debit", 2200000)):
        store.add_entry(7, d, k, paise, "X", None)
    out = asyncio.run(orchestrator.handle_chat("I can save 5000 a month for 12 months, which is better a recurring deposit or a liquid fund",
                                               [], make_token(7), registry=registry, store=store))
    d = out["cards"][0]["data"]
    assert d["basis"]["avg_surplus"] < 0 and d["basis"]["avg_shortfall"] == 2000.0
    assert "more than you earn" in out["reply_text"] and "-Rs" not in out["reply_text"]
    v = validate_numbers(out["reply_text"], d)
    assert v["status"] == "ok", v
