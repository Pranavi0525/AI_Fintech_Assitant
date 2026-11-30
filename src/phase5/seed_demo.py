"""Create SIMULATED demo users, accounts, beneficiaries, bills and ~40 past transactions each.
Run: python -m src.phase5.seed_demo --reset
Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system."""
from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta, timezone

from . import audit, config, db, services

DEMO_USERS = [("asha_demo", "Asha Demo (SIMULATED)", 8_500_000),     # INR 85,000
              ("ravi_demo", "Ravi Demo (SIMULATED)", 18_000_000),    # INR 1,80,000
              ("meera_demo", "Meera Demo (SIMULATED)", 800_000)]     # INR 8,000
ADMIN = ("admin_demo", "Admin Demo (SIMULATED)", 0)
EXTERNAL = {"asha_demo": ("Demo Landlord", "SIMEXT000001"),
            "ravi_demo": ("Offshore Demo Ltd", "SIMEXT999999"),
            "meera_demo": ("Demo Tutor", "SIMEXT000003")}


def build_history(rng, now, ben_names):
    rows = []
    for m in range(1, 7):
        rows.append(("BILL_PAYMENT", "Demo Electricity Board", "Utilities",
                     rng.randint(140_000, 160_000), now - timedelta(days=30 * m + rng.randint(-1, 1))))
        rows.append(("BILL_PAYMENT", "Demo Broadband Co", "Utilities", 99_900,
                     now - timedelta(days=30 * m + 2 + rng.randint(-1, 1))))
        rows.append(("BILL_PAYMENT", "Demo Mobile Recharge", "Bills & Recharge", 29_900,
                     now - timedelta(days=30 * m + 4 + rng.randint(-1, 1))))
    for w in range(1, 13):
        rows.append(("BILL_PAYMENT", "Demo Grocery Mart", "Groceries", rng.randint(80_000, 250_000),
                     now - timedelta(days=7 * w + rng.randint(-1, 1))))
    for _ in range(10):
        rows.append(("TRANSFER", rng.choice(ben_names), "Transfers", rng.randint(50_000, 500_000),
                     now - timedelta(days=rng.randint(3, 170))))
    return rows  # 6*3 + 12 + 10 = 40


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete the SIMULATED DB and start fresh")
    args = ap.parse_args()
    print("=" * 70, "\n" + config.DISCLAIMER, "\n" + "=" * 70)
    if args.reset and config.DB_PATH.exists():
        try:
            config.DB_PATH.unlink()
            db._READY.clear()
            print(f"[seed] removed old DB {config.DB_PATH}")
        except PermissionError:
            raise SystemExit("[seed] DB file is locked by another program. Close it and retry.")
    db.init_db()
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username='asha_demo'").fetchone():
            raise SystemExit("[seed] demo users already exist. Re-run with --reset.")
    rng = random.Random(config.SEED)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = now.date()

    print("[seed] creating SIMULATED users and accounts ...")
    ids, numbers = {}, {}
    for uname, full, bal in DEMO_USERS + [ADMIN]:
        number = "SIM0" + f"{rng.randrange(10 ** 10):010d}"
        role = "admin" if uname == ADMIN[0] else "user"
        u = services.register(uname, config.DEMO_PASSWORD, full, role=role,
                              opening_balance_paise=bal, account_number=number)
        ids[uname], numbers[uname] = u["id"], number
        print(f"  - {uname:<11} role={role:<5} account={number[:4]}******{number[-4:]}  (SIMULATED)")

    print("[seed] adding beneficiaries ...")
    plan = {"asha_demo": [("Ravi (demo)", "ravi_demo"), ("Meera (demo)", "meera_demo")],
            "ravi_demo": [("Asha (demo)", "asha_demo")],
            "meera_demo": [("Asha (demo)", "asha_demo")]}
    ben_names = {}
    for uname, links in plan.items():
        names = []
        for label, other in links:
            services.add_beneficiary(ids[uname], label, numbers[other]); names.append(label)
        ext_name, ext_no = EXTERNAL[uname]
        services.add_beneficiary(ids[uname], ext_name, ext_no); names.append(ext_name)
        ben_names[uname] = names

    print("[seed] scheduling bills and inserting ~40 past transactions per user ...")
    for uname, _, _ in DEMO_USERS:
        uid = ids[uname]
        services.schedule_bill(uid, "Demo Electricity Board", "1500.00", (today + timedelta(days=5)).isoformat(), True)
        services.schedule_bill(uid, "Demo Broadband Co", "999.00", (today - timedelta(days=3)).isoformat(), True)
        services.schedule_bill(uid, "Demo Water Dept", "350.00", (today + timedelta(days=20)).isoformat(), False)
        history = build_history(rng, now, ben_names[uname])
        with db.session() as conn:
            acct = conn.execute("SELECT id FROM accounts WHERE user_id=?", (uid,)).fetchone()["id"]
            with db.transaction(conn):
                for i, (ptype, label, cat, paise, dt) in enumerate(sorted(history, key=lambda r: r[4])):
                    ts = dt.isoformat(timespec="seconds")
                    conn.execute(
                        "INSERT INTO transactions(user_id, idempotency_key, request_hash, from_account_id, "
                        "to_label, amount_paise, type, status, category, fraud_score, fraud_decision, "
                        "fraud_reasons, note, created_at, updated_at) VALUES (?,?,?,?,?,?,?,'COMPLETED',?,"
                        "NULL,'NOT_SCREENED_SEED','[]','SIMULATED seed history',?,?)",
                        (uid, f"seed-{uid}-{i:03d}", "seed", acct, label, paise, ptype, cat, ts, ts))
                audit.log_event("seed_demo", "SEED_HISTORY_INSERTED", f"user:{uid}",
                                {"rows": len(history), "simulated": True}, conn=conn)
        print(f"  - {uname}: {len(history)} past SIMULATED transactions, 3 bills")

    print("\n[seed] done. Demo usernames: " + ", ".join(u for u, _, _ in DEMO_USERS) + f", {ADMIN[0]} (admin)")
    print("[seed] NOTE: passwords are demo-only (see DEMO_PASSWORD in config.py). Everything is SIMULATED.")
    print(f"[seed] DB: {config.DB_PATH}")


if __name__ == "__main__":
    main()