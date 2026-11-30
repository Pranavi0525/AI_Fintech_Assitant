"""Recurring-payment detection: same merchant, amount within 5%, interval near 7 / 30 / 365 days, >= 3 times."""
import numpy as np
import pandas as pd

# name, nominal days, tolerance in days, calendar offset used for the next due date
PERIODS = [
    ("weekly", 7, 1, pd.DateOffset(weeks=1)),
    ("monthly", 30, 4, pd.DateOffset(months=1)),
    ("yearly", 365, 10, pd.DateOffset(years=1)),
]
_MONTHLY_FACTOR = {"weekly": 52 / 12, "monthly": 1.0, "yearly": 1 / 12}
COLUMNS = ["merchant", "category", "frequency", "expected_amount", "occurrences", "last_date",
           "next_due_date", "regularity", "monthly_equivalent", "status"]


def _amount_clusters(g, tolerance):
    clusters = []
    for idx, amt in g["amount"].items():
        for c in clusters:
            if abs(amt - c["ref"]) <= tolerance * c["ref"]:
                c["idx"].append(idx)
                c["amts"].append(amt)
                c["ref"] = float(np.median(c["amts"]))
                break
        else:
            clusters.append({"ref": float(amt), "idx": [idx], "amts": [float(amt)]})
    return [g.loc[c["idx"]] for c in clusters]


def detect_recurring(df, min_occurrences=3, amount_tolerance=0.05, min_regularity=0.7):
    """Return a DataFrame of recurring payments with next due date and expected amount."""
    d = df[df["direction"] == "debit"].copy()
    d = d[d["merchant"].notna()]
    d = d[~d["merchant"].astype(str).str.strip().str.lower().isin({"", "unknown"})]
    if d.empty:
        return pd.DataFrame(columns=COLUMNS)
    d["timestamp"] = pd.to_datetime(d["timestamp"])
    d["day"] = d["timestamp"].dt.normalize()
    as_of = d["day"].max()
    rows = []
    for merchant, g in d.groupby("merchant"):
        g = g.sort_values("timestamp").reset_index(drop=True)
        for cluster in _amount_clusters(g, amount_tolerance):
            cluster = cluster.drop_duplicates("day").sort_values("day")
            if len(cluster) < min_occurrences:
                continue
            intervals = cluster["day"].diff().dt.days.dropna()
            best = None
            for name, days, tol, offset in PERIODS:
                share = float(intervals.between(days - tol, days + tol).mean())
                if best is None or share > best[0]:
                    best = (share, name, days, tol, offset)
            share, name, days, tol, offset = best
            if share < min_regularity:
                continue
            last = cluster["day"].iloc[-1]
            next_due = last + offset
            expected = float(np.median(cluster["amount"]))
            category = cluster["category"].mode().iloc[0] if "category" in cluster.columns and \
                cluster["category"].notna().any() else ""
            status = "active" if next_due >= as_of - pd.Timedelta(days=tol) else "possibly_inactive"
            rows.append({
                "merchant": merchant, "category": category, "frequency": name,
                "expected_amount": round(expected, 2), "occurrences": int(len(cluster)),
                "last_date": last, "next_due_date": next_due, "regularity": round(share, 2),
                "monthly_equivalent": round(expected * _MONTHLY_FACTOR[name], 2), "status": status,
            })
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    out = pd.DataFrame(rows).sort_values("monthly_equivalent", ascending=False).reset_index(drop=True)
    return out[COLUMNS]