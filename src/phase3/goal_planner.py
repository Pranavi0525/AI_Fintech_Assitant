"""
Goal planner: required monthly SIP and an ILLUSTRATIVE Monte Carlo range.
Model: SIP paid at the start of each month; monthly log-returns ~ Normal(mu, sigma) with
median annual growth = historical CAGR of the mix and sigma = historical annual volatility / sqrt(12).
Fixed seed -> identical results every run. Nominal rupees; no tax, inflation or costs.
"""
from __future__ import annotations

from typing import Dict

import numpy as np

from src.phase3 import config as cfg


def required_sip_deterministic(goal: float, years: float, savings: float, annual_return: float) -> float:
    n = max(int(round(years * 12)), 1)
    r = (1 + annual_return) ** (1 / 12) - 1
    growth = (1 + r) ** n
    factor = n if abs(r) < 1e-12 else (growth - 1) / r * (1 + r)
    need = goal - savings * growth
    return max(need / factor, 0.0)


def _simulate_AB(savings: float, n_months: int, annual_return: float, annual_vol: float,
                 n_sims: int, seed: int):
    rng = np.random.default_rng(seed)
    mu_m = np.log1p(annual_return) / 12.0
    sd_m = annual_vol / np.sqrt(12.0)
    A = np.full(n_sims, float(savings))
    B = np.zeros(n_sims)
    for _ in range(n_months):
        g = np.exp(mu_m + sd_m * rng.standard_normal(n_sims))
        A = A * g
        B = (B + 1.0) * g
    return A, B                                  # terminal wealth = A + sip * B


def plan_goal(goal_amount: float, years: float, current_savings: float, monthly_sip: float,
              annual_return: float, annual_vol: float, n_sims: int = cfg.MC_SIMS, seed: int = cfg.MC_SEED) -> Dict:
    if goal_amount <= 0 or years <= 0:
        raise ValueError("goal_amount and years must be positive")
    if annual_return <= -1:
        raise ValueError("annual_return must be above -100%")
    n = max(int(round(years * 12)), 1)
    A, B = _simulate_AB(current_savings, n, annual_return, max(annual_vol, 0.0), n_sims, seed)
    terminal = A + monthly_sip * B
    need = np.maximum((goal_amount - A) / B, 0.0)            # SIP needed in each simulated path
    sip_for = {f"p{int(p * 100)}": round(float(np.quantile(need, p)), 0) for p in (0.5, 0.75, 0.9)}
    invested = current_savings + monthly_sip * n
    return {
        "label": "ILLUSTRATIVE simulation based on historical return/volatility, not a prediction or guarantee.",
        "inputs": dict(goal_amount=goal_amount, years=years, months=n, current_savings=current_savings, monthly_sip=monthly_sip),
        "assumptions": dict(annual_return_pct=round(annual_return * 100, 2), annual_volatility_pct=round(annual_vol * 100, 2),
                            simulations=n_sims, seed=seed, sip_timing="start of month", currency="nominal INR"),
        "required_monthly_sip_at_expected_return": round(required_sip_deterministic(goal_amount, years, current_savings, annual_return), 0),
        "required_monthly_sip_for_probability": {
            "50%": sip_for["p50"], "75%": sip_for["p75"], "90%": sip_for["p90"]},
        "with_your_sip": {
            "total_invested": round(invested, 0),
            "probability_of_reaching_goal_pct": round(float((terminal >= goal_amount).mean() * 100), 1),
            "outcome_p10": round(float(np.quantile(terminal, 0.10)), 0),
            "outcome_p50": round(float(np.quantile(terminal, 0.50)), 0),
            "outcome_p90": round(float(np.quantile(terminal, 0.90)), 0)},
        "disclaimer": cfg.DISCLAIMER,
    }


if __name__ == "__main__":
    out = plan_goal(2500000, 10, 100000, 10000, 0.10, 0.12)
    print("SAMPLE inputs (10% return, 12% vol are placeholders for this self-test only):")
    for k, v in out.items():
        print(f"  {k}: {v}")