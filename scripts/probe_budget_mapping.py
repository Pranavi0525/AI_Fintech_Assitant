"""Find which `direction` value the Phase 2 budget service counts as spending.
Needs the budget service running on :8001. Run from the project root:
    python scripts\\probe_budget_mapping.py
Then set PHASE2_DIRECTION_OUT=<winning value> in .env (the gateway reads it)."""
import httpx

URL = "http://127.0.0.1:8001/analyze"
CANDIDATES = ["debit", "DEBIT", "Debit", "out", "DR", "dr", "outflow", "expense", None]


def txn(direction):
    return {"txn_id": "p1", "user_id": "u1", "timestamp": "2026-11-20T10:00:00+00:00", "amount": 1500.0,
            "direction": direction, "description": "Bill payment Demo Electricity Board",
            "merchant": "Demo Electricity Board", "category": None, "channel": "bill", "balance_after": None}


for d in CANDIDATES:
    try:
        r = httpx.post(URL, json={"transactions": [txn(d)]}, timeout=15)
        spend = (r.json().get("summary") or {}).get("total_spend") if r.status_code == 200 else None
        print(f"direction={d!r:10} HTTP {r.status_code}  total_spend={spend}")
    except Exception as exc:  # noqa: BLE001
        print(f"direction={d!r:10} ERROR {type(exc).__name__}: is the budget service running on :8001?")
        break
print("\nUse a value whose total_spend is 1500.0 (set PHASE2_DIRECTION_OUT in .env).")
