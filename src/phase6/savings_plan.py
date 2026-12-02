"""Personalised savings planner (pure Python, Decimal, no network, no LLM).

It answers "looking at my income, suggest a savings plan with high interest, short tenure and liquidity" by
  1. reading the user's OWN recorded income and spending (average of up to 3 complete months),
  2. working out a safe monthly saving (80% of the average surplus, or the amount the user typed),
  3. sizing an emergency fund (6 months of spending), and
  4. comparing what that monthly amount grows to in a savings account, a liquid fund and a recurring deposit.

RATES ARE ASSUMPTIONS. This project has no live rate feed, so each product has a LOW / TYPICAL / HIGH band that is
shown to the user as an assumption, and the user can override it by typing a rate ("RD at 7.25%"). The bands below
are rounded ranges taken from published 2026 rate pages (bank savings accounts, 6 to 12 month recurring deposits and
liquid fund category returns); they are not quotes and will go stale, so change them in RATE_BANDS when needed.

Conventions: deposits are made at the START of each month. Savings account and liquid fund compound monthly at
rate / 12. A recurring deposit compounds quarterly (the usual bank practice). Figures are before tax.

Illustrative education only. Not licensed investment advice. This is not SEBI-registered advice.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext

DISCLAIMER = ("Illustrative plan for education only. Rates are assumptions, not quotes, and returns on a liquid fund are "
              "not guaranteed. Computed by code from your own recorded transactions. Not licensed investment advice. "
              "This is not SEBI-registered advice.")
CENT = Decimal("0.01")
DEFAULT_TENURE, MIN_TENURE, MAX_TENURE = 12, 3, 60
MIN_MONTHLY, MAX_MONTHLY = Decimal("500"), Decimal("10000000")
RECOMMENDED_SHARE = 80          # % of average surplus; the rest is slack for months that cost more
EMERGENCY_MONTHS = 6
MAX_BASE_MONTHS = 3

# key -> (label, low %, typical %, high %)
RATE_BANDS = {
    "savings_account": ("Savings account", Decimal("2.5"), Decimal("3.0"), Decimal("4.0")),
    "liquid_fund": ("Liquid fund", Decimal("5.5"), Decimal("6.3"), Decimal("7.0")),
    "recurring_deposit": ("Recurring deposit", Decimal("5.5"), Decimal("6.25"), Decimal("7.0")),
}
OPTION_ORDER = ("savings_account", "liquid_fund", "recurring_deposit")
LIQUID_KEYS = ("savings_account", "liquid_fund")   # can be left without a penalty


def _q(x: Decimal) -> float:
    return float(x.quantize(CENT, rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- maths
def monthly_compound_maturity(monthly: Decimal, annual_pct: Decimal, months: int) -> Decimal:
    """Deposit at the start of each month, compounded monthly (savings account, liquid fund)."""
    i = annual_pct / 12 / 100
    bal = Decimal(0)
    for _ in range(months):
        bal = (bal + monthly) * (1 + i)
    return bal


def recurring_deposit_maturity(monthly: Decimal, annual_pct: Decimal, months: int) -> Decimal:
    """Bank RD: quarterly compounding; instalment k (0-based) earns (months - k) / 12 years."""
    with localcontext() as ctx:
        ctx.prec = 40
        q = 1 + annual_pct / 100 / 4
        total = Decimal(0)
        for k in range(months):
            total += monthly * q ** (Decimal(4 * (months - k)) / Decimal(12))
        return total


def _maturity(key: str, monthly: Decimal, pct: Decimal, months: int) -> Decimal:
    if key == "recurring_deposit":
        return recurring_deposit_maturity(monthly, pct, months)
    return monthly_compound_maturity(monthly, pct, months)


# ---------------------------------------------------------------- reading the user's request
_NUM = r"(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_UNIT = r"(?:\s*(lakhs?|lacs?|k|thousand))?"
_MULT = {"lakh": 100_000, "lac": 100_000, "thousand": 1_000, "k": 1_000}
_MONTHLY = [
    re.compile(r"(?:₹|\brs\.?|\binr\b)?\s*" + _NUM + _UNIT + r"\s*(?:rupees?|rs\.?)?\s*(?:a|per|every|each|/)\s*month\b", re.I),
    re.compile(r"(?:₹|\brs\.?|\binr\b)?\s*" + _NUM + _UNIT + r"\s*monthly\b", re.I),
    re.compile(r"\bmonthly\b\D{0,12}?(?:₹|\brs\.?|\binr\b)\s*" + _NUM + _UNIT, re.I),
]
_TENURE = re.compile(r"(\d+(?:\.\d+)?)\s*[- ]?(years?|yrs?|months?|mos?)\b(?!\s+of\b)", re.I)
_RATE_WORDS = {
    "savings_account": r"savings? account|savings? bank|\bsb\b",
    "liquid_fund": r"liquid(?: fund)?s?",
    "recurring_deposit": r"recurring deposits?|\brd\b|fixed deposits?|\bfd\b|term deposits?",
}


def _money(num: str, unit: str | None) -> Decimal | None:
    try:
        v = Decimal(num.replace(",", ""))
    except Exception:  # noqa: BLE001
        return None
    if unit:
        v *= _MULT.get(unit.lower().rstrip("s"), 1)
    return v


def parse_request(message: str) -> dict:
    """{monthly: Decimal|None, tenure_months: int|None, rates: {key: float}} from the user's own words.
    Only values the user actually typed are returned; everything else stays None / empty."""
    text = (message or "").replace("\u2019", "'")
    monthly = None
    for pat in _MONTHLY:
        m = pat.search(text)
        if m:
            monthly = _money(m.group(1), m.group(2))
            break
    tenure = None
    for m in _TENURE.finditer(text):
        n = Decimal(m.group(1))
        months = n * 12 if m.group(2).lower().startswith(("y",)) else n
        if months == months.to_integral_value() and months > 0:
            tenure = int(months)
            break
    rates: dict[str, float] = {}
    for key, words in _RATE_WORDS.items():
        m = re.search(r"(?:" + words + r")\D{0,25}?(\d+(?:\.\d+)?)\s*(?:%|per ?cent|percent)", text, re.I)
        if m and Decimal("0") < Decimal(m.group(1)) <= Decimal("30"):
            rates[key] = float(m.group(1))
    return {"monthly": monthly, "tenure_months": tenure, "rates": rates}


# ---------------------------------------------------------------- reading the user's records
def baseline(txns: list[dict], today: date) -> dict | None:
    """Average monthly income, spend and surplus over the last <=3 COMPLETE months with data.
    `txns` use the moneyq shape {date, kind, amount_paise}. The current month is left out unless it is the only
    month there is. Returns None when the user has no records at all."""
    months: dict[str, dict[str, int]] = defaultdict(lambda: {"credit": 0, "debit": 0})
    for t in txns:
        if t.get("kind") in ("credit", "debit"):
            months[str(t["date"])[:7]][t["kind"]] += int(t["amount_paise"])
    if not months:
        return None
    current = f"{today.year}-{today.month:02d}"
    complete = sorted(m for m in months if m < current)
    partial = False
    if complete:
        used = complete[-MAX_BASE_MONTHS:]
    else:
        used, partial = sorted(months)[-1:], True
    n = len(used)
    inc = sum(months[m]["credit"] for m in used) / n / 100
    spend = sum(months[m]["debit"] for m in used) / n / 100
    inc_d, spend_d = Decimal(str(round(inc, 2))), Decimal(str(round(spend, 2)))
    surplus = inc_d - spend_d
    first, last = used[0], used[-1]
    label = _month_label(last) if n == 1 else f"{_month_label(first, False)} to {_month_label(last)}"
    return {"months": used, "months_used": n, "period_label": label, "partial_month_excluded": bool(complete) and current in months,
            "only_partial_month": partial, "income_known": inc > 0,
            "avg_income": _q(inc_d), "avg_spend": _q(spend_d), "avg_surplus": _q(surplus),
            "savings_rate_pct": round(float(surplus / inc_d * 100), 1) if inc > 0 else None,
            # positive magnitudes for chat text: the number validator ignores minus signs in text
            "avg_shortfall": _q(-surplus) if surplus < 0 else 0.0,
            "savings_rate_abs_pct": abs(round(float(surplus / inc_d * 100), 1)) if inc > 0 else None}


_MN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _month_label(ym: str, with_year: bool = True) -> str:
    y, m = ym.split("-")
    return f"{_MN[int(m) - 1]} {y}" if with_year else _MN[int(m) - 1]


# ---------------------------------------------------------------- the plan
def _round_down_100(x: Decimal) -> Decimal:
    return (x / 100).to_integral_value(rounding=ROUND_FLOOR) * 100


def build_plan(base: dict | None, requested_monthly=None, requested_tenure=None, rate_overrides=None) -> dict:
    """Pure function: (records summary, what the user typed) -> plan dict that is also the chat card."""
    warnings: list[dict] = []
    overrides = rate_overrides or {}
    surplus = Decimal(str(base["avg_surplus"])) if base and base["income_known"] else None

    monthly, source = None, None
    if requested_monthly is not None:
        r = Decimal(str(requested_monthly))
        if MIN_MONTHLY <= r <= MAX_MONTHLY:
            monthly, source = r, "you_named"
            if surplus is not None and r > surplus:
                warnings.append({"code": "requested_above_surplus"})
        else:
            warnings.append({"code": "amount_ignored"})
    if monthly is None and surplus is not None:
        rec = _round_down_100(surplus * RECOMMENDED_SHARE / 100)
        if rec >= MIN_MONTHLY:
            monthly, source = rec, "recommended"

    plan = {"basis": base, "warnings": warnings, "disclaimer": DISCLAIMER, "convention": (
        "Deposits at the start of each month; savings account and liquid fund compound monthly, recurring deposit "
        "compounds quarterly; before tax."), "rate_note": "Rates are assumptions, not quotes."}
    if monthly is None:
        plan.update(status="no_surplus", monthly_saving=None, options=[])
        return plan

    tenure = DEFAULT_TENURE if requested_tenure is None else int(requested_tenure)
    used = min(max(tenure, MIN_TENURE), MAX_TENURE)
    if used != tenure:
        warnings.append({"code": "tenure_adjusted", "requested_months": tenure, "used_months": used})
    tenure = used

    total = monthly * tenure
    ef = None
    if base and base["avg_spend"] > 0:
        target = Decimal(str(base["avg_spend"])) * EMERGENCY_MONTHS
        months_to_build = int((target / monthly).to_integral_value(rounding=ROUND_CEILING))
        ef = {"months_of_spending": EMERGENCY_MONTHS, "target": _q(target), "months_to_build": months_to_build,
              "fills_whole_plan": months_to_build >= tenure}

    options = []
    for key in OPTION_ORDER:
        label, lo, typ, hi = RATE_BANDS[key]
        mine = overrides.get(key)
        if mine is not None:
            lo = typ = hi = Decimal(str(mine))
        mat = {n: _maturity(key, monthly, p, tenure) for n, p in (("low", lo), ("typical", typ), ("high", hi))}
        options.append({"key": key, "label": label, "rate_you_set": mine is not None,
                        "rate_low_pct": float(lo), "rate_typical_pct": float(typ), "rate_high_pct": float(hi),
                        "maturity_low": _q(mat["low"]), "maturity_typical": _q(mat["typical"]),
                        "maturity_high": _q(mat["high"]), "interest_typical": _q(mat["typical"] - total)})
    by_key = {o["key"]: o for o in options}
    ranking = sorted(LIQUID_KEYS, key=lambda k: -by_key[k]["maturity_typical"])
    rd, best_liquid = by_key["recurring_deposit"], by_key[ranking[0]]
    diff = Decimal(str(rd["maturity_typical"])) - Decimal(str(best_liquid["maturity_typical"]))
    plan.update(status="ok", tenure_months=tenure, total_deposited=_q(total), emergency_fund=ef, options=options,
                monthly_saving={"amount": _q(monthly), "source": source,
                                "recommended_share_pct": RECOMMENDED_SHARE if source == "recommended" else None},
                liquid_ranking=ranking, primary=ranking[0],
                lock_in_difference={"compared_with": ranking[0], "amount": _q(diff), "amount_abs": _q(abs(diff)),
                                    "rd_is_higher": diff > 0})
    return plan
