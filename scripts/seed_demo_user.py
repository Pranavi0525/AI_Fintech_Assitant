"""Give a demo user a repeatable, hand-checkable money history, through the gateway's own API.

    python scripts/seed_demo_user.py --username demo_balanced --password "Demo@12345" --profile balanced --reset

What it does
  1. logs in (or registers the user first if the login fails),
  2. with --reset, deletes this script's earlier entries (they end with " (demo)"; nothing else is touched),
  3. adds 6 FINISHED months of income and spending entries and saves budget limits,
  4. asks the chat the savings-plan question and prints what the planner saw.

Profiles (monthly averages over the 6 months are exact, so you can verify by hand):
  balanced     income 60,000 / spend 41,700  -> surplus 18,300 (30.5%): the plan recommends 14,600 a month
  high_saver   income 1,20,000 / spend 50,000
  overspender  income 40,000 / spend 46,000   -> negative surplus: the planner must decline to invent a plan
  no_income    spending only                  -> the planner must ask for income

Existing simulated PAYMENTS (made by the payments seed) are also counted by the app as spending, so the app's
average spend can be a little higher than the entries alone. This script prints both.

Not seeded here: the saved risk band (needed by the stock screen). Complete the 8-question form on the Invest page once.

Simulated data for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date

TAG = " (demo)"
QUESTION = ("Looking at the income suggest me a good savings plan that gives high interest and less tenure "
            "period with liquidity")

# (description, category, base amount, day of month, step). Month i uses base + step * ((i % 3) - 1), so the average
# over 6 months is exactly `base` and the numbers still look like a real, slightly varying history.
_BALANCED_SPEND = [
    ("Rent", "Rent & Housing", 15000, 5, 0),
    ("Big Bazaar groceries", "Groceries", 6500, 8, 500),
    ("Electricity and broadband", "Utilities & Bills", 2200, 10, 200),
    ("Metro and cab rides", "Transport & Travel", 3000, 12, 300),
    ("Home loan EMI", "EMI & Loans", 6000, 15, 0),
    ("Swiggy and restaurants", "Food & Dining", 3500, 18, 500),
    ("Clothes and online shopping", "Shopping", 3000, 22, 600),
    ("Streaming subscriptions", "Entertainment & Subscriptions", 1000, 25, 0),
    ("Doctor and pharmacy", "Health", 1500, 20, 500),
]

PROFILES: dict[str, dict] = {
    "balanced": {"salary": 60000, "spend": _BALANCED_SPEND},
    "high_saver": {"salary": 120000, "spend": [
        ("Rent", "Rent & Housing", 20000, 5, 0), ("Groceries", "Groceries", 8000, 8, 800),
        ("Utilities", "Utilities & Bills", 3000, 10, 300), ("Transport", "Transport & Travel", 4000, 12, 400),
        ("Dining", "Food & Dining", 5000, 18, 500), ("Shopping", "Shopping", 5000, 22, 500),
        ("Entertainment", "Entertainment & Subscriptions", 2000, 25, 0), ("Health", "Health", 3000, 20, 600)]},
    "overspender": {"salary": 40000, "spend": [
        ("Rent", "Rent & Housing", 14000, 5, 0), ("Groceries", "Groceries", 6000, 8, 600),
        ("Utilities", "Utilities & Bills", 2000, 10, 200), ("Transport", "Transport & Travel", 3000, 12, 300),
        ("Personal loan EMI", "EMI & Loans", 7000, 15, 0), ("Dining", "Food & Dining", 6000, 18, 900),
        ("Shopping", "Shopping", 6000, 22, 900), ("Entertainment", "Entertainment & Subscriptions", 2000, 25, 0)]},
    "no_income": {"salary": None, "spend": _BALANCED_SPEND},
}


def last_complete_months(today: date, n: int) -> list[tuple[int, int]]:
    """The n calendar months before today's month, oldest first."""
    y, m, out = today.year, today.month, []
    for _ in range(n):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append((y, m))
    return out[::-1]


def build_entries(profile: str, today: date, months: int = 6) -> list[dict]:
    """Pure function: the entry payloads (same shape as POST /entries) for a profile."""
    spec = PROFILES[profile]
    entries: list[dict] = []
    for i, (y, m) in enumerate(last_complete_months(today, months)):
        if spec["salary"]:
            entries.append({"entry_date": f"{y}-{m:02d}-01", "kind": "credit", "amount": float(spec["salary"]),
                            "description": "SALARY ACME" + TAG, "category": None})
        for desc, cat, base, day, step in spec["spend"]:
            entries.append({"entry_date": f"{y}-{m:02d}-{day:02d}", "kind": "debit",
                            "amount": float(base + step * ((i % 3) - 1)), "description": desc + TAG, "category": cat})
    return entries


def budget_limits(profile: str) -> dict[str, float]:
    """Monthly limits a little above each category's average, so most categories sit inside them."""
    return {cat: round(base * 1.15, -2) for _, cat, base, _, _ in PROFILES[profile]["spend"]}


def expected_averages(profile: str) -> dict:
    spec = PROFILES[profile]
    spend = sum(base for _, _, base, _, _ in spec["spend"])
    income = spec["salary"] or 0
    return {"avg_income": float(income), "avg_spend": float(spend), "avg_surplus": float(income - spend)}


# ---------------------------------------------------------------- talking to the gateway
def _find_token(data) -> str | None:
    if isinstance(data, dict):
        for key in ("access_token", "token"):
            if isinstance(data.get(key), str):
                return data[key]
        for v in data.values():
            t = _find_token(v)
            if t:
                return t
    return None


def main(argv=None) -> int:
    import httpx

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--gateway", default="http://127.0.0.1:8010")
    ap.add_argument("--username", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--full-name", default="Demo User")
    ap.add_argument("--profile", choices=sorted(PROFILES), default="balanced")
    ap.add_argument("--months", type=int, default=6)
    ap.add_argument("--reset", action="store_true", help="delete this script's earlier entries first")
    a = ap.parse_args(argv)

    with httpx.Client(base_url=a.gateway, timeout=60) as c:
        r = c.post("/auth/login", json={"username": a.username, "password": a.password})
        if r.status_code in (400, 401, 404, 422):
            rr = c.post("/auth/register", json={"username": a.username, "password": a.password, "full_name": a.full_name})
            if rr.status_code >= 400:
                print(f"Login failed and registering failed too: {rr.status_code} {rr.text[:200]}")
                return 1
            print("Registered a new user.")
            r = c.post("/auth/login", json={"username": a.username, "password": a.password})
        token = _find_token(r.json()) if r.status_code < 400 else None
        if not token:
            print(f"Could not log in: {r.status_code} {r.text[:200]}")
            return 1
        h = {"Authorization": f"Bearer {token}"}

        if a.reset:
            items = c.get("/entries", headers=h).json().get("data", {}).get("items", [])
            old = [e for e in items if str(e.get("description", "")).endswith(TAG)]
            for e in old:
                c.delete(f"/entries/{e['id']}", headers=h)
            print(f"Removed {len(old)} earlier demo entries.")

        entries = build_entries(a.profile, date.today(), a.months)
        failed = 0
        for e in entries:
            rr = c.post("/entries", json=e, headers=h)
            if rr.status_code >= 400:
                failed += 1
                print(f"  rejected {e['entry_date']} {e['description']}: {rr.status_code} {rr.text[:120]}")
        print(f"Added {len(entries) - failed} of {len(entries)} entries for profile '{a.profile}'.")

        rr = c.put("/budget", json={"limits": budget_limits(a.profile)}, headers=h)
        print("Budget limits saved." if rr.status_code < 400 else f"Budget limits not saved: {rr.status_code} {rr.text[:120]}")

        exp = expected_averages(a.profile)
        print(f"\nEntries alone should average: income {exp['avg_income']:,.2f}, spend {exp['avg_spend']:,.2f}, "
              f"surplus {exp['avg_surplus']:,.2f} a month.")
        out = c.post("/chat/agent", json={"message": QUESTION}, headers=h)
        if out.status_code == 404:
            out = c.post("/chat", json={"message": QUESTION}, headers=h)
        if out.status_code >= 400:
            print(f"Chat check failed: {out.status_code} {out.text[:200]}")
            return 1
        body = out.json()
        card = next((x for x in body.get("cards", []) if x.get("type") == "savings_plan"), None)
        print(f"Chat routed to: {body.get('intent')}")
        if card:
            d = card["data"]
            b = d.get("basis") or {}
            print(f"The app saw: income {b.get('avg_income')}, spend {b.get('avg_spend')}, surplus {b.get('avg_surplus')} "
                  f"({b.get('period_label')}). Status: {d.get('status')}; "
                  f"monthly saving: {(d.get('monthly_saving') or {}).get('amount')}")
        print("Number validation:", (body.get("agent") or {}).get("validation", {}).get("status", "n/a (plain /chat)"))
        print("\nNext: complete the risk questions on the Invest page, then ask 'which stocks suit me'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
