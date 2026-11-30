"""Phase 5 tests (SIMULATED). Uses a temporary DB per test; the fraud service is mocked.
Run:  python tests\\test_phase5.py     (prints a pass summary)   or   python -m pytest tests -v
"""
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

pytest.importorskip("cryptography")
from cryptography.fernet import Fernet  # noqa: E402

os.environ["JWT_SECRET"] = "test-secret-" + "x" * 48   # set BEFORE importing phase5 (no .env writes)
os.environ["FERNET_KEY"] = Fernet.generate_key().decode()

import requests  # noqa: E402

from src.phase5 import audit, config, db, fraud_hook, reminders, security, services  # noqa: E402

PW = "Str0ngPass!9"


@pytest.fixture(autouse=True)
def sim(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test_sim_bank.db")
    monkeypatch.setattr(services.categorize_hook, "categorize", lambda *a, **k: "Other")
    yield


def fraud_result(decision, score=0.1):
    return fraud_hook.FraudResult(True, score, decision,
                                  [{"feature": "amount", "value": 1.0, "shap_value": 0.2, "effect": "up"}],
                                  "mock", 0, "api", [], None)


def set_fraud(monkeypatch, decision, score=0.1):
    monkeypatch.setattr(fraud_hook, "check_fraud", lambda payload: fraud_result(decision, score))


def mk_user(name, rupees, role="user"):
    return services.register(name, PW, name.title(), role=role, opening_balance_paise=rupees * 100)["id"]


def acct_no(uid):
    with db.session() as c:
        return c.execute("SELECT account_number FROM accounts WHERE user_id=?", (uid,)).fetchone()[0]


def balance(uid):
    return services.get_account(uid)["balance_paise"]


def link(sender, receiver):
    return services.add_beneficiary(sender, "Receiver", acct_no(receiver))["id"]


def n_txns():
    with db.session() as c:
        return c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]


class FakeResp:
    def __init__(self, status=200, payload=None):
        self.status_code, self._p = status, payload

    def json(self):
        if isinstance(self._p, Exception):
            raise self._p
        return self._p


# ------------------------------------------------------------ money / payments
def test_idempotency_no_double_debit(monkeypatch):
    set_fraud(monkeypatch, "ALLOW")
    a, b = mk_user("alice", 1000), mk_user("bob", 0)
    ben = link(a, b)
    first = services.transfer(a, ben, "100.00", "key-idem-0001")
    second = services.transfer(a, ben, "100.00", "key-idem-0001")
    assert first["id"] == second["id"] and second["idempotent_replay"] is True
    assert balance(a) == 90_000 and balance(b) == 10_000 and n_txns() == 1
    with pytest.raises(services.ServiceError) as e:
        services.transfer(a, ben, "200.00", "key-idem-0001")
    assert e.value.status == 409


def test_atomic_transfer_rolls_back(monkeypatch):
    set_fraud(monkeypatch, "ALLOW")
    a, b = mk_user("alice", 1000), mk_user("bob", 50)
    ben = link(a, b)

    def boom(conn, account_id, paise):
        raise RuntimeError("simulated crash mid-transfer")
    monkeypatch.setattr(services, "_credit", boom)
    with pytest.raises(RuntimeError):
        services.transfer(a, ben, "100.00", "key-atomic-01")
    assert balance(a) == 100_000 and balance(b) == 5_000 and n_txns() == 0


def test_insufficient_funds_fails_without_fraud_call(monkeypatch):
    def must_not_run(payload):
        raise AssertionError("fraud check should not run for an unaffordable payment")
    monkeypatch.setattr(fraud_hook, "check_fraud", must_not_run)
    a, b = mk_user("alice", 100), mk_user("bob", 0)
    v = services.transfer(a, link(a, b), "150.00", "key-poor-0001")
    assert v["status"] == "FAILED" and "insufficient" in v["note"] and balance(a) == 10_000


def test_limits(monkeypatch):
    set_fraud(monkeypatch, "ALLOW")
    monkeypatch.setattr(config, "PER_TXN_LIMIT_PAISE", 50_000)          # INR 500
    monkeypatch.setattr(config, "DAILY_TRANSFER_LIMIT_PAISE", 80_000)   # INR 800
    a, b = mk_user("alice", 5000), mk_user("bob", 0)
    ben = link(a, b)
    assert services.transfer(a, ben, "600.00", "key-limit-001")["note"].startswith("per-transaction")
    assert services.transfer(a, ben, "500.00", "key-limit-002")["status"] == "COMPLETED"
    v = services.transfer(a, ben, "400.00", "key-limit-003")
    assert v["status"] == "FAILED" and v["note"].startswith("daily transfer limit")


@pytest.mark.parametrize("decision,status,moved", [("ALLOW", "COMPLETED", True),
                                                   ("REVIEW", "PENDING_REVIEW", False),
                                                   ("BLOCK", "BLOCKED", False)])
def test_fraud_paths(monkeypatch, decision, status, moved):
    set_fraud(monkeypatch, decision, 0.5)
    a, b = mk_user("alice", 1000), mk_user("bob", 0)
    v = services.transfer(a, link(a, b), "100.00", "key-fraud-0001")
    assert v["status"] == status and v["fraud_decision"] == decision and v["fraud_score"] == 0.5
    assert balance(a) == (90_000 if moved else 100_000) and balance(b) == (10_000 if moved else 0)


def test_fail_safe_when_fraud_service_down(monkeypatch):
    def down(*a, **k):
        raise requests.exceptions.ConnectionError("refused")
    monkeypatch.setattr(fraud_hook.requests, "post", down)
    a, b = mk_user("alice", 1000), mk_user("bob", 0)
    v = services.transfer(a, link(a, b), "100.00", "key-down-0001")
    assert v["status"] == "PENDING_REVIEW" and v["fraud_decision"] == "UNAVAILABLE"
    assert v["fraud_score"] is None and balance(a) == 100_000 and balance(b) == 0
    assert any(e["action"] == "FRAUD_SERVICE_UNAVAILABLE" and e["details"]["message"] == "fraud service unavailable"
               for e in audit.last_events(50))


@pytest.mark.parametrize("payload", [{"foo": 1}, ValueError("not json"), {"fraud_probability": "high"},
                                     {"fraud_probability": 7}])
def test_fail_safe_on_garbage(monkeypatch, payload):
    monkeypatch.setattr(fraud_hook.requests, "post", lambda *a, **k: FakeResp(200, payload))
    r = fraud_hook.check_fraud({"amount": 1})
    assert r.decision == "UNAVAILABLE" and r.score is None and not r.available


def test_api_decision_used_else_thresholds(monkeypatch):
    good = {"model": "m", "fraud_probability": 0.95, "decision": "ALLOW", "top_reasons": [], "missing_fields": 2}
    monkeypatch.setattr(fraud_hook.requests, "post", lambda *a, **k: FakeResp(200, good))
    r = fraud_hook.check_fraud({})
    assert r.decision == "ALLOW" and r.source == "api" and "model_reported_missing_fields=2" in r.flags
    unknown = dict(good, decision="???")
    monkeypatch.setattr(fraud_hook.requests, "post", lambda *a, **k: FakeResp(200, unknown))
    assert fraud_hook.check_fraud({}).decision == "BLOCK"   # 0.95 >= block threshold


def test_payload_fields_and_flags():
    p, flags = fraud_hook.build_payload("TRANSFER", 10_000, 7, 50_000, "external", "C900000001", None)
    assert set(p) == set(config.FRAUD_FIELD_NAMES.values())
    assert p["newbalanceOrig"] == 400.0 and p["type"] == "TRANSFER"
    assert "dest_balance_unavailable_neutral_default_0" in flags
    p2, _ = fraud_hook.build_payload("BILL_PAYMENT", 100, 7, 1000, "merchant", "M1", None)
    assert p2["type"] == "PAYMENT"


def test_amount_validation_and_self_transfer(monkeypatch):
    set_fraud(monkeypatch, "ALLOW")
    a = mk_user("alice", 1000)
    ben_self = services.add_beneficiary(a, "Me", acct_no(a))["id"]
    for bad in ("0", "-5", "10.123", "abc", True, None):
        with pytest.raises(services.ServiceError) as e:
            services.transfer(a, ben_self, bad, "key-valid-0001")
        assert e.value.status == 422
    with pytest.raises(services.ServiceError) as e:
        services.transfer(a, ben_self, "10.00", "key-valid-0002")
    assert "self-transfer" in e.value.message


def test_money_stored_as_integer_paise():
    a = mk_user("alice", 10)
    with db.session() as c:
        assert c.execute("SELECT typeof(balance_paise) FROM accounts WHERE user_id=?", (a,)).fetchone()[0] == "integer"


def test_bill_payment_and_recurring(monkeypatch):
    set_fraud(monkeypatch, "ALLOW")
    a = mk_user("alice", 1000)
    due = (datetime.now(timezone.utc).date() + timedelta(days=2)).isoformat()
    bill = services.schedule_bill(a, "Demo Power Co", "250.00", due, recurring=True)
    v = services.pay_bill(a, bill["id"], "key-bill-0001")
    assert v["status"] == "COMPLETED" and balance(a) == 75_000
    bills = services.list_bills(a)
    assert [b["status"] for b in bills] == ["PAID", "PENDING"]
    with pytest.raises(services.ServiceError):
        services.pay_bill(a, bill["id"], "key-bill-0002")


def test_reminders_overdue_and_upcoming():
    a = mk_user("alice", 1000)
    today = datetime.now(timezone.utc).date()
    services.schedule_bill(a, "Overdue Co", "10.00", (today - timedelta(days=2)).isoformat())
    services.schedule_bill(a, "Soon Co", "10.00", (today + timedelta(days=3)).isoformat())
    services.schedule_bill(a, "Far Co", "10.00", (today + timedelta(days=30)).isoformat())
    r = reminders.get_reminders(a)
    assert [x["biller"] for x in r["overdue"]] == ["Overdue Co"]
    assert [x["biller"] for x in r["upcoming"]] == ["Soon Co"]


# ------------------------------------------------------------ audit
def test_audit_chain_and_tamper_detection(monkeypatch):
    set_fraud(monkeypatch, "ALLOW")
    a, b = mk_user("alice", 1000), mk_user("bob", 0)
    services.transfer(a, link(a, b), "10.00", "key-audit-001")
    assert audit.verify_chain()["ok"] is True
    with db.session() as c:                       # triggers block casual tampering
        with pytest.raises(sqlite3.DatabaseError):
            c.execute("UPDATE audit_log SET actor='mallory' WHERE id=2")
        c.execute("DROP TRIGGER audit_log_no_update")  # an attacker with raw DB access
        c.execute("UPDATE audit_log SET actor='mallory' WHERE id=2")
    res = audit.verify_chain()
    assert res["ok"] is False and res["first_broken_id"] == 2


def test_audit_never_stores_secrets():
    audit.log_event("x", "TEST", "e:1", {"password": "hunter2", "jwt_token": "abc", "note": "fine"})
    ev = audit.last_events(1)[0]["details"]
    assert ev["password"] == "[REDACTED]" and ev["jwt_token"] == "[REDACTED]" and ev["note"] == "fine"


# ------------------------------------------------------------ auth / security
def test_login_failure_and_lockout(monkeypatch):
    monkeypatch.setattr(config, "LOGIN_MAX_FAILURES", 3)
    mk_user("alice", 10)
    with pytest.raises(services.ServiceError) as e:
        services.login("nobody", PW)
    assert e.value.status == 401
    for _ in range(2):
        with pytest.raises(services.ServiceError) as e:
            services.login("alice", "wrong-pass-1")
        assert e.value.status == 401
    with pytest.raises(services.ServiceError) as e:
        services.login("alice", "wrong-pass-1")
    assert e.value.status == 423
    with pytest.raises(services.ServiceError) as e:      # even the right password is refused
        services.login("alice", PW)
    assert e.value.status == 423


def test_password_hash_and_tokens(monkeypatch):
    h1, h2 = security.hash_password(PW), security.hash_password(PW)
    assert h1 != h2 and PW not in h1 and security.verify_password(PW, h1)
    assert not security.verify_password("other-pass-1", h1)
    assert security.constant_time_equal("abc", "abc") and not security.constant_time_equal("abc", "abd")
    tok = security.create_access_token(1, "alice", "user")
    assert security.verify_token(tok)["sub"] == "alice"
    with pytest.raises(security.AuthError):
        security.verify_token(tok[:-3] + "abc")
    monkeypatch.setattr(config, "JWT_EXPIRY_MINUTES", -1)
    with pytest.raises(security.AuthError):
        security.verify_token(security.create_access_token(1, "alice", "user"))


def test_beneficiary_encrypted_and_masked():
    a = mk_user("alice", 10)
    out = services.add_beneficiary(a, "Landlord", "SIMEXT123456")
    assert out["account_masked"] == "********3456"
    with db.session() as c:
        enc = c.execute("SELECT account_number_enc FROM beneficiaries").fetchone()[0]
    assert "SIMEXT123456" not in enc and security.decrypt_field(enc) == "SIMEXT123456"


# ------------------------------------------------------------ admin
def test_admin_review_and_access_control(monkeypatch):
    set_fraud(monkeypatch, "REVIEW")
    a, b = mk_user("alice", 1000), mk_user("bob", 0)
    admin = mk_user("boss", 0, role="admin")
    v = services.transfer(a, link(a, b), "100.00", "key-review-001")
    assert v["status"] == "PENDING_REVIEW"
    with pytest.raises(services.ServiceError) as e:       # normal user cannot review
        services.review_decision(a, v["id"], "APPROVE")
    assert e.value.status == 403
    done = services.review_decision(admin, v["id"], "APPROVE", "looks fine")
    assert done["status"] == "COMPLETED" and balance(a) == 90_000 and balance(b) == 10_000
    with pytest.raises(services.ServiceError) as e:       # cannot review twice
        services.review_decision(admin, v["id"], "APPROVE")
    assert e.value.status == 409
    v2 = services.transfer(a, link(a, b), "50.00", "key-review-002")
    assert services.review_decision(admin, v2["id"], "REJECT")["status"] == "BLOCKED"
    assert balance(a) == 90_000
    rev = services.reverse_transaction(admin, v["id"], "test")
    assert rev["status"] == "REVERSED" and balance(a) == 100_000 and balance(b) == 0


def test_router_auth_and_admin_only(monkeypatch):
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers.payments import router
    set_fraud(monkeypatch, "ALLOW")
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    mk_user("boss", 0, role="admin")
    r = client.get("/accounts/me")
    assert r.status_code == 401 and r.json()["simulated"] is True
    r = client.post("/auth/register", json={"username": "carol", "password": PW, "full_name": "Carol"})
    assert r.status_code == 201 and r.json()["simulated"] is True
    tok = client.post("/auth/login", json={"username": "carol", "password": PW}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.get("/accounts/me", headers=h).status_code == 200
    assert client.get("/admin/audit", headers=h).status_code == 403
    assert client.get("/admin/audit/verify", headers=h).status_code == 403
    assert client.post("/payments/transfer", headers=h, json={"beneficiary_id": 1, "amount": 1}).status_code == 422
    assert client.get("/accounts/me", headers={"Authorization": "Bearer not.a.token"}).status_code == 401
    atok = client.post("/auth/login", json={"username": "boss", "password": PW}).json()["data"]["access_token"]
    ah = {"Authorization": f"Bearer {atok}"}
    assert client.get("/admin/audit", headers=ah).status_code == 200
    assert client.get("/admin/audit/verify", headers=ah).json()["data"]["ok"] is True

# ------------------------------------------------------------ precheck
def test_precheck_moves_no_money_and_audits(monkeypatch):
    from src.phase5 import precheck
    set_fraud(monkeypatch, "REVIEW", 0.5)
    a, b = mk_user("alice", 1000), mk_user("bob", 0)
    ben = link(a, b)
    out = precheck.precheck_transfer(a, ben, "100.00")
    assert out["decision"] == "REVIEW" and out["score"] == 0.5 and out["reasons"]
    assert out["moved_money"] is False and out["would_fail_reason"] is None
    assert balance(a) == 100_000 and balance(b) == 0 and n_txns() == 0
    assert any(e["action"] == "PRECHECK" for e in audit.last_events(50))
    assert audit.verify_chain()["ok"] is True


def test_precheck_fail_safe_and_validation(monkeypatch):
    from src.phase5 import precheck
    set_fraud(monkeypatch, "UNAVAILABLE", None)
    a, b = mk_user("alice", 100), mk_user("bob", 0)
    out = precheck.precheck_transfer(a, link(a, b), "150.00")
    assert out["decision"] == "UNAVAILABLE" and out["score"] is None
    assert "insufficient" in out["would_fail_reason"] and n_txns() == 0
    with pytest.raises(services.ServiceError) as e:
        precheck.precheck_transfer(a, 9999, "10.00")
    assert e.value.status == 404


def test_precheck_route_requires_auth(monkeypatch):
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers.payments import router
    from app.routers.precheck import router as pre
    set_fraud(monkeypatch, "ALLOW")
    app = FastAPI()
    app.include_router(router)
    app.include_router(pre)
    client = TestClient(app)
    assert client.post("/payments/precheck", json={"beneficiary_id": 1, "amount": 10}).status_code == 401
    client.post("/auth/register", json={"username": "carol", "password": PW, "full_name": "Carol"})
    tok = client.post("/auth/login", json={"username": "carol", "password": PW}).json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post("/payments/precheck", headers=h, json={"beneficiary_id": 999, "amount": 10}).status_code == 404
def test_admin_list_all_transactions(monkeypatch):
    from src.phase5 import admin_list
    set_fraud(monkeypatch, "REVIEW")
    a, b = mk_user("alice", 1000), mk_user("bob", 1000)
    mk_user("boss", 0, role="admin")
    services.transfer(a, link(a, b), "10.00", "key-adminlist-1")
    services.transfer(b, link(b, a), "20.00", "key-adminlist-2")
    out = admin_list.list_all_transactions(status="PENDING_REVIEW")
    assert out["total"] == 2 and {i["username"] for i in out["items"]} == {"alice", "bob"}
    with pytest.raises(services.ServiceError) as e:
        admin_list.list_all_transactions(status="NOPE")
    assert e.value.status == 422
class _Summary:
    def pytest_terminal_summary(self, terminalreporter):
        s = terminalreporter.stats
        p, f = len(s.get("passed", [])), len(s.get("failed", []))
        e, k = len(s.get("error", [])), len(s.get("skipped", []))
        terminalreporter.write_line("")
        terminalreporter.write_line(f"PHASE 5 (SIMULATED) TEST SUMMARY: {p} passed, {f} failed, {e} errors, {k} skipped")
        terminalreporter.write_line("RESULT: " + ("ALL GOOD" if f == 0 and e == 0 else "FIX FAILURES ABOVE"))


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"], plugins=[_Summary()]))