"""Fraud pre-check for a transfer. Moves NO money and creates NO transaction row.
Reuses the same payload builder and fraud hook as services.transfer.
Simulated payments for demonstration only."""
from __future__ import annotations

from . import audit, config, db, fraud_hook, services


def precheck_transfer(user_id, beneficiary_id, amount, description=None) -> dict:
    paise = services._amount_to_paise(amount)
    with db.session() as conn:
        acct = services._account_of(conn, user_id)
        ben = conn.execute("SELECT * FROM beneficiaries WHERE id=? AND user_id=?",
                           (beneficiary_id, user_id)).fetchone()
        if not ben:
            raise services.ServiceError("beneficiary not found", 404)
        if ben["internal_account_id"]:
            d = conn.execute("SELECT * FROM accounts WHERE id=?", (ben["internal_account_id"],)).fetchone()
            if d["id"] == acct["id"]:
                raise services.ServiceError("self-transfer is not allowed", 422)
            kind, name_dest, dest_old = "internal", fraud_hook.customer_name(d["id"]), d["balance_paise"]
        else:
            kind, name_dest, dest_old = "external", fraud_hook.external_name(ben["id"]), None
        label = ben["name"]
        would_fail = services._precheck(conn, acct["id"], "TRANSFER", paise)  # informational only
        old_orig = acct["balance_paise"]
        actor = services._username(conn, user_id)

    payload, flags = fraud_hook.build_payload("TRANSFER", paise, acct["id"], old_orig,
                                              kind, name_dest, dest_old)
    fraud = fraud_hook.check_fraud(payload)  # no DB lock held during the HTTP call
    flags = flags + fraud.flags

    with db.session() as conn:
        audit.log_event(actor, "PRECHECK", f"beneficiary:{beneficiary_id}", {
            "amount_paise": paise, "to": label, "fraud_decision": fraud.decision,
            "fraud_score": fraud.score, "fraud_source": fraud.source,
            "fraud_model": fraud.model, "fraud_flags": flags, "simulated": True}, conn=conn)

    return {
        "decision": fraud.decision, "score": fraud.score, "reasons": fraud.reasons,
        "model": fraud.model, "source": fraud.source, "flags": flags,
        "available": fraud.available,
        "would_fail_reason": would_fail,
        "amount": db.fmt_amount(paise), "amount_paise": paise, "to": label,
        "moved_money": False, "simulated": True,
    }