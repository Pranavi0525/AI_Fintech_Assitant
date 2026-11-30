"""Loan and EMI engine (pure Python, Decimal maths, no network, no LLM).

EMI = P * r * (1+r)^n / ((1+r)^n - 1), r = annual_rate / 12 / 100, n = months.
Supports an optional extra monthly payment and one optional lump-sum prepayment, and reports
the interest saved and months saved against the plain schedule. Comparison of up to 4 offers.

Illustrative calculation for education. Real lenders may round differently and add fees, insurance or
floating-rate changes. This is not a loan offer.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, getcontext

getcontext().prec = 40
CENT = Decimal("0.01")

LOAN_TYPES = {  # maximum tenure in months, used only to reject unrealistic inputs
    "personal": 84, "home": 360, "car": 96, "education": 180, "other": 360,
}
MIN_PRINCIPAL, MAX_PRINCIPAL = Decimal("1000"), Decimal("100000000")  # Rs 1,000 to Rs 10 crore
MAX_RATE = Decimal("40")
DISCLAIMER = ("Illustrative calculation for education only. Real loans may differ because of lender rounding, fees, "
              "insurance and floating rates. This is not a loan offer or financial advice.")


class LoanError(ValueError):
    pass


def _d(x) -> Decimal:
    try:
        return Decimal(str(x))
    except Exception as exc:  # noqa: BLE001
        raise LoanError("amounts must be numbers") from exc


def _q(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def validate(loan_type: str, principal, annual_rate_pct, months) -> tuple[Decimal, Decimal, int, str]:
    loan_type = (loan_type or "personal").lower()
    if loan_type not in LOAN_TYPES:
        raise LoanError(f"loan_type must be one of {sorted(LOAN_TYPES)}")
    p, rate = _d(principal), _d(annual_rate_pct)
    if not (MIN_PRINCIPAL <= p <= MAX_PRINCIPAL):
        raise LoanError("principal must be between 1,000 and 10,00,00,000 rupees")
    if not (Decimal(0) <= rate <= MAX_RATE):
        raise LoanError("annual interest rate must be between 0 and 40 percent")
    try:
        n = int(months)
    except (TypeError, ValueError) as exc:
        raise LoanError("tenure must be a whole number of months") from exc
    if n < 1 or n > LOAN_TYPES[loan_type]:
        raise LoanError(f"tenure for a {loan_type} loan must be 1 to {LOAN_TYPES[loan_type]} months")
    return p, rate, n, loan_type


def emi(principal: Decimal, annual_rate_pct: Decimal, months: int) -> Decimal:
    if annual_rate_pct == 0:
        return _q(principal / months)
    r = annual_rate_pct / Decimal(1200)
    f = (1 + r) ** months
    return _q(principal * r * f / (f - 1))


def schedule(principal: Decimal, annual_rate_pct: Decimal, months: int, *, extra_monthly=0,
             lump_sum=0, lump_sum_month: int = 1) -> list[dict]:
    """Month-by-month rows: month, emi_paid, principal, interest, extra, balance."""
    extra, lump = _d(extra_monthly), _d(lump_sum)
    if extra < 0 or lump < 0:
        raise LoanError("extra payments cannot be negative")
    base = emi(principal, annual_rate_pct, months)
    r = annual_rate_pct / Decimal(1200)
    bal, rows, m = principal, [], 0
    while bal > 0 and m < months + 1:
        m += 1
        interest = _q(bal * r)
        pay = min(base, bal + interest)
        princ = pay - interest
        add = extra + (lump if m == lump_sum_month else Decimal(0))
        add = min(add, bal - princ)  # never pay more than what is left
        bal = _q(bal - princ - add)
        if m == months and bal > 0:  # rounding residue on the contractual last month
            princ += bal
            pay += bal
            bal = Decimal(0)
        rows.append({"month": m, "emi_paid": float(pay), "principal": float(princ), "interest": float(interest),
                     "extra": float(add), "balance": float(bal)})
    return rows


def summarise(rows: list[dict], base_emi: Decimal, principal: Decimal) -> dict:
    interest = sum(Decimal(str(r["interest"])) for r in rows)
    paid = sum(Decimal(str(r["emi_paid"])) + Decimal(str(r["extra"])) for r in rows)
    return {"emi": float(base_emi), "months": len(rows), "total_interest": float(_q(interest)),
            "total_payment": float(_q(paid)), "principal": float(principal)}


def yearly(rows: list[dict]) -> list[dict]:
    out: dict[int, dict] = {}
    for r in rows:
        y = (r["month"] - 1) // 12 + 1
        o = out.setdefault(y, {"year": y, "principal": 0.0, "interest": 0.0, "closing_balance": 0.0})
        o["principal"] = round(o["principal"] + r["principal"] + r["extra"], 2)
        o["interest"] = round(o["interest"] + r["interest"], 2)
        o["closing_balance"] = r["balance"]
    return list(out.values())


def calculate(loan_type, principal, annual_rate_pct, months, *, extra_monthly=0, lump_sum=0,
              lump_sum_month: int = 1, include_schedule: bool = True) -> dict:
    p, rate, n, lt = validate(loan_type, principal, annual_rate_pct, months)
    base_emi = emi(p, rate, n)
    plain = schedule(p, rate, n)
    summary = summarise(plain, base_emi, p)
    out = {"loan_type": lt, "annual_rate_pct": float(rate), "tenure_months": n, "summary": summary,
           "yearly": yearly(plain), "prepayment": None, "disclaimer": DISCLAIMER}
    if include_schedule:
        out["schedule"] = plain
    if _d(extra_monthly) > 0 or _d(lump_sum) > 0:
        fast = schedule(p, rate, n, extra_monthly=extra_monthly, lump_sum=lump_sum, lump_sum_month=lump_sum_month)
        s2 = summarise(fast, base_emi, p)
        out["prepayment"] = {
            "extra_monthly": float(_d(extra_monthly)), "lump_sum": float(_d(lump_sum)), "lump_sum_month": lump_sum_month,
            "months": s2["months"], "months_saved": summary["months"] - s2["months"],
            "total_interest": s2["total_interest"],
            "interest_saved": round(summary["total_interest"] - s2["total_interest"], 2),
            "total_payment": s2["total_payment"], "yearly": yearly(fast),
        }
        if include_schedule:
            out["prepayment"]["schedule"] = fast
    return out


def compare(offers: list[dict]) -> dict:
    """offers: [{name, loan_type, principal, annual_rate_pct, months}] (2 to 4)."""
    if not 2 <= len(offers) <= 4:
        raise LoanError("compare 2 to 4 offers")
    rows = []
    for i, o in enumerate(offers):
        c = calculate(o.get("loan_type", "personal"), o["principal"], o["annual_rate_pct"], o["months"],
                      include_schedule=False)
        rows.append({"name": (o.get("name") or f"Offer {i + 1}")[:40], **c["summary"],
                     "annual_rate_pct": c["annual_rate_pct"], "tenure_months": c["tenure_months"]})
    cheapest = min(rows, key=lambda r: r["total_payment"])
    return {"offers": rows, "cheapest_total_cost": cheapest["name"],
            "note": "Compare total payment, not only the EMI: a longer tenure lowers the EMI but raises total interest.",
            "disclaimer": DISCLAIMER}
