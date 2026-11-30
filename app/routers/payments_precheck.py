"""Phase 6 addition to Phase 5 (the ONE additive change): POST /payments/precheck.

Same body as POST /payments/transfer, requires the Bearer token, runs the EXISTING fraud hook
(src.phase5.fraud_hook) and returns the decision, score and SHAP reasons. It moves NO money,
creates NO transaction and does not touch balances. It writes one audit event: "PRECHECK".

It powers "Is this transaction safe?" in the chat. Mount it with two lines (see app/payments_main.py):
    from app.routers.payments_precheck import router as precheck_router
    app.include_router(precheck_router)

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from fastapi import APIRouter, Depends

from app.routers.payments import SimulatedRoute, TransferIn, current_user, ok
from src.phase5 import audit, config, db, fraud_hook, services

router = APIRouter(route_class=SimulatedRoute, tags=["phase5-simulated-payments"])

# Same mapping the real payment uses (services._execute_payment): what status the payment WOULD get.
_WOULD_STATUS = {"ALLOW": "COMPLETED", "REVIEW": "PENDING_REVIEW", "BLOCK": "BLOCKED"}


@router.post("/payments/precheck")
def precheck(body: TransferIn, user: dict = Depends(current_user)):
    paise = services._amount_to_paise(body.amount)  # 422 on bad amounts, same rules as a transfer

    # 1) Read-only lookups, mirroring services.transfer's prepare(): beneficiary, balances, rules.
    with db.session() as conn:
        acct = services._account_of(conn, user["id"])
        ben = conn.execute("SELECT * FROM beneficiaries WHERE id=? AND user_id=?",
                           (body.beneficiary_id, user["id"])).fetchone()
        if not ben:
            raise services.ServiceError("beneficiary not found", 404)
        if ben["internal_account_id"]:
            dest_acct = conn.execute("SELECT * FROM accounts WHERE id=?", (ben["internal_account_id"],)).fetchone()
            if dest_acct["id"] == acct["id"]:
                raise services.ServiceError("self-transfer is not allowed", 422)
            kind, name_dest, dest_old = "internal", fraud_hook.customer_name(dest_acct["id"]), dest_acct["balance_paise"]
        else:
            kind, name_dest, dest_old = "external", fraud_hook.external_name(ben["id"]), None
        label, ben_id = ben["name"], ben["id"]
        balance_paise, acct_id = acct["balance_paise"], acct["id"]
        problem = services._precheck(conn, acct_id, "TRANSFER", paise)  # limits / funds, informational only

    # 2) The existing fraud hook (HTTP call to Phase 1; no DB lock held).
    payload, flags = fraud_hook.build_payload("TRANSFER", paise, acct_id, balance_paise, kind, name_dest, dest_old)
    fraud = fraud_hook.check_fraud(payload)
    flags = flags + fraud.flags
    decision = fraud.decision

    # 3) Audit event only. No transaction row, no balance change.
    with db.session() as conn:
        audit.log_event(user["username"], "PRECHECK", f"user:{user['id']}", {
            "type": "TRANSFER", "amount_paise": paise, "to": label, "fraud_decision": decision,
            "fraud_score": fraud.score, "fraud_source": fraud.source, "fraud_flags": flags,
            "funds_or_limit_problem": problem, "simulated": True}, conn=conn)

    return ok({
        "precheck": True, "moved_money": False, "transaction_created": False,
        "decision": decision, "score": fraud.score, "reasons": fraud.reasons,
        "model": fraud.model, "source": fraud.source, "flags": flags,
        "would_status": _WOULD_STATUS.get(decision, "PENDING_REVIEW"),
        "funds_and_limits_problem": problem,
        "beneficiary": {"id": ben_id, "name": label}, "type": "TRANSFER",
        "amount": db.fmt_amount(paise), "amount_paise": paise, "currency": config.CURRENCY,
        "note": "Pre-check only. Use POST /payments/transfer with an Idempotency-Key to actually pay.",
    })
