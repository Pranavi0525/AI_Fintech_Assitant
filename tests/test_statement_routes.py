"""Tests for src/phase6/statement_routes.py using a small FastAPI app (no other services needed)."""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.phase6 import statement_routes

CSV = ("Txn Date,Description,Debit,Credit\n"
       "05/11/2026,SWIGGY FOOD ORDER,450.50,\n"
       "06/11/2026,SALARY NOV,,50000.00\n"
       "99/99/2026,Broken row,10,\n")
A, B = {"Authorization": "Bearer tok-a"}, {"Authorization": "Bearer tok-b"}


class FakeStore:
    """Same call shapes as the real Store: add_entry(...) and list_entries(user_id, month=None, year=None)."""

    def __init__(self, fail_after=None):
        self.rows, self.fail_after = [], fail_after

    def add_entry(self, user_id, entry_date, kind, amount_paise, description, category):
        if self.fail_after is not None and len(self.rows) >= self.fail_after:
            raise RuntimeError("disk full")
        self.rows.append({"id": len(self.rows) + 1, "user_id": user_id, "entry_date": entry_date, "kind": kind,
                          "amount": f"{amount_paise / 100:.2f}", "description": description, "category": category})
        return self.rows[-1]

    def list_entries(self, user_id, month=None, year=None):
        return [r for r in self.rows if r["user_id"] == user_id]


async def fake_identify(registry, token):
    return {"tok-a": 1, "tok-b": 2}.get(token) or (_ for _ in ()).throw(HTTPException(401, "login required"))


def fake_bearer(authorization):
    return (authorization or "").removeprefix("Bearer ").strip()


def make(store):
    app = FastAPI()
    statement_routes.register(app, registry=None, store=store, identify=fake_identify, bearer=fake_bearer,
                              envelope=lambda d: {"simulated": True, "data": d})
    return TestClient(app)


def post(c, path, headers=A, **body):
    return c.post(path, headers=headers, json={"csv_text": CSV, **body})


def test_preview_saves_nothing_and_reports_everything():
    s = FakeStore(); c = make(s)
    r = post(c, "/statements/preview")
    d = r.json()["data"]
    assert r.status_code == 200 and s.rows == []
    assert d["counts"] == {"accepted": 2, "duplicates": 0, "rejected": 1}
    assert d["rejected"][0]["row"] == 4 and "date" in d["rejected"][0]["reason"]
    assert d["summary"]["totals"]["income"] == 50000.0 and "retention_note" in d


def test_import_requires_consent():
    s = FakeStore(); c = make(s)
    r = post(c, "/statements/import")
    assert r.status_code == 422 and "consent" in r.json()["detail"] and s.rows == []


def test_import_saves_only_accepted_rows_for_this_user():
    s = FakeStore(); c = make(s)
    d = post(c, "/statements/import", consent=True).json()["data"]
    assert (d["imported"], d["duplicates_skipped"], d["rejected"]) == (2, 0, 1)
    assert len(s.rows) == 2 and {r["user_id"] for r in s.rows} == {1}
    assert all(r["category"] is None for r in s.rows)
    assert {(r["kind"], r["amount"]) for r in s.rows} == {("debit", "450.50"), ("credit", "50000.00")}


def test_reupload_imports_nothing_and_other_user_is_independent():
    s = FakeStore(); c = make(s)
    post(c, "/statements/import", consent=True)
    again = post(c, "/statements/import", consent=True).json()["data"]
    assert again["imported"] == 0 and again["duplicates_skipped"] == 2 and len(s.rows) == 2
    other = post(c, "/statements/import", headers=B, consent=True).json()["data"]
    assert other["imported"] == 2 and {r["user_id"] for r in s.rows} == {1, 2}
    prev_a = post(c, "/statements/preview").json()["data"]
    assert prev_a["counts"]["duplicates"] == 2          # A's own rows only, not B's


def test_failure_midway_reports_progress_and_retry_is_safe():
    s = FakeStore(fail_after=1); c = make(s)
    r = post(c, "/statements/import", consent=True)
    assert r.status_code == 500 and "after 1 of 2" in r.json()["detail"] and "disk full" not in r.text
    s.fail_after = None
    retry = post(c, "/statements/import", consent=True).json()["data"]
    assert retry["imported"] == 1 and retry["duplicates_skipped"] == 1 and len(s.rows) == 2


def test_malformed_and_unauthenticated_requests():
    c = make(FakeStore())
    assert c.post("/statements/preview", headers=A, json={"csv_text": "nope,nope\n1,2\n"}).status_code == 422
    assert c.post("/statements/preview", headers=A, json={"csv_text": ""}).status_code == 422
    assert c.post("/statements/preview", headers=A, json={"csv_text": CSV, "extra": 1}).status_code == 422
    assert c.post("/statements/preview", json={"csv_text": CSV}).status_code == 401


def test_real_store_round_trip(tmp_path):
    """Runs only where the real Store has manual-entry methods (your project); skipped in other environments."""
    store_mod = pytest.importorskip("src.phase6.store")
    if not hasattr(store_mod.Store, "add_entry"):
        pytest.skip("Store has no manual entries here")
    store = store_mod.Store(tmp_path / "gateway.db")
    c = make(store)
    assert post(c, "/statements/import", consent=True).json()["data"]["imported"] == 2
    items = store.list_entries(1)
    assert len(items) == 2 and {i["amount"] for i in items} == {"450.50", "50000.00"}
    assert post(c, "/statements/import", consent=True).json()["data"]["imported"] == 0
    assert store.list_entries(2) == []
