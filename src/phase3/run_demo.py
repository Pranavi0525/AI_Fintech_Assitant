"""
Screenshot-friendly demo: 3 SAMPLE questionnaire answer sets -> band, allocation, funds with reasons,
backtest result and a goal plan.   Run:  python -m src.phase3.run_demo
"""
from __future__ import annotations

import argparse
import textwrap

import pandas as pd

from src.phase3 import backtest
from src.phase3 import config as cfg
from src.phase3 import data_loader as dl
from src.phase3.allocation import load_context, recommend
from src.phase3.goal_planner import plan_goal
from src.phase3.risk_profile import score_answers

DEMOS = [
    dict(label="SAMPLE A - young, long horizon (demo answers, not a real person)",
         answers=dict(age="18_25", income_stability="stable", dependents="none", horizon="gt_10", goal="wealth_creation",
                      loss_tolerance="buy_more", experience="regular_investor", emergency_fund="3_6_months"),
         goal=dict(goal_amount=5000000, years=15, current_savings=200000, monthly_sip=15000)),
    dict(label="SAMPLE B - mid-career, moderate (demo answers, not a real person)",
         answers=dict(age="36_45", income_stability="variable", dependents="two_three", horizon="5_10", goal="balanced_growth",
                      loss_tolerance="hold", experience="basic_mf", emergency_fund="lt_3_months"),
         goal=dict(goal_amount=2500000, years=10, current_savings=100000, monthly_sip=10000)),
    dict(label="SAMPLE C - short horizon, cap rule demo (demo answers, not a real person)",
         answers=dict(age="46_55", income_stability="stable", dependents="one", horizon="lt_3", goal="regular_income",
                      loss_tolerance="sell_some", experience="basic_mf", emergency_fund="3_6_months"),
         goal=dict(goal_amount=1000000, years=3, current_savings=200000, monthly_sip=15000)),
]


def _wrap(text: str, indent: str = "      ") -> str:
    return textwrap.fill(text, width=110, initial_indent=indent, subsequent_indent=indent)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rerun-backtest", action="store_true")
    args = ap.parse_args()
    pd.set_option("display.width", 200)
    print("=" * 110)
    print("AI-POWERED FINTECH ASSISTANT - PHASE 3: INVESTMENT RECOMMENDATIONS (DEMO)")
    print("=" * 110)
    print(cfg.DISCLAIMER)
    try:
        ctx = load_context(prefer_cache=True)
    except Exception as exc:
        print(f"\nCannot load data: {exc}\nRun the pipeline first: fund_universe, then metrics.")
        return
    print(f"Data as of {ctx.data_as_of} | funds in universe: {len(ctx.universe)} | risk-free: {dl.rf_description()}")
    bt = backtest.run_all(save=True, verbose=False) if args.rerun_backtest else backtest.load_or_run()
    if bt is None or bt.empty:
        print("(No backtest available - run: python -m src.phase3.backtest)")

    for demo in DEMOS:
        print("\n" + "#" * 110)
        print(demo["label"])
        print("#" * 110)
        prof = score_answers(demo["answers"])
        print(f"\n1) RISK PROFILE: score {prof['score']:.0f}/100 -> {prof['band']}"
              + (f"  (score alone: {prof['score_band']}; cap applied)" if prof["caps_applied"] else ""))
        for r in prof["reasons"]:
            print(_wrap("- " + r, "   "))
        rec = recommend(prof["band"], ctx, include_mean_variance=True)
        print("\n2) TARGET ALLOCATION")
        print(pd.DataFrame(rec["allocation"]).to_string(index=False))
        print(_wrap(rec["allocation_rationale"], "   "))
        print("\n3) RECOMMENDED FUNDS (weights sum to %.1f%%)" % rec["weights_sum_pct"])
        tab = pd.DataFrame([{"weight_%": p["weight_pct"], "class": p["asset_class"], "code": p["scheme_code"],
                             "fund": p["scheme_name"][:52]} for p in rec["funds"]])
        print(tab.to_string(index=False))
        print("\n   Why these funds:")
        for p in rec["funds"]:
            print(_wrap("* " + p["reason"], "   "))
        for n in rec["notes"]:
            print("   note:", n)
        mv = rec.get("mean_variance_comparison", {})
        if mv.get("available"):
            ms = mv["max_sharpe"]
            print(f"\n   [COMPARISON ONLY] Max-Sharpe mean-variance mix over the same funds: expected return "
                  f"{ms['expected_return_pct']}%, volatility {ms['volatility_pct']}%, Sharpe {ms['sharpe']} (historical, noisy; "
                  f"not the recommendation).")
        print("\n4) BACKTEST (annual rebalance, ranks use only past data)")
        if bt is not None and not bt.empty:
            sub = bt[bt["band"] == prof["band"]]
            for r in sub.itertuples():
                print(f"   {r.strategy:<40} CAGR {r.cagr_pct:>6.2f}% | vol {r.vol_pct:>5.2f}% | Sharpe {r.sharpe:>5.2f} | "
                      f"maxDD {r.max_drawdown_pct:>7.2f}% | {cfg.fmt_inr(cfg.INITIAL_INVESTMENT)} -> {cfg.fmt_inr(r.final_value_inr)}"
                      f"  ({r.start} to {r.end})")
            print(f"   Chart: reports\\backtest_{cfg.band_slug(prof['band'])}.png | Survivorship bias applies (see backtest_notes.txt).")
        print("\n5) GOAL PLAN (illustrative)")
        st = rec["portfolio_historical_stats"]
        if not st.get("available"):
            print("   Not available:", st.get("reason"))
        else:
            g = demo["goal"]
            plan = plan_goal(g["goal_amount"], g["years"], g["current_savings"], g["monthly_sip"], st["cagr"], st["vol"])
            print(f"   Goal {cfg.fmt_inr(g['goal_amount'])} in {g['years']} years | savings {cfg.fmt_inr(g['current_savings'])} | "
                  f"SIP {cfg.fmt_inr(g['monthly_sip'])}/month")
            print(f"   Mix history ({st['start'].date()} to {st['end'].date()}): CAGR {st['cagr'] * 100:.2f}%, volatility {st['vol'] * 100:.2f}%")
            print(f"   Required SIP at expected return : {cfg.fmt_inr(plan['required_monthly_sip_at_expected_return'])}/month")
            print(f"   SIP for 50% / 75% / 90% chance  : " + " / ".join(
                cfg.fmt_inr(v) for v in plan["required_monthly_sip_for_probability"].values()))
            w = plan["with_your_sip"]
            print(f"   With your SIP: chance of reaching goal {w['probability_of_reaching_goal_pct']}% | outcomes "
                  f"P10 {cfg.fmt_inr(w['outcome_p10'])}, P50 {cfg.fmt_inr(w['outcome_p50'])}, P90 {cfg.fmt_inr(w['outcome_p90'])}")
            print("   " + plan["label"])
        print("\n" + cfg.DISCLAIMER)


if __name__ == "__main__":
    main()