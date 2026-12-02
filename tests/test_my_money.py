"""'Ask about my money': exact answers from the user's own transactions (SIMULATED). Nothing needs to be running."""
import asyncio
import sys
from datetime import date
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.phase6 import intent, moneyq, orchestrator  # noqa: E402
from src.phase6.clients import Registry  # noqa: E402
from src.phase6.store import Store  # noqa: E402
from test_phase6 import TXNS, Fake, env, make_token  # noqa: E402

TODAY = date(2026, 11, 29)


def tx(d, kind, rupees, desc, cat=None, src="entry"):
    return {"date": d, "kind": kind, "amount_paise": round(rupees * 100), "description": desc, "category": cat, "source": src}


DATA = [
    tx("2026-10-01", "debit", 1250.50, "UPI-SWIGGY-12345", "Food & Dining"),
    tx("2026-10-09", "debit", 800, "UPI-ZOMATO-999", "Food & Dining"),
    tx("2026-10-05", "debit", 15000, "Rent Oct", "Rent & Housing"),
    tx("2026-10-03", "credit", 85000, "SALARY ACME"),
    tx("2026-09-10", "debit", 3000, "UPI-SWIGGY-1", "Food & Dining"),
    tx("2026-09-15", "debit", 15000, "Rent Sep", "Rent & Housing"),
    tx("2026-11-02", "debit", 450.50, "UPI-SWIGGY-2", "Food & Dining"),
]


def ans(q, data=DATA):
    return moneyq.answer(q, data, TODAY)


# ---------------------------------------------------------------- the engine (pure code)
def test_spend_on_category_in_named_month_is_exact():
    r = ans("How much did I spend on food in October?")
    assert r["query"] == "spend_total" and r["total"] == 2050.50 and r["count"] == 2
    assert r["period"]["start"] == "2026-10-01" and r["period"]["end"] == "2026-10-31"
    assert r["share_pct"] == round(2050.50 / 17050.50 * 100, 1)
    assert "Rs 2,050.50" in r["reply_text"]


def test_money_is_integer_paise_no_float_drift():
    many = [tx("2026-10-01", "debit", 0.10, f"x{i}", "Other") for i in range(1000)]
    assert ans("how much did I spend in october", many)["total"] == 100.0


def test_merchant_filter_and_unknown_merchant():
    r = ans("how much did I spend on swiggy in october")
    assert r["total"] == 1250.50 and r["merchant"] == "swiggy"
    r = ans("how much did I spend on netflix in october")
    assert r["rows"] == [] and "could not find" in r["reply_text"]


def test_income_net_saved_and_breakdown():
    assert ans("how much did I earn in october")["total"] == 85000.0
    n = ans("how much did I save in october")
    assert (n["income"], n["spend"], n["net"]) == (85000.0, 17050.5, 67949.5) and n["savings_rate_pct"] == 79.9
    b = ans("where did my money go in september")
    assert [r["label"] for r in b["rows"]] == ["Rent & Housing", "Food & Dining"] and b["rows"][0]["share_pct"] == 83.3


def test_compare_months_literal_this_month_and_fallback():
    r = ans("compare this month with last month")                 # November has data (one row)
    assert r["current"] == 450.5 and r["previous"] == 17050.5
    only_old = [t for t in DATA if not t["date"].startswith("2026-11")]
    r = ans("compare this month with last month", only_old)       # no November: says so, uses latest month
    assert "no transactions in November 2026" in r["reply_text"] and r["current"] == 17050.5


def test_largest_and_top_merchants():
    r = ans("what are my biggest expenses last month")
    assert r["rows"][0]["amount"] == 15000.0 and r["period"]["label"].startswith("last month")
    assert ans("who do I pay the most in october")["rows"][0]["label"] == "Rent Oct"


def test_periods_and_default_latest_month():
    assert ans("how much did I spend")["period"]["label"].startswith("November 2026")          # latest month with data
    assert ans("how much did I spend on food this year")["total"] == 1250.5 + 800 + 3000 + 450.5
    assert ans("how much did I spend in the last 30 days")["period"]["start"] == "2026-10-31"
    assert ans("what did I spend overall")["period"]["label"] == "all your data"


def test_no_data_and_unrecognised():
    assert "don't have any transactions" in moneyq.answer("how much did I spend", [], TODAY)["reply_text"]
    r = ans("how much did I spend in march")
    assert "no transactions" in r["reply_text"].lower()
    assert ans("tell me a joke")["query"] is None


# ---------------------------------------------------------------- router
@pytest.mark.parametrize("msg,expected", [
    ("how much did I spend on food in October", "my_money"),
    ("compare this month with last month", "my_money"),
    ("compare october with september", "my_money"),
    ("what are my biggest expenses", "my_money"),
    ("am I spending too much on food", "budget_help"),          # evaluative: stays with the budget module
    ("show my spending by category", "budget_help"),
    ("compare two loan offers", "loan_emi"),
    ("what will my EMI be on a 10 lakh loan for 5 years", "loan_emi"),
    ("send 500 to Ravi", "payments"),
    ("what is a savings account", "knowledge_qa"),
])
def test_router(msg, expected):
    assert intent.route(msg).intent == expected


# ---------------------------------------------------------------- chat path (mocked services)
@pytest.fixture(autouse=True)
def _fresh_category_cache():
    orchestrator._CATEGORY_CACHE.clear()
    yield
    orchestrator._CATEGORY_CACHE.clear()


def make(tmp_path, offline_budget=False):
    fake = Fake()
    fake.on("payments", "GET", "/transactions", env(TXNS))
    cats = {"Demo Electricity Board": "Utilities & Bills", "Ravi (demo)": "Transfers", "UPI-SWIGGY-F": "Food & Dining"}
    fake.on("budget", "POST", "/categorize",
            lambda req, body: {"category": cats.get(body["description"], "Other"), "confidence": 0.9})
    if offline_budget:
        fake.go_offline("budget")
    registry = Registry(transport=httpx.MockTransport(fake.handle))
    store = Store(tmp_path / "gw.db")
    store.add_entry(7, "2026-11-03", "debit", 45050, "UPI-SWIGGY-F", None)
    store.add_entry(7, "2026-11-01", "credit", 6000000, "SALARY", None)
    store.add_entry(8, "2026-11-03", "debit", 99900000, "OTHER USER", None)       # must never be visible to user 7
    return fake, registry, store


_UNSET = object()


def chat(ctx, msg, token=_UNSET):
    _, registry, store = ctx
    token = make_token(7) if token is _UNSET else token
    return asyncio.run(orchestrator.handle_chat(msg, [], token, registry=registry, store=store))


def test_chat_combines_entries_and_payments_and_categorises(tmp_path):
    ctx = make(tmp_path)
    out = chat(ctx, "how much did I spend in November")
    card = out["cards"][0]
    assert out["intent"] == "my_money" and card["type"] == "money_answer"
    assert card["data"]["total"] == 450.50 + 1500 + 500                       # entry + 2 completed payments
    assert card["data"]["data_sources"] == {"entries": 2, "payments": 2}
    assert "OTHER USER" not in str(out) and "999000" not in str(out)           # other users' rows are never read
    food = chat(ctx, "how much did I spend on food in November")["cards"][0]["data"]
    assert food["total"] == 450.50 and food["category"] == "Food & Dining"
    cat_calls = [c for c in ctx[0].calls if c["path"] == "/categorize"]
    assert len(cat_calls) == len({c["body"]["description"] for c in cat_calls})          # one call per distinct description


def test_chat_requires_login(tmp_path):
    out = chat(make(tmp_path), "how much did I spend on food in October", token=None)
    assert out.get("requires_login") is True


def test_budget_offline_degrades_not_crashes(tmp_path):
    out = chat(make(tmp_path, offline_budget=True), "how much did I spend in November")
    assert out["intent"] == "my_money" and out["cards"][0]["data"]["total"] == 2450.5
    assert "budget module is offline" in out["reply_text"]


def test_agent_validator_accepts_the_reply(tmp_path):
    pytest.importorskip("langgraph")
    from test_agent import aio, make_ctx
    fake, registry, store, ag = make_ctx(tmp_path)
    fake.on("payments", "GET", "/transactions", env(TXNS))
    fake.on("budget", "POST", "/categorize", lambda req, body: {"category": "Other", "confidence": 0.5})
    store.add_entry(7, "2026-11-03", "debit", 45050, "UPI-SWIGGY-F", None)
    try:
        out = aio(ag.run("what are my biggest expenses in November", make_token(7)))
        assert out["intent"] == "my_money"
        assert out["agent"]["validation"]["status"] == "ok" and out["agent"]["validation"]["checked"] > 0
    finally:
        aio(ag.aclose())


def test_foreign_market_not_answered_with_indian_allocation():
    from src.phase6.intent import mentions_foreign_market
    assert mentions_foreign_market("Give me the best two US stocks for next year")
    assert mentions_foreign_market("should I buy Tesla shares")
    assert not mentions_foreign_market("which mutual fund should I buy")
    assert not mentions_foreign_market("what is a stock")


def test_advice_requests_are_not_money_lookups():
    from src.phase6.intent import route
    q = "Looking at the income suggest me a good savings plan that gives high interest and less tenure period with liquidity"
    assert route(q).intent != "my_money"
    assert route("how much income did I get last month").intent == "my_money"


def test_savings_product_questions_route_by_whether_they_are_about_my_money():
    """Changed deliberately (savings planner): a savings-plan request that points at the user's OWN income now gets the
    personalised plan, while textbook product questions still go to the documents."""
    from src.phase6.intent import route
    q = "Looking at the income suggest me a good savings plan that gives high interest and less tenure period with liquidity"
    assert route(q).intent == "savings_plan"
    for textbook in ("what is a liquid fund", "what is the interest rate on a fixed deposit", "what is a savings account"):
        assert route(textbook).intent == "knowledge_qa", textbook
    assert route("how much did I spend on groceries last month").intent == "my_money"
    assert route("If I take a 10 lakh loan at 9% for 5 years, what is my EMI?").intent == "loan_emi"
