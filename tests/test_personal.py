"""Tests for the personal-finance routes (register proxy, manual entries, budget limits, yearly summary).
Everything is mocked with httpx.MockTransport; nothing needs to be running. SIMULATED data only."""
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.gateway_main import create_app  # noqa: E402
from src.phase6 import personal  # noqa: E402
from src.phase6.clients import Registry  # noqa: E402
from src.phase6.store import Store  # noqa: E402
from test_phase6 import ANALYSIS, Fake, auth, env, make_token  # noqa: E402


@pytest.fixture
def ctx(tmp_path):
    fake = Fake()
    fake.on("payments", "GET", "/transactions", env({"items": [
        {"id": 1, "user_id": 7, "type": "TRANSFER", "status": "COMPLETED", "amount": "1500.00", "to": "Ravi",
         "category": "Transfers", "created_at": "2026-03-05T10:00:00+00:00"},
        {"id": 2, "user_id": 7, "type": "TRANSFER", "status": "BLOCKED", "amount": "9999.00", "to": "X",
         "created_at": "2026-03-06T10:00:00+00:00"}], "total": 2}))
    fake.on("payments", "POST", "/auth/register", env({"user": {"id": 9, "username": "newbie"}}), 201)
    fake.on("budget", "POST", "/analyze", ANALYSIS)
    store = Store(tmp_path / "gw.db")
    app = create_app(Registry(transport=httpx.MockTransport(fake.handle)), store, login_rate=(3, 60))
    return fake, store, TestClient(app)


def entry(**kw):
    base = {"entry_date": "2026-03-10", "kind": "debit", "amount": "250.50", "description": "Tea", "category": "Food & Dining"}
    return {**base, **kw}


# ---------------------------------------------------------------- pure helpers
def test_to_paise_rules():
    assert personal.to_paise("1,234.50") == 123450 and personal.to_paise(10) == 1000
    for bad in ("0", "-5", "abc", "1.234", "nan", "inf", "99999999999"):
        with pytest.raises(personal.PersonalError):
            personal.to_paise(bad)


def test_yearly_summary_math():
    entries = [{"entry_date": "2026-03-01", "kind": "credit", "amount": "60000.00", "category": None},
               {"entry_date": "2026-03-02", "kind": "debit", "amount": "3500.00", "category": "Groceries"},
               {"entry_date": "2025-12-31", "kind": "debit", "amount": "1.00", "category": "Other"}]
    pay = [{"created_at": "2026-03-05T10:00:00+00:00", "status": "COMPLETED", "amount": "1500.00", "category": "Transfers"},
           {"created_at": "2026-03-06T10:00:00+00:00", "status": "BLOCKED", "amount": "9999.00"}]
    y = personal.yearly_summary("2026", entries, pay)
    assert y["totals"] == {"income": 60000.0, "spend": 5000.0, "net_saved": 55000.0, "savings_rate_pct": 91.7}
    march = y["months"][2]
    assert march["month"] == "2026-03" and march["spend"] == 5000.0 and len(y["months"]) == 12
    assert [c["category"] for c in y["spend_by_category"]] == ["Groceries", "Transfers"]
    assert y["sources"] == {"manual_entries": 3, "completed_payments": 1}
    with pytest.raises(personal.PersonalError):
        personal.yearly_summary("26", [], [])


# ---------------------------------------------------------------- register proxy
def test_register_forwards_to_payments_and_never_stores(ctx):
    fake, store, client = ctx
    r = client.post("/auth/register", json={"username": "newbie", "password": "Secret1234", "full_name": "N B"})
    assert r.status_code == 201
    call = next(c for c in fake.calls if c["path"] == "/auth/register")
    assert call["body"] == {"username": "newbie", "password": "Secret1234", "full_name": "N B"}
    assert "Secret1234" not in str(open(store.path, "rb").read())


def test_register_validation_error_does_not_echo_password(ctx):
    _, _, client = ctx
    r = client.post("/auth/register", json={"username": "ab", "password": "short1", "full_name": "N"})
    assert r.status_code == 422 and "short1" not in r.text
    assert client.post("/auth/register", json={"username": "abc", "password": "Secret1234", "full_name": "N", "role": "admin"}).status_code == 422


def test_register_is_rate_limited(ctx):
    _, _, client = ctx
    body = {"username": "newbie", "password": "Secret1234", "full_name": "N B"}
    codes = [client.post("/auth/register", json=body).status_code for _ in range(5)]
    assert codes[:3] == [201, 201, 201] and 429 in codes[3:]


# ---------------------------------------------------------------- entries
def test_entry_crud_roundtrip(ctx):
    _, _, client = ctx
    r = client.post("/entries", json=entry(), headers=auth())
    assert r.status_code == 201
    e = r.json()["data"]
    assert e["amount"] == "250.50" and e["kind"] == "debit" and e["user_id"] == 7
    r = client.put(f"/entries/{e['id']}", json=entry(amount="300", description="Tea and snacks"), headers=auth())
    assert r.status_code == 200 and r.json()["data"]["amount"] == "300.00"
    lst = client.get("/entries?month=2026-03", headers=auth()).json()["data"]
    assert lst["total"] == 1 and "Groceries" in lst["categories"]
    assert client.get("/entries?month=2026-04", headers=auth()).json()["data"]["total"] == 0
    assert client.delete(f"/entries/{e['id']}", headers=auth()).status_code == 200
    assert client.delete(f"/entries/{e['id']}", headers=auth()).status_code == 404


def test_entries_are_user_scoped(ctx):
    _, _, client = ctx
    mine = client.post("/entries", json=entry(), headers=auth()).json()["data"]["id"]
    other = {"Authorization": f"Bearer {make_token(uid=8)}"}
    assert client.get("/entries", headers=other).json()["data"]["total"] == 0
    assert client.put(f"/entries/{mine}", json=entry(), headers=other).status_code == 404
    assert client.delete(f"/entries/{mine}", headers=other).status_code == 404
    assert client.get("/entries", headers=auth()).json()["data"]["total"] == 1


@pytest.mark.parametrize("bad", [
    {"amount": "-5"}, {"amount": "0"}, {"amount": "abc"}, {"amount": "1.999"}, {"kind": "refund"},
    {"entry_date": "10-03-2026"}, {"entry_date": "2026-13-01"}, {"category": "Made Up"}, {"description": ""}])
def test_entry_validation(ctx, bad):
    _, _, client = ctx
    assert client.post("/entries", json=entry(**bad), headers=auth()).status_code == 422


def test_entries_require_login(ctx):
    _, _, client = ctx
    assert client.get("/entries").status_code == 401
    assert client.post("/entries", json=entry()).status_code == 401


def test_cors_allows_put_and_delete(ctx):
    _, _, client = ctx
    for method in ("PUT", "DELETE"):
        r = client.options("/entries/1", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": method,
                                                  "Access-Control-Request-Headers": "authorization,content-type"})
        assert r.status_code == 200 and method in r.headers["access-control-allow-methods"]


# ---------------------------------------------------------------- budget limits + analyze-me merge
def test_budget_limits_roundtrip_and_validation(ctx):
    _, _, client = ctx
    r = client.put("/budget", json={"limits": {"Groceries": "3000", "Shopping": "", "Health": None}}, headers=auth())
    assert r.status_code == 200 and r.json()["data"]["limits"] == {"Groceries": 3000.0}
    assert client.get("/budget", headers=auth()).json()["data"]["limits"] == {"Groceries": 3000.0}
    assert client.put("/budget", json={"limits": {"Nope": 5}}, headers=auth()).status_code == 422
    assert client.put("/budget", json={"limits": {"Groceries": -1}}, headers=auth()).status_code == 422
    # a failed save must not wipe the saved limits
    assert client.get("/budget", headers=auth()).json()["data"]["limits"] == {"Groceries": 3000.0}
    # saving an empty set clears them
    assert client.put("/budget", json={"limits": {}}, headers=auth()).json()["data"]["limits"] == {}


def test_analyze_me_merges_manual_entries_and_limits(ctx):
    fake, _, client = ctx
    client.post("/entries", json=entry(kind="credit", amount="60000", description="Salary", category=None), headers=auth())
    client.post("/entries", json=entry(amount="3500", description="Groceries", category="Groceries"), headers=auth())
    client.put("/budget", json={"limits": {"Groceries": 3000}}, headers=auth())
    body = client.get("/analyze-me", headers=auth()).json()
    sent = next(c for c in fake.calls if c["path"] == "/analyze")["body"]
    assert sent["limits"] == {"Groceries": 3000.0} and sent["limit_type"] == "amount"
    assert len(sent["transactions"]) == 3  # 1 completed payment + 2 manual entries (BLOCKED is excluded)
    sal = next(t for t in sent["transactions"] if t["description"] == "Salary")
    assert sal["direction"] == "credit" and sal["amount"] == 60000.0 and "category" not in sal
    assert body["meta"]["manual_entries_found"] == 2 and body["meta"]["custom_limits_applied"] == 1


def test_analyze_me_without_manual_data_sends_no_limits(ctx):
    fake, _, client = ctx
    client.get("/analyze-me", headers=auth())
    sent = next(c for c in fake.calls if c["path"] == "/analyze")["body"]
    assert "limits" not in sent and len(sent["transactions"]) == 1


def test_manual_entries_alone_are_enough_for_analysis(ctx):
    fake, _, client = ctx
    fake.on("payments", "GET", "/transactions", env({"items": [], "total": 0}))
    client.post("/entries", json=entry(), headers=auth())
    assert client.get("/analyze-me", headers=auth()).json()["data"] is not None
    other = {"Authorization": f"Bearer {make_token(uid=8)}"}
    assert client.get("/analyze-me", headers=other).json()["data"] is None


# ---------------------------------------------------------------- yearly route
def test_yearly_route(ctx):
    _, _, client = ctx
    client.post("/entries", json=entry(kind="credit", amount="60000", description="Salary", category=None), headers=auth())
    client.post("/entries", json=entry(amount="3500", description="Veg", category="Groceries"), headers=auth())
    d = client.get("/yearly?year=2026", headers=auth()).json()["data"]
    assert d["totals"]["income"] == 60000.0 and d["totals"]["spend"] == 5000.0  # 3500 manual + 1500 payment
    assert client.get("/yearly?year=26", headers=auth()).status_code == 422
    assert client.get("/yearly?year=2026").status_code == 401
