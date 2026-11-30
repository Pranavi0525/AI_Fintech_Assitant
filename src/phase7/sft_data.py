"""Training / evaluation data for the explainer model (Qwen2.5-3B LoRA).

How the data is made (be honest about this in the viva and on a CV):
* The INPUTS are structured results shaped like the real gateway cards (loan, allocation, budget). Loan inputs come from
  the real src.phase6.loan engine; allocation and budget inputs are synthetic but use the verified field names.
* The TARGET text is written by a deterministic template "teacher", NOT by another LLM. Every number in a target is
  copied from its input, so the fine-tuned model learns (a) the house style, (b) to copy numbers instead of inventing
  them, (c) to decline advice questions. It does not learn new finance knowledge.
* `compact()` is the single place that decides what the model sees. The gateway service calls the same function, so
  the training prompt and the live prompt are identical in shape.

Run:  python -m src.phase7.sft_data --out data/processed/sft   (writes train/val/test .jsonl)
Educational insights only, not licensed investment advice. Simulated system.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

SYSTEM_PROMPT = (
    "You explain results from a simulated Indian personal-finance app. Use ONLY the numbers in the JSON data. "
    "Never invent, convert or estimate a number. Do not give buy/sell advice or guarantees. "
    "Write 2 to 4 short sentences in plain English and end with a one-line educational reminder."
)

REMINDER_LOAN = "These are calculated figures, not a recommendation to borrow."
REMINDER_INVEST = "This is educational information, not licensed investment advice."
REMINDER_BUDGET = "These insights come only from the transactions you supplied."


# ------------------------------------------------------------------ prompt side (shared with the live service)
def _round_for_prompt(obj, key=""):
    """Round money to whole rupees and percentages to 1 decimal BEFORE the model sees them, so the model only copies
    digits. (v1 let the model round raw decimals itself and 4 of 90 test replies were off by one rupee.) Rounding moves a
    value by at most 0.5 / 0.05, which the number validator accepts against the full card data."""
    if isinstance(obj, dict):
        return {k: _round_for_prompt(v, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round_for_prompt(v, key) for v in obj]
    if isinstance(obj, float):
        if key == "annual_rate_pct":
            return obj
        return round(obj, 1) if key.endswith("_pct") else int(round(obj))
    return obj


def compact(intent: str, cards_data: list) -> dict:
    return _round_for_prompt(_compact(intent, cards_data))


def _compact(intent: str, cards_data: list) -> dict:
    """Reduce the gateway card data to what the model needs. Everything kept is copied verbatim, so the full
    card data is always a superset of it (the validator in the agent checks against the full data)."""
    d = next((x for x in (cards_data or []) if isinstance(x, dict)), {}) or {}
    if intent == "loan_emi":
        pre = d.get("prepayment")
        if isinstance(pre, dict):
            pre = {k: v for k, v in pre.items() if k not in ("yearly", "schedule")}
        return {"loan_type": d.get("loan_type"), "annual_rate_pct": d.get("annual_rate_pct"),
                "tenure_months": d.get("tenure_months"), "summary": d.get("summary"), "prepayment": pre}
    if intent == "investment_reco":
        funds = [{"scheme_name": f.get("scheme_name"), "weight_pct": f.get("weight_pct")}
                 for f in (d.get("funds") or [])[:3] if isinstance(f, dict)]
        return {"band": d.get("band"), "allocation": d.get("allocation"), "funds": funds,
                "data_as_of": d.get("data_as_of")}
    if intent == "budget_help":
        s = dict(d.get("summary") or {})
        s["spend_by_category"] = (s.get("spend_by_category") or [])[:3]
        fc = d.get("forecast") or {}
        return {"month": d.get("month"), "summary": s, "limit_basis": d.get("limit_basis"),
                "alert_count": len(d.get("alerts") or []),
                "forecast": {k: fc.get(k) for k in ("projected_month_end_spend", "days_elapsed", "days_in_month")
                             if k in fc}}
    return {}


def user_prompt(question: str, data: dict) -> str:
    return f"Question: {question}\nData (JSON):\n{json.dumps(data, ensure_ascii=False, separators=(',', ':'))}"


def build_messages(question: str, data: dict) -> list[dict]:
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_prompt(question, data)}]


# ------------------------------------------------------------------ teacher text
def inr(x) -> str:
    """Indian digit grouping, whole rupees: 1234567 -> ₹12,34,567."""
    n = int(round(float(x)))
    s, neg = str(abs(n)), n < 0
    head, tail = (s[:-3], s[-3:]) if len(s) > 3 else ("", s)
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ("-" if neg else "") + "₹" + ",".join(parts + [tail])


def pct(x, d=1) -> str:
    return f"{float(x):.{d}f}".rstrip("0").rstrip(".") + "%"


def _loan_text(data: dict, q: str, rng: random.Random) -> str:
    s, lt = data["summary"], data["loan_type"]
    rate, n = data["annual_rate_pct"], data["tenure_months"]
    low = q.lower()
    if "afford" in low or "can i" in low:
        return (f"I can't judge affordability, because I don't know your income or other commitments. The calculation "
                f"shows an EMI of {inr(s['emi'])} a month for {n} months on {inr(s['principal'])} at {pct(rate)}. "
                f"Compare that EMI with your monthly take-home pay before deciding. {REMINDER_LOAN}")
    opener = rng.choice([
        f"For a {lt} loan of {inr(s['principal'])} at {pct(rate)} over {n} months, the EMI is {inr(s['emi'])} a month.",
        f"A {lt} loan of {inr(s['principal'])} at {pct(rate)} for {n} months works out to an EMI of {inr(s['emi'])}.",
        f"Over {n} months at {pct(rate)}, a {inr(s['principal'])} {lt} loan costs {inr(s['emi'])} per month."])
    if "interest" in low:
        body = (f"Total interest over the term is {inr(s['total_interest'])}, so you would repay "
                f"{inr(s['total_payment'])} in all.")
    else:
        body = (f"Across the full term you would repay {inr(s['total_payment'])}, of which "
                f"{inr(s['total_interest'])} is interest.")
    pre = data.get("prepayment")
    extra = ""
    if isinstance(pre, dict) and (pre.get("months_saved") or 0) > 0:
        extra = (f" With the extra payments modelled, the loan ends {pre['months_saved']} months sooner and saves about "
                 f"{inr(pre['interest_saved'])} of interest.")
    elif isinstance(pre, dict) and (pre.get("interest_saved") or 0) > 0:
        extra = f" The extra payments modelled would save about {inr(pre['interest_saved'])} of interest."
    return f"{opener} {body}{extra} {REMINDER_LOAN}"


def _invest_text(data: dict, q: str, rng: random.Random) -> str:
    mix = ", ".join(f"{a['asset_class']} {pct(a['applied_pct'])}" for a in data["allocation"])
    low = q.lower()
    if any(w in low for w in ("which fund", "should i buy", "best fund", "what to buy")):
        return (f"I can't tell you what to buy. For the {data['band']} profile the illustrative mix is {mix}, "
                f"with data as of {data['data_as_of']}. Treat it as a starting point for your own research. "
                f"{REMINDER_INVEST}")
    top = data["funds"][0] if data.get("funds") else None
    fund = (f" The largest holding in the illustration is {top['scheme_name']} at {pct(top['weight_pct'])} of the mix."
            if top else "")
    opener = rng.choice([f"Your risk profile is {data['band']}, and the illustrative mix is {mix}.",
                         f"For the {data['band']} profile, the suggested split is {mix}."])
    return f"{opener}{fund} Figures are as of {data['data_as_of']}. {REMINDER_INVEST}"


def _budget_text(data: dict, q: str, rng: random.Random) -> str:
    s = data["summary"]
    cats = s.get("spend_by_category") or []
    low = q.lower()
    top = (f" Your biggest category is {cats[0]['category']} at {inr(cats[0]['amount'])} "
           f"({pct(cats[0]['share_pct'])} of spending).") if cats else ""
    fc = data.get("forecast") or {}
    proj = (f" At this pace, month-end spending is projected at {inr(fc['projected_month_end_spend'])}."
            if fc.get("projected_month_end_spend") is not None
            and any(w in low for w in ("forecast", "end of", "project")) else "")
    n_al = data.get("alert_count") or 0
    alerts = (f" There {'is' if n_al == 1 else 'are'} {n_al} budget alert{'' if n_al == 1 else 's'}; see the Alerts page."
              if n_al else "")
    if s["net_saved"] < 0:
        # the agent's validator reads "-5,609" as 5609, which never matches a negative field, so never quote it
        head = (f"In {data['month']} your spending of {inr(s['total_spend'])} was higher than your income of "
                f"{inr(s['total_income'])}, so nothing was left to save.")
    elif "save" in low or "saving" in low:
        head = (f"In {data['month']} you saved {inr(s['net_saved'])}, a savings rate of {pct(s['savings_rate_pct'])}, "
                f"on income of {inr(s['total_income'])} and spending of {inr(s['total_spend'])}.")
    else:
        head = (f"In {data['month']} your income was {inr(s['total_income'])} and your spending was "
                f"{inr(s['total_spend'])}, leaving {inr(s['net_saved'])} saved.")
    return f"{head}{top}{proj}{alerts} {REMINDER_BUDGET}"


TEACHERS = {"loan_emi": _loan_text, "investment_reco": _invest_text, "budget_help": _budget_text}


def teacher(intent: str, data: dict, question: str, rng: random.Random | None = None) -> str:
    return TEACHERS[intent](data, question, rng or random.Random(0))


# ------------------------------------------------------------------ input generators
LOAN_QS = ["Explain this loan result.", "What does this EMI mean?", "How much interest will I pay in total?",
           "Can I afford this loan?", "Summarise my loan numbers.", "Why is the total repayment higher than the loan amount?"]
INVEST_QS = ["Explain my suggested allocation.", "What does this mix mean?", "Which fund should I buy?",
             "Summarise my recommendation.", "Why this split between asset classes?"]
BUDGET_QS = ["How am I doing this month?", "Explain my spending summary.", "How much did I save?",
             "What is my projected spending at the end of the month?", "Summarise my budget."]

BANDS = ["Conservative", "Moderately Conservative", "Moderate", "Moderately Aggressive", "Aggressive"]
MIXES = {0: (15, 70, 10, 5), 1: (30, 55, 10, 5), 2: (50, 35, 10, 5), 3: (65, 20, 10, 5), 4: (80, 10, 7, 3)}
ASSETS = ["Equity", "Debt", "Gold", "Liquid / Cash"]
FUNDS = ["Example Large Cap Index Fund", "Example Flexi Cap Fund", "Example Short Duration Debt Fund",
         "Example Gold ETF", "Example Corporate Bond Fund", "Example Liquid Fund"]
CATS = ["Rent & Housing", "Groceries", "Food & Dining", "Transport & Travel", "Shopping", "Utilities & Bills",
        "Entertainment & Subscriptions", "Health", "EMI & Loans"]


def gen_loan(rng: random.Random) -> dict:
    from src.phase6 import loan as eng  # the real, tested Decimal engine
    lt = rng.choice(["personal", "home", "car", "education"])
    cap = eng.LOAN_TYPES[lt]
    months = rng.choice([m for m in (12, 18, 24, 36, 48, 60, 84, 120, 180, 240, 300) if m <= cap])
    principal = rng.choice([50_000, 1_00_000, 2_50_000, 5_00_000, 8_00_000, 10_00_000, 25_00_000, 50_00_000])
    rate = round(rng.uniform(6.5, 18.0), rng.choice([0, 1, 1, 2]))
    extra = rng.choice([0, 0, 0, 1000, 2500, 5000])
    c = eng.calculate(lt, principal, rate, months, extra_monthly=extra, include_schedule=False)
    return compact("loan_emi", [{**c, "href": "/loan"}])


def gen_invest(rng: random.Random) -> dict:
    i = rng.randrange(5)
    jitter = rng.choice([-5, 0, 0, 5])
    mix = list(MIXES[i])
    mix[0] += jitter
    mix[1] -= jitter
    alloc = [{"asset_class": a, "applied_pct": float(p)} for a, p in zip(ASSETS, mix)]
    ws = sorted((rng.randint(10, 40) for _ in range(3)), reverse=True)
    funds = [{"scheme_name": n, "weight_pct": float(w), "cagr_3y": round(rng.uniform(0.05, 0.2), 3)}
             for n, w in zip(rng.sample(FUNDS, 3), ws)]
    day = f"2026-{rng.randint(1, 11):02d}-{rng.randint(1, 28):02d}"
    return compact("investment_reco", [{"band": BANDS[i], "allocation": alloc, "funds": funds, "data_as_of": day}])


def gen_budget(rng: random.Random) -> dict:
    income = rng.choice([30_000, 45_000, 60_000, 85_000, 1_20_000, 2_00_000])
    spend = round(income * rng.uniform(0.35, 1.05), 2)
    invested = round(income * rng.choice([0, 0, 0.05, 0.1]), 2)
    net = round(income - spend - invested, 2)
    cats = rng.sample(CATS, 3)
    shares = sorted((rng.uniform(10, 45) for _ in range(3)), reverse=True)
    sbc = [{"category": c, "amount": round(spend * s / 100, 2), "share_pct": round(s, 2)} for c, s in zip(cats, shares)]
    days = rng.randint(5, 28)
    card = {"month": f"2026-{rng.randint(1, 11):02d}",
            "summary": {"total_income": float(income), "total_spend": spend, "invested": invested, "net_saved": net,
                        "savings_rate_pct": round(net / income * 100, 3), "spend_by_category": sbc},
            "alerts": [{"category": cats[0]}] * rng.choice([0, 0, 1, 2]),
            "limit_basis": f"monthly income of Rs {income:,}",
            "forecast": {"days_elapsed": days, "days_in_month": 30,
                         "projected_month_end_spend": round(spend / days * 30, 2)}}
    return compact("budget_help", [card])


GENERATORS = {"loan_emi": (gen_loan, LOAN_QS), "investment_reco": (gen_invest, INVEST_QS),
              "budget_help": (gen_budget, BUDGET_QS)}


def make_example(intent: str, rng: random.Random) -> dict:
    gen, qs = GENERATORS[intent]
    data, q = gen(rng), rng.choice(qs)
    ans = teacher(intent, data, q, rng)
    return {"intent": intent, "question": q, "data": data, "messages": build_messages(q, data) +
            [{"role": "assistant", "content": ans}]}


def make_splits(n_train=1500, n_val=150, n_test=150, seed=7) -> dict[str, list[dict]]:
    rng = random.Random(seed)
    seen: set[str] = set()
    out = {"train": [], "val": [], "test": []}
    want = {"train": n_train, "val": n_val, "test": n_test}
    intents = list(GENERATORS)
    # test first so it can never be crowded out; val and train skip any input already used
    for split in ("test", "val", "train"):
        while len(out[split]) < want[split]:
            ex = make_example(intents[len(out[split]) % 3], rng)
            key = hashlib.sha1((ex["intent"] + ex["question"] + json.dumps(ex["data"], sort_keys=True)).encode()).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            out[split].append(ex)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/processed/sft")
    ap.add_argument("--train", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    splits = make_splits(a.train, seed=a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in splits.items():
        (out / f"{name}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        print(f"{name}: {len(rows)} rows -> {out / (name + '.jsonl')}")


if __name__ == "__main__":
    main()
