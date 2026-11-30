"""Investment planning maths (pure Python, Decimal, no network, no LLM): SIP projection and comparison, retirement
corpus, and portfolio analysis. Same style and limits as loan.py.

Conventions (stated in every response): SIP instalments are paid at the START of each month and compound monthly at
annual_return/12; retirement withdrawals are taken at the start of each month and rise with inflation once a year.
Returns are ASSUMPTIONS the user supplies, not forecasts.

Illustrative education only. Not licensed investment advice. Past performance does not guarantee future returns.
This is not SEBI-registered advice.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, getcontext

getcontext().prec = 40
CENT = Decimal("0.01")
DISCLAIMER = ("Illustrative projection for education only, using the return and inflation rates you entered as assumptions. "
              "Not licensed investment advice. Past performance does not guarantee future returns. "
              "This is not SEBI-registered advice.")
CONVENTION = ("SIP paid at the start of each month, compounded monthly at annual return / 12. Retirement withdrawals are "
              "taken at the start of each month and rise with inflation once a year.")
ASSET_CLASSES = ("Equity", "Debt", "Gold", "Cash", "Other")
MAX_YEARS, MAX_RETURN = 60, Decimal("30")


class PlanningError(ValueError):
    pass


def _d(x, name: str) -> Decimal:
    try:
        v = Decimal(str(x))
    except Exception as exc:  # noqa: BLE001
        raise PlanningError(f"{name} must be a number") from exc
    if not v.is_finite():
        raise PlanningError(f"{name} must be a finite number")
    return v


def _q(x: Decimal) -> float:
    return float(x.quantize(CENT, rounding=ROUND_HALF_UP))


def _rate(pct, name: str, lo=Decimal("0"), hi=MAX_RETURN) -> Decimal:
    v = _d(pct, name)
    if not (lo <= v <= hi):
        raise PlanningError(f"{name} must be between {lo} and {hi}")
    return v


def _years(y, name="years", lo=1, hi=MAX_YEARS) -> int:
    v = _d(y, name)
    if v != v.to_integral_value() or not (lo <= v <= hi):
        raise PlanningError(f"{name} must be a whole number between {lo} and {hi}")
    return int(v)


def _grow(monthly: Decimal, annual_pct: Decimal, years: int, step_up_pct: Decimal) -> tuple[Decimal, Decimal, list[dict]]:
    """Value of a SIP (optional yearly step-up) after `years`; returns (value, invested, yearly rows)."""
    i = annual_pct / 12 / 100
    bal, invested, rows, pay = Decimal(0), Decimal(0), [], monthly
    for y in range(1, years + 1):
        for _ in range(12):
            bal = (bal + pay) * (1 + i)
            invested += pay
        rows.append({"year": y, "invested": _q(invested), "value": _q(bal)})
        pay = pay * (1 + step_up_pct / 100)
    return bal, invested, rows


def sip_projection(monthly, annual_return_pct, years, step_up_pct=0) -> dict:
    m = _d(monthly, "monthly")
    if not (Decimal("100") <= m <= Decimal("10000000")):
        raise PlanningError("monthly must be between 100 and 1,00,00,000")
    r, n, s = _rate(annual_return_pct, "annual_return_pct"), _years(years), _rate(step_up_pct, "step_up_pct", hi=Decimal(50))
    value, invested, rows = _grow(m, r, n, s)
    return {"monthly": _q(m), "annual_return_pct": float(r), "years": n, "step_up_pct": float(s),
            "total_invested": _q(invested), "future_value": _q(value), "estimated_gain": _q(value - invested),
            "yearly": rows, "convention": CONVENTION, "disclaimer": DISCLAIMER}


def sip_compare(amounts: list, annual_return_pct, years) -> dict:
    if not (2 <= len(amounts) <= 4):
        raise PlanningError("give 2 to 4 monthly amounts")
    runs = [sip_projection(a, annual_return_pct, years) for a in amounts]
    return {"options": [{k: r[k] for k in ("monthly", "total_invested", "future_value", "estimated_gain")} for r in runs],
            "annual_return_pct": runs[0]["annual_return_pct"], "years": runs[0]["years"],
            "convention": CONVENTION, "disclaimer": DISCLAIMER}


def _corpus_needed(monthly_expense_at_retirement: Decimal, inflation: Decimal, post_return: Decimal, years: int) -> Decimal:
    i = post_return / 12 / 100
    total, e = Decimal(0), monthly_expense_at_retirement
    for m in range(years * 12):
        if m and m % 12 == 0:
            e *= 1 + inflation / 100
        total += e / (1 + i) ** m
    return total


def retirement(current_age, retirement_age, life_expectancy, monthly_expense_today, inflation_pct, pre_return_pct,
               post_return_pct, current_corpus=0, monthly_sip=0, step_up_pct=0) -> dict:
    a, ra, le = _years(current_age, "current_age", 18, 80), _years(retirement_age, "retirement_age", 30, 85), \
        _years(life_expectancy, "life_expectancy", 40, 110)
    if not (a < ra < le):
        raise PlanningError("ages must satisfy current_age < retirement_age < life_expectancy")
    exp = _d(monthly_expense_today, "monthly_expense_today")
    if not (Decimal("1000") <= exp <= Decimal("10000000")):
        raise PlanningError("monthly_expense_today must be between 1,000 and 1,00,00,000")
    inf, pre, post = _rate(inflation_pct, "inflation_pct", hi=Decimal(20)), _rate(pre_return_pct, "pre_return_pct"), \
        _rate(post_return_pct, "post_return_pct")
    corpus0, sip, s = _d(current_corpus, "current_corpus"), _d(monthly_sip, "monthly_sip"), \
        _rate(step_up_pct, "step_up_pct", hi=Decimal(50))
    if corpus0 < 0 or sip < 0:
        raise PlanningError("current_corpus and monthly_sip cannot be negative")
    years_to, years_in = ra - a, le - ra
    exp_at = exp * (1 + inf / 100) ** years_to
    needed = _corpus_needed(exp_at, inf, post, years_in)
    i = pre / 12 / 100
    grown = corpus0 * (1 + i) ** (years_to * 12)
    sip_value = _grow(sip, pre, years_to, s)[0] if sip > 0 else Decimal(0)
    projected = grown + sip_value
    gap = needed - projected
    extra = Decimal(0)
    if gap > 0:   # flat extra monthly SIP, no step-up, that closes the gap
        factor = _grow(Decimal(1), pre, years_to, Decimal(0))[0]
        extra = gap / factor
    return {"years_to_retirement": years_to, "years_in_retirement": years_in,
            "monthly_expense_at_retirement": _q(exp_at), "corpus_needed": _q(needed),
            "projected_corpus": _q(projected), "of_which_existing_corpus": _q(grown), "of_which_sip": _q(sip_value),
            "gap": _q(max(gap, Decimal(0))), "on_track": gap <= 0,
            "extra_monthly_sip_needed": _q(extra),
            "assumptions": {"inflation_pct": float(inf), "pre_return_pct": float(pre), "post_return_pct": float(post),
                            "step_up_pct": float(s)},
            "convention": CONVENTION, "disclaimer": DISCLAIMER}


def portfolio_analysis(holdings: list[dict], target: dict | None = None) -> dict:
    if not (1 <= len(holdings) <= 30):
        raise PlanningError("give 1 to 30 holdings")
    rows, by_class = [], {c: Decimal(0) for c in ASSET_CLASSES}
    for h in holdings:
        cls = str(h.get("asset_class", "")).strip().title()
        if cls not in ASSET_CLASSES:
            raise PlanningError(f"asset_class must be one of {list(ASSET_CLASSES)}")
        v = _d(h.get("value"), "value")
        if v <= 0:
            raise PlanningError("every holding value must be above zero")
        rows.append({"name": str(h.get("name") or cls)[:60], "asset_class": cls, "value": v})
        by_class[cls] += v
    total = sum(r["value"] for r in rows)
    pcts = {c: by_class[c] / total * 100 for c in ASSET_CLASSES}
    hhi = sum((r["value"] / total) ** 2 for r in rows) * 10000   # 10000 = one holding, 10000/n = perfectly spread
    top = sorted(rows, key=lambda r: r["value"], reverse=True)
    flags = []
    if top[0]["value"] / total > Decimal("0.25") and len(rows) > 1:
        flags.append({"code": "single_holding_over_25", "text": f"{top[0]['name']} is {_q(top[0]['value'] / total * 100)}% "
                                                              "of the portfolio, so one holding drives the result."})
    if len(rows) == 1:
        flags.append({"code": "single_holding", "text": "The portfolio has a single holding."})
    if pcts["Equity"] > 80:
        flags.append({"code": "equity_over_80", "text": f"Equity is {_q(pcts['Equity'])}% of the portfolio."})
    if pcts["Debt"] + pcts["Cash"] + pcts["Gold"] == 0:
        flags.append({"code": "no_diversifier", "text": "There is no debt, cash or gold holding."})
    out = {"total_value": _q(total),
           "allocation": [{"asset_class": c, "value": _q(by_class[c]), "pct": _q(pcts[c])}
                          for c in ASSET_CLASSES if by_class[c] > 0],
           "holdings": [{"name": r["name"], "asset_class": r["asset_class"], "value": _q(r["value"]),
                         "pct": _q(r["value"] / total * 100)} for r in top],
           "concentration_hhi": _q(hhi), "flags": flags, "drift": None, "disclaimer": DISCLAIMER}
    if target:
        t = {str(k).strip().title(): _d(v, "target") for k, v in target.items()}
        if any(k not in ASSET_CLASSES for k in t) or any(v < 0 for v in t.values()) or abs(sum(t.values()) - 100) > Decimal("0.5"):
            raise PlanningError("target must use known asset classes, be non-negative and add up to 100")
        out["drift"] = [{"asset_class": c, "current_pct": _q(pcts[c]), "target_pct": _q(t.get(c, Decimal(0))),
                         "difference_pct": _q(pcts[c] - t.get(c, Decimal(0)))}
                        for c in ASSET_CLASSES if pcts[c] > 0 or t.get(c, 0) > 0]
    return out
