"""
Run a SYNTHETIC demo user through categorization, budget summary, alerts, forecast, recurring payments and tips.
Run:  python -m src.phase2.run_demo --user 1
"""
import argparse

import pandas as pd

from src.phase2 import budget_engine, config, make_demo_users
from src.phase2.adapters import from_api_json
from src.phase2.budget_engine import format_inr
from src.phase2.predictor import CategoryPredictor


def line(char="=", n=78):
    print(char * n)


def main(user):
    path = config.DEMO_DIR / f"SYNTHETIC_demo_user_{user}.csv"
    if not path.exists():
        print("[demo] synthetic files not found, generating them ...")
        make_demo_users.main()
    line()
    print(f"PHASE 2 DEMO | SYNTHETIC USER {user} | SYNTHETIC DATA, NOT REAL TRANSACTIONS")
    line()
    raw = pd.read_csv(path)
    df = from_api_json(raw.to_dict(orient="records"))
    predictor = CategoryPredictor()
    print(f"[model] ML model loaded: {predictor.model_loaded} ({predictor.model_name})")
    df = predictor.categorize_frame(df)

    print("\n1) CATEGORIZATION (rules first, ML fallback)")
    print(df["category_source"].value_counts().to_string())
    print("\nsample of categorized rows:")
    cols = ["timestamp", "amount", "direction", "merchant", "category", "category_source"]
    print(df[cols].head(12).to_string(index=False))

    res = budget_engine.analyze(df)
    s = res["summary"]
    print("\n" + "-" * 78)
    print(f"2) BUDGET SUMMARY for {res['month']}")
    print(f"   Income        : {format_inr(s['total_income'])}")
    print(f"   Spend         : {format_inr(s['total_spend'])}")
    print(f"   Invested      : {format_inr(s['invested'])}")
    print(f"   Net saved     : {format_inr(s['net_saved'])}")
    rate = s["savings_rate_pct"]
    print(f"   Savings rate  : {'n/a' if rate is None else f'{rate:.1f}%'}")
    print("\n   Spend by category:")
    for r in s["spend_by_category"]:
        print(f"   {r['category']:<32}{format_inr(r['amount']):>14}   {r['share_pct']:>5.1f}%")

    print("\n" + "-" * 78)
    print("3) INCOME vs SPEND by month")
    print(f"   {'month':<9}{'income':>14}{'spend':>14}{'invested':>14}{'net saved':>14}{'save %':>9}")
    for r in res["monthly_trend"]:
        sr = "n/a" if r["savings_rate_pct"] is None else f"{r['savings_rate_pct']:.0f}%"
        print(f"   {r['month']:<9}{format_inr(r['income']):>14}{format_inr(r['spend']):>14}"
              f"{format_inr(r['invested']):>14}{format_inr(r['net_saved']):>14}{sr:>9}")

    print("\n" + "-" * 78)
    print(f"4) ALERTS (limits are the 50/30/20 defaults, based on {res['limit_basis']})")
    if not res["alerts"]:
        print("   none")
    for a in res["alerts"]:
        print(f"   [{a['severity'].upper()}] {a['message']}")

    f = res["forecast"]
    print("\n" + "-" * 78)
    print(f"5) MONTH-END FORECAST ({f['days_elapsed']}/{f['days_in_month']} days elapsed, confidence: {f['confidence']})")
    print(f"   Spent so far : {format_inr(f['spent_so_far'])}")
    print(f"   Projected    : {format_inr(f['projected_month_end_spend'])}")

    print("\n" + "-" * 78)
    print("6) RECURRING PAYMENTS")
    if not res["recurring_payments"]:
        print("   none detected")
    for r in res["recurring_payments"]:
        print(f"   {r['merchant']:<22}{r['frequency']:<9}{format_inr(r['expected_amount']):>10}  "
              f"x{r['occurrences']}  next due {str(r['next_due_date'])[:10]}  [{r['status']}]")

    print("\n" + "-" * 78)
    print("7) SAVING TIPS")
    for i, t in enumerate(res["tips"], 1):
        print(f"   {i}. {t}")
    print("\n" + res["disclaimer"])
    line()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", type=int, default=1, choices=[1, 2, 3])
    main(ap.parse_args().user)