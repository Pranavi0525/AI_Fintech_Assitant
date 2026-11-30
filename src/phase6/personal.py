"""Personal-finance helpers for the gateway: manual entries, budget limits, yearly summary.

All money is handled as integer paise (Decimal in, int out). Nothing here calls an LLM, and nothing here moves
money: manual entries are the user's own notes, stored in the gateway database only.

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Phase 2 category names (the keys returned in /analyze "limits_used").
CATEGORIES = [
    "Rent & Housing", "Groceries", "Utilities & Bills", "Transport & Travel", "Health", "Education",
    "EMI & Loans", "Food & Dining", "Shopping", "Entertainment & Subscriptions", "Transfers",
    "Cash Withdrawal", "Other",
]
MAX_AMOUNT_PAISE = 10_000_000_00  # Rs 10 crore: a sanity cap for a demo
YEAR_RE = re.compile(r"^\d{4}$")
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class PersonalError(ValueError):
    pass


def to_paise(value) -> int:
    """Rupees (str/int/float) -> integer paise; rejects NaN, negatives, zero and more than 2 decimals."""
    try:
        d = Decimal(str(value).strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise PersonalError("amount must be a number")
    if not d.is_finite():
        raise PersonalError("amount must be a number")
    if d <= 0:
        raise PersonalError("amount must be greater than zero")
    if d != d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        raise PersonalError("amount can have at most 2 decimal places")
    paise = int((d * 100).to_integral_value(rounding=ROUND_HALF_UP))
    if paise > MAX_AMOUNT_PAISE:
        raise PersonalError("amount is too large")
    return paise


def check_date(value: str) -> str:
    try:
        d = date.fromisoformat(str(value))
    except ValueError:
        raise PersonalError("date must be YYYY-MM-DD")
    if d.year < 2000 or d > date(date.today().year + 1, 12, 31):
        raise PersonalError("date is out of the supported range")
    return d.isoformat()


def check_category(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    if value not in CATEGORIES:
        raise PersonalError("unknown category")
    return value


def check_limits(limits: dict) -> dict[str, int]:
    """{category: rupees} -> {category: paise}. A blank/None value means 'no custom limit' and is dropped."""
    out: dict[str, int] = {}
    for cat, val in (limits or {}).items():
        if cat not in CATEGORIES:
            raise PersonalError(f"unknown category: {cat}")
        if val is None or str(val).strip() == "":
            continue
        try:
            out[cat] = to_paise(val)
        except PersonalError as exc:
            raise PersonalError(f"{cat}: {exc}")
    return out


def _clock(entry_id) -> str:
    """Unique time of day per entry (inside 12:00-12:59) so Phase 2 does not merge identical same-day entries."""
    s = int(entry_id) % 3600
    return f"12:{s // 60:02d}:{s % 60:02d}"


def entry_to_budget_txn(e: dict) -> dict:
    """Map one manual entry to the Phase 2 TxnIn schema."""
    out = {"txn_id": f"m{e['id']}", "user_id": str(e["user_id"]), "timestamp": f"{e['entry_date']}T{_clock(e['id'])}",
           "amount": float(Decimal(e["amount"])), "direction": e["kind"], "description": e["description"]}
    if e.get("category"):
        out["category"] = e["category"]
    return out


def _paise(amount) -> int:
    try:
        return int((Decimal(str(amount)) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return 0


def _rs(paise: int) -> float:
    return round(paise / 100, 2)


def yearly_summary(year: str, entries: list[dict], payments: list[dict]) -> dict:
    """Totals per month and per category for one calendar year.

    Sources: the user's manual entries (credit = income, debit = spend) and COMPLETED simulated payments (spend).
    """
    if not YEAR_RE.match(year or ""):
        raise PersonalError("year must be YYYY")
    months = {f"{year}-{m:02d}": {"income": 0, "spend": 0} for m in range(1, 13)}
    cats: dict[str, int] = {}
    for e in entries:
        m = e["entry_date"][:7]
        if m not in months:
            continue
        p = _paise(e["amount"])
        if e["kind"] == "credit":
            months[m]["income"] += p
        else:
            months[m]["spend"] += p
            cats[e.get("category") or "Uncategorised"] = cats.get(e.get("category") or "Uncategorised", 0) + p
    n_pay = 0
    for t in payments:
        m = (t.get("created_at") or "")[:7]
        if m not in months or t.get("status") != "COMPLETED":
            continue
        p = _paise(t.get("amount", 0))
        months[m]["spend"] += p
        n_pay += 1
        c = t.get("category") or "Uncategorised"
        cats[c] = cats.get(c, 0) + p
    rows, ti, ts = [], 0, 0
    for m, v in months.items():
        net = v["income"] - v["spend"]
        rows.append({"month": m, "income": _rs(v["income"]), "spend": _rs(v["spend"]), "net_saved": _rs(net),
                     "savings_rate_pct": round(net / v["income"] * 100, 1) if v["income"] > 0 else None})
        ti += v["income"]; ts += v["spend"]
    by_cat = [{"category": c, "amount": _rs(a), "share_pct": round(a / ts * 100, 1) if ts else 0.0}
              for c, a in sorted(cats.items(), key=lambda kv: -kv[1])]
    return {"year": year,
            "totals": {"income": _rs(ti), "spend": _rs(ts), "net_saved": _rs(ti - ts),
                       "savings_rate_pct": round((ti - ts) / ti * 100, 1) if ti > 0 else None},
            "months": rows, "spend_by_category": by_cat,
            "sources": {"manual_entries": len(entries), "completed_payments": n_pay}}
