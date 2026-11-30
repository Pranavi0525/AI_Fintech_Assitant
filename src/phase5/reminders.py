"""Due-bill reminders and locally computed recurring-payment suggestions
(the Phase 2 idea re-implemented against this DB; no Phase 2 code is imported)."""
from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta, timezone

from . import config, db


def suggest_recurring(user_id, conn=None, min_occurrences=3) -> list:
    own = conn is None
    if own:
        conn = db.connect()
    try:
        rows = conn.execute("SELECT to_label, amount_paise, created_at FROM transactions "
                            "WHERE user_id=? AND status='COMPLETED' ORDER BY created_at",
                            (user_id,)).fetchall()
        scheduled = {r["biller"].lower() for r in conn.execute(
            "SELECT biller FROM bills WHERE user_id=? AND recurring=1 AND status='PENDING'",
            (user_id,))}
    finally:
        if own:
            conn.close()
    groups = {}
    for r in rows:
        groups.setdefault(r["to_label"], []).append(r)
    out = []
    for label, items in groups.items():
        if len(items) < min_occurrences or label.lower() in scheduled:
            continue
        dates = [datetime.fromisoformat(i["created_at"]) for i in items]
        gaps = [(b - a).total_seconds() / 86400 for a, b in zip(dates, dates[1:])]
        gap = statistics.median(gaps)
        if 6 <= gap <= 8:
            cadence = "WEEKLY"
        elif 26 <= gap <= 35:
            cadence = "MONTHLY"
        else:
            continue
        if any(abs(g - gap) > config.RECURRING_GAP_TOLERANCE_DAYS for g in gaps):
            continue
        amounts = [i["amount_paise"] for i in items]
        med = statistics.median(amounts)
        if any(abs(a - med) > config.RECURRING_AMOUNT_TOLERANCE * med for a in amounts):
            continue
        nxt = (dates[-1] + timedelta(days=round(gap))).date()
        out.append({"biller": label, "cadence": cadence, "occurrences": len(items),
                    "typical_amount": db.fmt_amount(int(med)), "typical_amount_paise": int(med),
                    "last_paid": dates[-1].date().isoformat(), "suggested_next_due": nxt.isoformat(),
                    "simulated": True})
    return sorted(out, key=lambda x: x["biller"])


def get_reminders(user_id, window_days=None, today=None) -> dict:
    today = today or datetime.now(timezone.utc).date()
    window = window_days or config.REMINDER_WINDOW_DAYS
    overdue, upcoming = [], []
    with db.session() as conn:
        bills = conn.execute("SELECT * FROM bills WHERE user_id=? AND status='PENDING' "
                             "ORDER BY due_date", (user_id,)).fetchall()
        for b in bills:
            days = (date.fromisoformat(b["due_date"]) - today).days
            rem = conn.execute("SELECT id, status FROM reminders WHERE bill_id=? ORDER BY id DESC LIMIT 1",
                               (b["id"],)).fetchone()
            item = {"bill_id": b["id"], "biller": b["biller"], "due_date": b["due_date"],
                    "amount": db.fmt_amount(b["amount_paise"]), "days_until_due": days,
                    "recurring": bool(b["recurring"]),
                    "reminder_id": rem["id"] if rem else None,
                    "reminder_status": rem["status"] if rem else None, "simulated": True}
            if days < 0:
                overdue.append(item)
            elif days <= window:
                upcoming.append(item)
        suggestions = suggest_recurring(user_id, conn=conn)
    return {"as_of": today.isoformat(), "window_days": window, "overdue": overdue,
            "upcoming": upcoming, "suggested_recurring": suggestions, "simulated": True}