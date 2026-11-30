"""Phase 5 addition: POST /payments/precheck (SIMULATED). One test; the fraud service is mocked.
Run:  python -m pytest tests\\test_phase5_precheck.py -v
"""
import os
import sys
from pathlib import Path

import pytest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

pytest.importorskip("cryptography")
from cryptography.fernet import Fernet  # noqa: E402

# Same rule as test_phase5.py: set BEFORE importing phase5 so no .env is written. setdefault keeps the
# values test_phase5.py already set when both files run in one session.
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 48)
os.environ.setdefault("FERNET_KEY", Fernet.generate_key().decode())

from fastapi.testclient import TestClient  # noqa: E402

from app.payments_main import app  # noqa: E402
from src.phase5 import audit, config, db, fraud_hook, services  # noqa: E402

PW = "Str0ngPass!9"


def test_precheck_returns_decision_and_reasons_but_moves_no_money(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "precheck_sim_bank.db")
    reasons = [{"feature": "errorBalanceOrig", "value": 1.0, "shap_value": 0.25, "effect": "raises fraud score"}]
    monkeypatch.setattr(fraud_hook, "check_fraud",
                        lambda payload: SimpleNamespace(available=True, score=0.97, decision="BLOCK", reasons=reasons,
                                                        model="mock", source="api", flags=[], error=None))
    monkeypatch.setattr(services.categorize_hook, "categorize", lambda *a, **k: "Other")

    sender = services.register("pre_sender", PW, "Pre Sender", role="user", opening_balance_paise=1_000_000)["id"]
    receiver = services.register("pre_receiver", PW, "Pre Receiver", role="user", opening_balance_paise=500_000)["id"]
    with db.session() as c:
        number = c.execute("SELECT account_number FROM accounts WHERE user_id=?", (receiver,)).fetchone()[0]
    ben_id = services.add_beneficiary(sender, "Receiver", number)["id"]
    token = services.login("pre_sender", PW)["access_token"]
    before = (services.get_account(sender)["balance_paise"], services.get_account(receiver)["balance_paise"])

    client = TestClient(app)
    body = {"beneficiary_id": ben_id, "amount": "250.00"}
    assert client.post("/payments/precheck", json=body).status_code == 401          # needs the Bearer token

    r = client.post("/payments/precheck", json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["decision"] == "BLOCK" and data["score"] == 0.97 and data["reasons"] == reasons
    assert data["moved_money"] is False and data["transaction_created"] is False and data["would_status"] == "BLOCKED"

    after = (services.get_account(sender)["balance_paise"], services.get_account(receiver)["balance_paise"])
    assert after == before                                                          # no money moved
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0    # no transaction created
    assert any(e["action"] == "PRECHECK" for e in audit.last_events(20))            # audit event written
