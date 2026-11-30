"""Scripted SIMULATED run for screenshots. Needs the Phase 1 fraud API on port 8000 for real
fraud scores; if it is down you will see the FAIL-SAFE (PENDING_REVIEW) instead.
Run: python -m src.phase5.run_demo
Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system."""
from __future__ import annotations

import json
import uuid

from . import audit, config, db, reminders, services


def banner(n, title):
    print("\n" + "-" * 70 + f"\nSTEP {n}: {title}\n" + "-" * 70)


def show(view):
    print(f"  txn #{view['id']}  {view['type']}  INR {view['amount']}  to {view['to']}")
    print(f"  status={view['status']}  fraud_decision={view['fraud_decision']}  "
          f"fraud_score={view['fraud_score']}  category={view['category']}")
    if view["fraud_reasons"]:
        for r in view["fraud_reasons"]:
            print(f"    reason: {r['feature']} (shap={r['shap_value']}, {r['effect']})")
    if view["note"]:
        print(f"  note: {view['note']}")
    print(f"  idempotent_replay={view['idempotent_replay']}  [SIMULATED]")


def uid_of(username):
    with db.session() as conn:
        return conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()["id"]


def ben_id(user_id, part):
    return next(b["id"] for b in services.list_beneficiaries(user_id) if part.lower() in b["name"].lower())


def bal(user_id):
    return services.get_account(user_id)["balance"]


def main():
    run = uuid.uuid4().hex[:8]
    print("=" * 70, "\n" + config.DISCLAIMER, "\n" + "=" * 70)
    asha, ravi, meera, admin = (uid_of(u) for u in ("asha_demo", "ravi_demo", "meera_demo", "admin_demo"))

    banner(1, "Login (asha_demo)")
    out = services.login("asha_demo", config.DEMO_PASSWORD)
    print(f"  logged in as {out['user']['username']} (role={out['user']['role']}); "
          f"token issued, valid {out['expires_in']}s (token not shown)")

    banner(2, "Normal transfer INR 500.00 asha -> ravi (expect ALLOW; real call to fraud API)")
    key2 = f"demo-{run}-normal"
    v = services.transfer(asha, ben_id(asha, "ravi"), "500.00", key2, "rent share")
    show(v)

    banner(3, "Suspiciously large transfer: ravi sends his WHOLE balance to an external payee")
    big = services.get_account(ravi)["balance"]
    v3 = services.transfer(ravi, ben_id(ravi, "offshore"), big, f"demo-{run}-big", "urgent")
    print(f"  amount = entire balance INR {big}")
    show(v3)
    if v3["status"] == "PENDING_REVIEW" and v3["fraud_decision"] == "UNAVAILABLE":
        print("  (fraud service unreachable: FAIL-SAFE held the payment; nothing was approved)")

    banner(4, "Bill payment (asha pays the Demo Electricity Board bill)")
    bills = services.list_bills(asha, "PENDING")
    elec = next(b for b in bills if "Electricity" in b["biller"])
    show(services.pay_bill(asha, elec["id"], f"demo-{run}-bill"))

    banner(5, "Repeat step 2 with the SAME Idempotency-Key (must not double-debit)")
    before = bal(asha)
    again = services.transfer(asha, ben_id(asha, "ravi"), "500.00", key2, "rent share")
    show(again)
    print(f"  asha balance before replay INR {before}, after INR {bal(asha)}  -> unchanged: {before == bal(asha)}")

    banner(6, "Insufficient funds (meera tries INR 15,000.00 with about INR 8,000)")
    v6 = services.transfer(meera, ben_id(meera, "tutor"), "15000.00", f"demo-{run}-poor")
    show(v6)

    banner(7, "Reminders for asha")
    rem = reminders.get_reminders(asha)
    for label in ("overdue", "upcoming", "suggested_recurring"):
        print(f"  {label}:")
        for item in rem[label] or []:
            print("    ", json.dumps({k: item[k] for k in item if k != "simulated"}))
        if not rem[label]:
            print("     (none)")

    banner(8, "Admin review of a held transaction")
    pending = services.list_transactions(ravi, status="PENDING_REVIEW")["items"]
    if not pending:
        print("  no held payment yet; trying escalating transfers (ravi -> asha) to trigger REVIEW ...")
        for amt in ("5000.00", "20000.00", "50000.00", "90000.00"):
            t = services.transfer(ravi, ben_id(ravi, "asha"), amt, f"demo-{run}-probe-{amt}", "review probe")
            print(f"    INR {amt}: {t['status']} (decision={t['fraud_decision']}, score={t['fraud_score']})")
            if t["status"] == "PENDING_REVIEW":
                pending = [t]
                break
            if t["status"] == "BLOCKED":
                break
    if pending:
        show(services.review_decision(admin, pending[0]["id"], "APPROVE", "demo: verified with customer"))
    else:
        print("  the model did not return REVIEW for these amounts, so there was nothing to review.")
        print(f"  showing the admin reverse action on txn #{v['id']} instead")
        try:
            show(services.reverse_transaction(admin, v["id"], "demo reversal"))
        except services.ServiceError as exc:
            print(f"  reverse not possible: {exc.message}")

    banner(9, "Audit chain verification")
    print("  ", audit.verify_chain())
    for e in audit.last_events(6):
        print(f"   #{e['id']} {e['actor']:<12} {e['action']:<26} {e['entity']}")
    print("\nAll amounts SIMULATED. " + config.DISCLAIMER)


if __name__ == "__main__":
    main()