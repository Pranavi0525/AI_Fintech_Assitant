"""
Budget engine for Phase 2: monthly summary, income vs spend, savings rate, 50/30/20 default limits,
overspend alerts, month-end forecast, recurring payments and rule-based saving tips.

Input: a DataFrame in the shared schema with a 'category' column (from CategoryPredictor.categorize_frame).
Money is INR. Educational insights only.
"""
import calendar

import numpy as np
import pandas as pd

from src.phase2 import config
from src.phase2.recurring import detect_recurring

# 50/30/20 starting point as percent of monthly income: needs 50, wants 30, savings 20 (not limited here).
DEFAULT_LIMIT_PCT = {
    # needs (50)
    "Rent & Housing": 22, "Groceries": 8, "Utilities & Bills": 5, "Transport & Travel": 6,
    "Health": 3, "Education": 2, "EMI & Loans": 4,
    # wants (30)
    "Food & Dining": 10, "Shopping": 8, "Entertainment & Subscriptions": 5,
    "Transfers": 3, "Cash Withdrawal": 2, "Other": 2,
}
SAVINGS_TARGET_PCT = 20.0
NEAR_RATIO = 0.90
_SEV_ORDER = {"high": 0, "medium": 1, "low": 2}


def format_inr(x):
    """Rs with Indian digit grouping, rounded to whole rupees: Rs 1,23,456."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "n/a"
    if np.isnan(v):
        return "n/a"
    neg = v < 0
    s = str(int(round(abs(v))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return ("-" if neg else "") + "Rs " + s


def _prepare(df):
    d = df.copy()
    if d.empty:
        raise ValueError("No transactions to analyze.")
    d["timestamp"] = pd.to_datetime(d["timestamp"])
    d["amount"] = pd.to_numeric(d["amount"], errors="coerce")
    d = d.dropna(subset=["timestamp", "amount"])
    if d.empty:
        raise ValueError("No transactions with a valid amount and timestamp.")
    if "category" not in d.columns:
        d["category"] = "Other"
    d["category"] = d["category"].fillna("").astype(str)
    d.loc[d["category"] == "", "category"] = "Other"
    d["month"] = d["timestamp"].dt.strftime("%Y-%m")
    return d


def _resolve_month(d, month):
    months = sorted(d["month"].unique())
    if month is None:
        return months[-1], months
    if month not in months:
        raise ValueError(f"No transactions in month {month}. Available months: {', '.join(months)}")
    return month, months


def _month_stats(cur):
    credits = cur[cur["direction"] == "credit"]
    income_df = credits[credits["category"] == "Income & Salary"]
    income = float(income_df["amount"].sum())
    source = "income-tagged credits"
    if income == 0 and len(credits) > 0:
        income = float(credits["amount"].sum())
        source = "all credits (none were tagged as income)"
    debits = cur[cur["direction"] == "debit"]
    invested = float(debits.loc[debits["category"] == "Investments", "amount"].sum())
    spend = float(debits.loc[debits["category"] != "Investments", "amount"].sum())
    net_saved = income - spend
    rate = (net_saved / income * 100.0) if income > 0 else None
    return {"total_income": income, "total_spend": spend, "invested": invested,
            "net_saved": net_saved, "savings_rate_pct": rate, "income_source": source}


def _spend_by_category(cur):
    debits = cur[(cur["direction"] == "debit") & (cur["category"] != "Investments")]
    by_cat = debits.groupby("category")["amount"].sum().sort_values(ascending=False)
    total = float(by_cat.sum())
    return [{"category": c, "amount": float(a), "share_pct": (float(a) / total * 100.0) if total else 0.0}
            for c, a in by_cat.items()]


def _resolve_limits(income, limits, limit_type, include_defaults=True):
    """Return ({category: limit_in_rupees}, basis_text)."""
    limits = limits or {}
    out = {}
    if include_defaults and income > 0:
        out = {c: income * p / 100.0 for c, p in DEFAULT_LIMIT_PCT.items()}
    for cat, val in limits.items():
        if limit_type == "amount":
            out[cat] = float(val)
        else:
            if income <= 0:
                raise ValueError("Percent-of-income limits need income in the data. Use limit_type='amount'.")
            out[cat] = income * float(val) / 100.0
    if not out:
        return {}, "no income found in the data, so percent limits could not be applied"
    basis = f"monthly income of {format_inr(income)}" if income > 0 else "the limits you supplied"
    if limits:
        basis += " with your custom limits applied"
    return out, basis


def _forecast(d, month, spent_so_far, latest_month, income):
    y, m = map(int, month.split("-"))
    days_in_month = calendar.monthrange(y, m)[1]
    cur = d[d["month"] == month]
    if month != latest_month:
        days_elapsed = days_in_month
    else:
        days_elapsed = min(int(cur["timestamp"].max().day), days_in_month)
    complete = days_elapsed >= days_in_month
    if complete or days_elapsed <= 0:
        projected = spent_so_far
    else:
        projected = spent_so_far / days_elapsed * days_in_month
    if complete:
        confidence = "high (month complete)"
    elif days_elapsed < 7:
        confidence = "low"
    elif days_elapsed < 15:
        confidence = "medium"
    else:
        confidence = "high"
    return {"days_elapsed": days_elapsed, "days_in_month": days_in_month, "spent_so_far": float(spent_so_far),
            "projected_month_end_spend": float(projected), "confidence": confidence, "complete": complete}


def _recurring_list(d):
    rec = detect_recurring(d)
    rows = []
    for _, r in rec.iterrows():
        rows.append({
            "merchant": str(r["merchant"]), "category": str(r["category"]), "frequency": str(r["frequency"]),
            "expected_amount": float(r["expected_amount"]), "occurrences": int(r["occurrences"]),
            "last_date": str(pd.Timestamp(r["last_date"]).date()),
            "next_due_date": str(pd.Timestamp(r["next_due_date"]).date()),
            "regularity": float(r["regularity"]), "monthly_equivalent": float(r["monthly_equivalent"]),
            "status": str(r["status"]),
        })
    return rows


def _alerts(spend_rows, limits, stats, fc):
    alerts, over_info = [], []
    for r in spend_rows:
        cat, spent = r["category"], r["amount"]
        if cat not in limits:
            continue
        limit = limits[cat]
        ratio = spent / limit if limit > 0 else float("inf")
        if ratio > 1.0:
            over = spent - limit
            sev = "high" if ratio > 1.25 else "medium"
            alerts.append({"severity": sev, "category": cat, "type": "over_limit",
                           "message": f"{cat}: spent {format_inr(spent)}, over your {format_inr(limit)} limit "
                                      f"by {format_inr(over)}."})
            over_info.append((cat, over, limit, r["share_pct"]))
        elif ratio >= NEAR_RATIO:
            alerts.append({"severity": "low", "category": cat, "type": "near_limit",
                           "message": f"{cat}: at {ratio * 100:.0f}% of your {format_inr(limit)} limit."})
    rate = stats["savings_rate_pct"]
    if rate is not None:
        if rate < 0:
            alerts.append({"severity": "high", "category": None, "type": "negative_savings",
                           "message": f"You spent {format_inr(-stats['net_saved'])} more than you earned this month."})
        elif rate < SAVINGS_TARGET_PCT:
            alerts.append({"severity": "medium", "category": None, "type": "low_savings",
                           "message": f"Savings rate is {rate:.1f}%, below the {SAVINGS_TARGET_PCT:.0f}% target."})
    if (not fc["complete"]) and stats["total_income"] > 0 \
            and fc["projected_month_end_spend"] > stats["total_income"]:
        alerts.append({"severity": "medium", "category": None, "type": "forecast_overspend",
                       "message": f"At this pace you will spend about {format_inr(fc['projected_month_end_spend'])} "
                                  f"this month, above your income of {format_inr(stats['total_income'])}."})
    alerts.sort(key=lambda a: _SEV_ORDER.get(a["severity"], 9))
    return alerts, sorted(over_info, key=lambda t: -t[1])


def _tips(over_info, stats, recurring, fc):
    tips = []
    for cat, over, limit, share in over_info[:3]:
        tips.append(f"{cat} is {share:.0f}% of your spend, above your {format_inr(limit)} limit by "
                    f"{format_inr(over)}. Bringing it back to the limit would free that much each month.")
    rate, income = stats["savings_rate_pct"], stats["total_income"]
    if rate is not None and income > 0:
        if rate < SAVINGS_TARGET_PCT:
            gap = income * SAVINGS_TARGET_PCT / 100.0 - stats["net_saved"]
            tips.append(f"Your savings rate is {rate:.1f}% against a {SAVINGS_TARGET_PCT:.0f}% target. "
                        f"Saving {format_inr(gap)} more a month would reach it.")
        elif stats["invested"] == 0:
            tips.append(f"You saved {format_inr(stats['net_saved'])} but invested nothing this month. "
                        f"Consider moving part of the surplus into a regular investment (for example a SIP).")
        else:
            tips.append(f"You saved {format_inr(stats['net_saved'])} ({rate:.1f}% of income) and invested "
                        f"{format_inr(stats['invested'])}. Keep the habit going.")
    active = [r for r in recurring if r["status"] == "active"]
    if active:
        total = sum(r["monthly_equivalent"] for r in active)
        top = max(active, key=lambda r: r["monthly_equivalent"])
        tips.append(f"{len(active)} recurring payments cost about {format_inr(total)} a month. The largest is "
                    f"{top['merchant']} at {format_inr(top['monthly_equivalent'])} a month; cancel any you no longer use.")
    if (not fc["complete"]) and income > 0 and fc["projected_month_end_spend"] > income:
        tips.append(f"You are on track to spend {format_inr(fc['projected_month_end_spend'] - income)} more than "
                    f"your income this month. Slowing non-essential spending now is easier than catching up later.")
    if not tips:
        tips.append("Spending is within your limits this month. Keep tracking and revisit your limits monthly.")
    return tips[:6]


def analyze(df, limits=None, limit_type="percent_of_income", month=None):
    d = _prepare(df)
    month, months = _resolve_month(d, month)
    cur = d[d["month"] == month]
    stats = _month_stats(cur)
    spend_rows = _spend_by_category(cur)
    limit_amounts, basis = _resolve_limits(stats["total_income"], limits, limit_type)
    fc = _forecast(d, month, stats["total_spend"], months[-1], stats["total_income"])
    alerts, over_info = _alerts(spend_rows, limit_amounts, stats, fc)
    recurring = _recurring_list(d)

    trend = []
    for mth in months:
        s = _month_stats(d[d["month"] == mth])
        trend.append({"month": mth, "income": s["total_income"], "spend": s["total_spend"],
                      "invested": s["invested"], "net_saved": s["net_saved"],
                      "savings_rate_pct": s["savings_rate_pct"]})

    return {
        "month": month,
        "summary": {**stats, "spend_by_category": spend_rows},
        "monthly_trend": trend,
        "limits_used": {c: round(v, 2) for c, v in limit_amounts.items()},
        "limit_basis": basis,
        "alerts": alerts,
        "forecast": fc,
        "recurring_payments": recurring,
        "tips": _tips(over_info, stats, recurring, fc),
        "disclaimer": config.DISCLAIMER,
    }


def budget_check(df, limits, limit_type="amount", month=None):
    """Over / near / under status for ONLY the categories in `limits`."""
    d = _prepare(df)
    month, _ = _resolve_month(d, month)
    cur = d[d["month"] == month]
    stats = _month_stats(cur)
    limit_amounts, basis = _resolve_limits(stats["total_income"], limits, limit_type, include_defaults=False)
    debits = cur[cur["direction"] == "debit"].groupby("category")["amount"].sum()
    rows = []
    for cat, limit in limit_amounts.items():
        spent = float(debits.get(cat, 0.0))
        used = (spent / limit * 100.0) if limit > 0 else (float("inf") if spent > 0 else 0.0)
        status = "over" if used > 100 else ("near" if used >= NEAR_RATIO * 100 else "under")
        rows.append({"category": cat, "limit": round(limit, 2), "spent": round(spent, 2),
                     "remaining": round(limit - spent, 2),
                     "used_pct": None if used == float("inf") else round(used, 1), "status": status})
    return {"month": month, "limit_basis": basis, "categories": rows,
            "over_count": sum(1 for r in rows if r["status"] == "over"),
            "disclaimer": config.DISCLAIMER}