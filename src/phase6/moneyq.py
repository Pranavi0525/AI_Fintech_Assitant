"""Exact answers about the user's OWN money, computed by code from their stored transactions.

No LLM and no network. The chat only *classifies* the question into a query; every number comes from integer-paise
arithmetic over the transactions (bank statement imports + manual entries + completed simulated payments).

    answer("how much did I spend on food in October?", txns, today) -> {"ok": True, "query": "spend_total", ...,
                                                                      "reply_text": "...", "rows": [...]}

Supported: total spend (optionally for a category or merchant), income, net saved, spend by category, top merchants,
largest transactions, and month-vs-previous-month comparison. Periods: this/last month, a named month (with or
without a year), this/last year, this/last week, last N days, today/yesterday, "overall"; default = the latest month
with data. Educational insight only, not financial advice.
"""
from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, timedelta

CATEGORY_WORDS: list[tuple[str, str]] = [
    ("Food & Dining", r"food|dining|restaurants?|eating out|cafes?|coffee|lunch|dinner"),
    ("Groceries", r"groceries|grocery|supermarket|vegetables"),
    ("Rent & Housing", r"rent|housing|house rent|maintenance"),
    ("Utilities & Bills", r"utilit(?:y|ies)|bills?|electricity|broadband|internet|recharge|water bill|gas bill"),
    ("Transport & Travel", r"transport|travel|cabs?|fuel|petrol|diesel|metro|flights?|trains?"),
    ("Health", r"health|medical|medicines?|pharmacy|doctor|hospital"),
    ("Education", r"education|school|tuition|courses?|college"),
    ("EMI & Loans", r"emis?|loans?"),
    ("Shopping", r"shopping|clothes"),
    ("Entertainment & Subscriptions", r"entertainment|subscriptions?|movies?|ott"),
    ("Transfers", r"transfers?"),
    ("Cash Withdrawal", r"cash|atm"),
    ("Other", r"other|misc|miscellaneous"),
]
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9
_MONTH_RE = r"(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")"
_STOP_MERCHANT = {"this", "last", "the", "a", "an", "my", "in", "during", "for", "over", "month", "year", "week", "today",
                  "yesterday", "overall", "total", "all", "it", "me", "food", "groceries", "rent", "bills", "travel"}


def _inr(v: float) -> str:
    neg, a = v < 0, abs(v)
    s = f"{a:.2f}"
    if s.endswith(".00"):
        s = s[:-3]
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        tail, head, parts = whole[-3:], whole[:-3], []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts) + "," + tail
    return f"{'-' if neg else ''}Rs {whole}{'.' + frac if frac else ''}"


def _at(when: str) -> str:
    return when if when.startswith(("last ", "yesterday", "today")) else f"in {when}"


def _rs(paise: int) -> float:
    return round(paise / 100, 2)


def _month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def _month_label(y: int, m: int) -> str:
    return f"{calendar.month_name[m]} {y}"


def _prev_month(y: int, m: int) -> tuple[int, int]:
    return (y - 1, 12) if m == 1 else (y, m - 1)


# ------------------------------------------------------------------------------------------ periods
def parse_period(q: str, txns: list[dict], today: date) -> dict:
    """{start, end, label, kind, explicit}. `kind` is 'month' when the period is one calendar month."""
    def month(y, m, explicit=True, label=None):
        return {"start": date(y, m, 1), "end": _month_end(y, m), "label": label or _month_label(y, m), "kind": "month",
                "year": y, "month": m, "explicit": explicit}

    if re.search(r"\byesterday\b", q):
        d = today - timedelta(days=1)
        return {"start": d, "end": d, "label": "yesterday", "kind": "range", "explicit": True}
    if re.search(r"\btoday\b", q):
        return {"start": today, "end": today, "label": "today", "kind": "range", "explicit": True}
    m = re.search(r"\b(?:last|past|previous)\s+(\d{1,3})\s+days?\b", q)
    if m and 1 <= int(m.group(1)) <= 366:
        n = int(m.group(1))
        return {"start": today - timedelta(days=n - 1), "end": today, "label": f"the last {n} days", "kind": "range", "explicit": True}
    if re.search(r"\blast week\b", q):
        s = today - timedelta(days=today.weekday() + 7)
        return {"start": s, "end": s + timedelta(days=6), "label": "last week", "kind": "range", "explicit": True}
    if re.search(r"\bthis week\b", q):
        return {"start": today - timedelta(days=today.weekday()), "end": today, "label": "this week", "kind": "range", "explicit": True}
    if re.search(r"\blast month\b|\bprevious month\b", q):
        y, mo = _prev_month(today.year, today.month)
        return month(y, mo, label=f"last month ({_month_label(y, mo)})")
    if re.search(r"\bthis month\b|\bcurrent month\b", q):
        return month(today.year, today.month, label=f"this month ({_month_label(today.year, today.month)})")
    if re.search(r"\blast year\b|\bprevious year\b", q):
        y = today.year - 1
        return {"start": date(y, 1, 1), "end": date(y, 12, 31), "label": str(y), "kind": "year", "year": y, "explicit": True}
    if re.search(r"\bthis year\b|\bso far this year\b|\bytd\b", q):
        return {"start": date(today.year, 1, 1), "end": today, "label": str(today.year), "kind": "year", "year": today.year, "explicit": True}
    m = re.search(r"\b" + _MONTH_RE + r"\b(?:\s+(?:of\s+)?(20\d{2}))?", q)
    if m and not re.search(r"\bmay i\b|\bmay be\b", q[max(0, m.start() - 0):m.end() + 4]):
        mo, yr = MONTHS[m.group(1)], m.group(2)
        if yr:
            y = int(yr)
        else:
            have = {date.fromisoformat(t["date"]).year for t in txns if date.fromisoformat(t["date"]).month == mo}
            y = max(have) if have else (today.year if mo <= today.month else today.year - 1)
        return month(y, mo)
    m = re.search(r"\b(?:in|during|for|of)\s+(20\d{2})\b", q)
    if m:
        y = int(m.group(1))
        return {"start": date(y, 1, 1), "end": date(y, 12, 31), "label": str(y), "kind": "year", "year": y, "explicit": True}
    if re.search(r"\boverall\b|\bin total\b|\ball time\b|\bever\b|\bso far\b|\bon the whole\b", q):
        ds = sorted(t["date"] for t in txns)
        if ds:
            return {"start": date.fromisoformat(ds[0]), "end": date.fromisoformat(ds[-1]), "label": "all your data", "kind": "range", "explicit": True}
    if txns:
        last = max(date.fromisoformat(t["date"]) for t in txns)
        return month(last.year, last.month, explicit=False,
                     label=f"{_month_label(last.year, last.month)} (your latest month with data)")
    return {"start": today, "end": today, "label": "this period", "kind": "range", "explicit": False}


def in_period(t: dict, p: dict) -> bool:
    d = date.fromisoformat(t["date"])
    return p["start"] <= d <= p["end"]


# ------------------------------------------------------------------------------------------ filters
def detect_category(q: str) -> str | None:
    for cat, pat in CATEGORY_WORDS:
        if re.search(r"\b(?:" + pat + r")\b", q):
            return cat
    return None


def detect_merchant(q: str, txns: list[dict]) -> str | None:
    for m in re.finditer(r"\b(?:on|at|to|for|from|with)\s+([a-z][a-z0-9&'.\-]*(?:\s+[a-z0-9&'.\-]+){0,2})", q):
        words = m.group(1).split()
        kept = []
        for w in words:
            if w in _STOP_MERCHANT or w in MONTHS:
                break
            kept.append(w)
        cand = " ".join(kept).strip(" .?-")
        if len(cand) >= 3 and not detect_category(cand) and any(cand in t["description"].lower() for t in txns):
            return cand
        if len(cand) >= 3 and not detect_category(cand) and kept and not any(cand in t["description"].lower() for t in txns):
            return "\0" + cand          # looks like a merchant but nothing matches: report "not found"
    return None


_NOISE = {"upi", "neft", "imps", "rtgs", "pos", "atm", "ach", "nach", "ref", "txn", "to", "from", "payment", "pay", "paid",
          "via", "at", "cr", "dr", "ib", "mb", "bil", "debit", "credit", "card", "ecom", "purchase", "transfer", "by", "the"}


def merchant_key(desc: str) -> str:
    toks = [t for t in re.split(r"[^a-z]+", desc.lower()) if t and t not in _NOISE and len(t) > 1]
    return " ".join(toks[:2]).title() or "Other"


# ------------------------------------------------------------------------------------------ query type
_EVALUATIVE = re.compile(r"\btoo much\b|\boverspen|\bshould i\b|\bcan i afford\b|\bam i (?:spending|saving)\b|\bhow can i\b|\btips?\b")
_COMPARE = re.compile(r"\bcompar\w*|\bvs\.?\b|\bversus\b|\b(?:more|less|higher|lower) than (?:last|the previous) month\b|"
                      r"\bchange (?:from|since|compared)\b|\bdifferent from last month\b|\bup or down\b")
_MERCHANTS = re.compile(r"\b(?:top|most|biggest|largest|main|frequent)\b.*\b(?:merchants?|payees?|vendors?|shops?|places)\b|"
                        r"\bwho (?:do|did) i (?:pay|spend)\b|\bwhere do i spend (?:the )?most\b")
_LARGEST = re.compile(r"\b(?:biggest|largest|highest|costliest|most expensive|top \d*)\b.*\b(?:expenses?|transactions?|"
                      r"payments?|purchases?|spends?|debits?)\b")
_INCOME = re.compile(r"\b(?:earn|earned|income|salary|credited|received|deposits?)\b")
_SAVED = re.compile(r"\bhow much (?:did|have) i (?:save|saved)\b|\bnet sav\w+\b|\bsavings? rate\b|\bmoney left\b|\bleft over\b")
_BREAKDOWN = re.compile(r"\bwhere did my money go\b|\bbreak ?down\b|\bby category\b|\btop (?:spending )?categories\b|"
                        r"\bwhat did i spend (?:the )?most\b|\bbiggest (?:spending )?categor\w+|\bmost spent\b")
_SPEND = re.compile(r"\bspen[dt]\b|\bspending\b|\bpaid\b|\bexpenses?\b|\bcost\b|\bexpenditure\b|\bhow much\b.*\bpay\b")


def classify(q: str) -> str | None:
    if _EVALUATIVE.search(q):
        return None
    if _COMPARE.search(q):
        return "compare_months"
    if _MERCHANTS.search(q):
        return "top_merchants"
    if _LARGEST.search(q):
        return "largest"
    if _SAVED.search(q):
        return "net_saved"
    if _BREAKDOWN.search(q):
        return "category_breakdown"
    if _INCOME.search(q) and not re.search(r"\bspen[dt]\b", q):
        return "income_total"
    if _SPEND.search(q):
        return "spend_total"
    return None


# Asking for advice/products ("suggest a good savings plan looking at my income") is not a lookup of recorded figures.
_ADVICE = re.compile(r"\b(?:suggest\w*|recommend\w*|advis\w*|advice|should i|plan|plans|scheme|schemes|best|good|better|"
                     r"tenure|liquidity|interest rate|high interest|invest\w*|which)\b")


def looks_like_money_question(q: str) -> bool:
    """For the intent router: a numeric question about the user's OWN money, with a scope the budget card can't answer."""
    q = " ".join(q.lower().replace("’", "'").split())
    if _EVALUATIVE.search(q) or _ADVICE.search(q):
        return False
    kind = classify(q)
    if kind is None:
        return False
    own = bool(re.search(r"\b(?:my|i|i've|ive|me|mine)\b", q))
    scoped = bool(re.search(r"\b(?:last|this|previous|past|current)\s+(?:month|year|week|\d+\s+days)\b|\btoday\b|\byesterday\b", q)
                  or re.search(r"\b" + _MONTH_RE + r"\b", q) or detect_category(q)
                  or (re.search(r"\b(?:on|at|to)\s+[a-z]{3,}", q) and kind == "spend_total"))
    if kind == "compare_months":
        return bool(re.search(r"\b(?:spend\w*|expenses?|money|month|spent)\b", q) or re.search(r"\b" + _MONTH_RE + r"\b", q))
    if kind in ("top_merchants", "largest", "income_total", "net_saved"):
        return own
    return own and scoped      # spend_total / category_breakdown


# ------------------------------------------------------------------------------------------ computing
def _sum(ts: list[dict], kind: str) -> int:
    return sum(t["amount_paise"] for t in ts if t["kind"] == kind)


def _by_category(debits: list[dict]) -> list[dict]:
    agg: dict[str, int] = defaultdict(int)
    for t in debits:
        agg[t.get("category") or "Uncategorised"] += t["amount_paise"]
    total = sum(agg.values()) or 1
    return [{"label": c, "amount": _rs(a), "share_pct": round(a / total * 100, 1)}
            for c, a in sorted(agg.items(), key=lambda kv: -kv[1])]


def _src_counts(ts: list[dict]) -> dict:
    out: dict[str, int] = defaultdict(int)
    for t in ts:
        out[t.get("source", "other")] += 1
    return dict(out)


def answer(question: str, txns: list[dict], today: date | None = None) -> dict:
    today = today or date.today()
    q = " ".join((question or "").lower().replace("’", "'").split())
    kind = classify(q)
    base = {"ok": False, "query": kind, "question": question}
    if kind is None:
        return {**base, "reply_text": "I can answer things like: how much did I spend on food in October, what is my income this "
                "year, compare this month with last month, my top merchants, or my biggest expenses. Which would you like?"}
    if not txns:
        return {**base, "reply_text": "I don't have any transactions of yours yet. Upload a bank statement on the Statements page, "
                "add entries on the Entries page, or make a simulated payment, then ask me again."}
    p = parse_period(q, txns, today)
    cat = detect_category(q)
    merch = detect_merchant(q, txns) if kind in ("spend_total", "largest") else None
    notes: list[str] = []
    if merch and merch.startswith("\0"):
        name = merch[1:]
        return {**base, "ok": True, "query": kind, "period": _pub(p), "title": f"No transactions matching '{name}'", "rows": [],
                "reply_text": f"I could not find any transactions matching '{name}' in your data. Try the name as it appears in "
                              "your statement, or ask by category (for example food or travel).",
                "sources": _src_counts(txns)}
    scoped = [t for t in txns if in_period(t, p)]
    deb = [t for t in scoped if t["kind"] == "debit"]
    cre = [t for t in scoped if t["kind"] == "credit"]
    when = p["label"]
    out = {**base, "ok": True, "query": kind, "period": _pub(p), "sources": _src_counts(scoped), "notes": notes}
    if not scoped:
        have = sorted({t["date"][:7] for t in txns})
        return {**out, "title": "No data for that period", "rows": [], "data_covers": {"from": have[0], "to": have[-1]},
                "reply_text": f"I found no transactions {_at(when)}. Your data covers {have[0]} to {have[-1]}."}

    if kind == "spend_total":
        sel = deb
        label = "spend"
        if cat:
            sel = [t for t in sel if (t.get("category") or "Uncategorised") == cat]
            label = f"spend on {cat}"
        if merch:
            sel = [t for t in sel if merch in t["description"].lower()]
            label = f"spend on '{merch}'"
        total = sum(t["amount_paise"] for t in sel)
        allspend = sum(t["amount_paise"] for t in deb)
        out.update(title=f"Your {label} {_at(when)}", total=_rs(total), count=len(sel), category=cat, merchant=merch,
                   period_total_spend=_rs(allspend))
        out["rows"] = [{"label": f"{t['date']}  {t['description'][:48]}", "amount": _rs(t["amount_paise"]),
                        "category": t.get("category")} for t in sorted(sel, key=lambda t: -t["amount_paise"])[:10]]
        txt = f"You spent {_inr(_rs(total))} across {len(sel)} transaction{'s' if len(sel) != 1 else ''} {_at(when)}"
        txt += f" on {cat}." if cat else (f" at '{merch}'." if merch else ".")
        if (cat or merch) and allspend:
            out["share_pct"] = round(total / allspend * 100, 1)
            txt += f" That is {out['share_pct']}% of your total spend that period ({_inr(_rs(allspend))})."
        if cat and not sel:
            txt += " (No transactions are tagged with that category; some may be uncategorised.)"
        out["reply_text"] = txt

    elif kind == "income_total":
        total = _sum(cre, "credit")
        out.update(title=f"Your income {_at(when)}", total=_rs(total), count=len(cre))
        out["rows"] = [{"label": f"{t['date']}  {t['description'][:48]}", "amount": _rs(t["amount_paise"])}
                       for t in sorted(cre, key=lambda t: -t["amount_paise"])[:10]]
        out["reply_text"] = (f"Money credited {_at(when)}: {_inr(_rs(total))} across {len(cre)} credit{'s' if len(cre) != 1 else ''}."
                             " This counts every credit, including refunds and transfers from your own accounts.")

    elif kind == "net_saved":
        inc, spend = _sum(cre, "credit"), _sum(deb, "debit")
        net = inc - spend
        out.update(title=f"Money in vs out, {when}", income=_rs(inc), spend=_rs(spend), net=_rs(net),
                   savings_rate_pct=round(net / inc * 100, 1) if inc > 0 else None)
        out["rows"] = [{"label": "Income", "amount": _rs(inc)}, {"label": "Spend", "amount": _rs(spend)},
                       {"label": "Net", "amount": _rs(net)}]
        txt = f"In {when}: {_inr(_rs(inc))} came in, {_inr(_rs(spend))} went out, net {_inr(_rs(net))}."
        if inc > 0:
            txt += f" That is a savings rate of {out['savings_rate_pct']}%."
        else:
            txt += " There is no income in this period, so I can't calculate a savings rate."
        out["reply_text"] = txt

    elif kind == "category_breakdown":
        rows = _by_category(deb)
        total = _sum(deb, "debit")
        out.update(title=f"Where your money went, {when}", total=_rs(total), count=len(deb), rows=rows[:8])
        top = ", ".join(f"{r['label']} {_inr(r['amount'])} ({r['share_pct']}%)" for r in rows[:3])
        out["reply_text"] = f"In {when} you spent {_inr(_rs(total))}. Biggest categories: {top}."

    elif kind == "top_merchants":
        agg: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for t in deb:
            k = merchant_key(t["description"])
            agg[k][0] += t["amount_paise"]; agg[k][1] += 1
        rows = [{"label": k, "amount": _rs(v[0]), "count": v[1]} for k, v in sorted(agg.items(), key=lambda kv: -kv[1][0])[:8]]
        out.update(title=f"Top merchants, {when}", rows=rows, count=len(deb), total=_rs(_sum(deb, 'debit')))
        top = "; ".join(f"{r['label']} {_inr(r['amount'])} ({r['count']}x)" for r in rows[:3])
        out["reply_text"] = f"Your top merchants {_at(when)}: {top}. Names are read from the transaction descriptions, so similar names may be split."

    elif kind == "largest":
        sel = deb if not cat else [t for t in deb if (t.get("category") or "Uncategorised") == cat]
        if merch:
            sel = [t for t in sel if merch in t["description"].lower()]
        top = sorted(sel, key=lambda t: -t["amount_paise"])[:5]
        out.update(title=f"Largest expenses, {when}", count=len(top),
                   rows=[{"label": f"{t['date']}  {t['description'][:48]}", "amount": _rs(t["amount_paise"]), "category": t.get("category")} for t in top])
        lines = "; ".join(f"{_inr(r['amount'])} ({r['label']})" for r in out["rows"][:3])
        out["reply_text"] = f"Your largest expenses {_at(when)}: {lines}." if top else f"No expenses found {_at(when)}."

    elif kind == "compare_months":
        if re.search(r"\bthis month\b|\bcurrent month\b", q):
            p = parse_period("this month", txns, today)
        if p["kind"] != "month":
            p = parse_period("", txns, today)          # fall back to the latest month with data
        has_cur = any(t["kind"] == "debit" and t["date"][:7] == f"{p['year']}-{p['month']:02d}" for t in txns)
        if not has_cur:
            last = max(date.fromisoformat(t["date"]) for t in txns)
            notes.append(f"You have no transactions in {_month_label(p['year'], p['month'])}, so I compared your latest month with data.")
            p = parse_period("", txns, today)
            p = {**p, "kind": "month"}
        py, pm = _prev_month(p["year"], p["month"])
        cur = [t for t in txns if t["kind"] == "debit" and date.fromisoformat(t["date"]).year == p["year"] and date.fromisoformat(t["date"]).month == p["month"]]
        prev = [t for t in txns if t["kind"] == "debit" and date.fromisoformat(t["date"]).year == py and date.fromisoformat(t["date"]).month == pm]
        a, b = _sum(cur, "debit"), _sum(prev, "debit")
        cur_l, prev_l = _month_label(p["year"], p["month"]), _month_label(py, pm)
        out["period"] = {"start": p["start"].isoformat(), "end": p["end"].isoformat(), "label": cur_l, "year": p["year"]}
        if not prev:
            out.update(title=f"{cur_l} vs {prev_l}", current=_rs(a), previous=0.0, rows=[],
                       reply_text=f"You spent {_inr(_rs(a))} in {cur_l}, but I have no transactions for {prev_l}, so there is nothing to compare with.")
            return out
        diff = a - b
        pct = round(diff / b * 100, 1) if b else None
        cc, pc = {r["label"]: r["amount"] for r in _by_category(cur)}, {r["label"]: r["amount"] for r in _by_category(prev)}
        movers = sorted(({"label": c, "current": cc.get(c, 0.0), "previous": pc.get(c, 0.0),
                          "change": round(cc.get(c, 0.0) - pc.get(c, 0.0), 2)} for c in set(cc) | set(pc)),
                        key=lambda r: -abs(r["change"]))[:5]
        out.update(title=f"{cur_l} vs {prev_l}", current=_rs(a), previous=_rs(b), difference=_rs(diff), change_pct=pct, rows=movers)
        direction = "more" if diff > 0 else "less" if diff < 0 else "the same"
        txt = f"You spent {_inr(_rs(a))} in {cur_l} and {_inr(_rs(b))} in {prev_l}"
        txt += (f": {_inr(abs(_rs(diff)))} {direction}" + (f" ({abs(pct)}%)." if pct is not None else ".")) if diff else ": no change."
        big = [m for m in movers if m["change"] != 0][:2]
        if big:
            txt += " Biggest changes: " + "; ".join(f"{m['label']} {'up' if m['change'] > 0 else 'down'} {_inr(abs(m['change']))}" for m in big) + "."
        if notes:
            txt = notes[0] + " " + txt
        out["reply_text"] = txt
    return out


def _pub(p: dict) -> dict:
    return {"start": p["start"].isoformat(), "end": p["end"].isoformat(), "label": p["label"], "explicit": p.get("explicit", True),
            **({"year": p["year"]} if "year" in p else {})}


# ------------------------------------------------------------------------------------------ building the txn list
def normalise_sources(statement_rows: list[dict], entries: list[dict], payments: list[dict]) -> list[dict]:
    """Common shape: {date, kind, amount_paise, description, category, source}."""
    out = []
    for r in statement_rows:
        out.append({"date": r["txn_date"], "kind": r["kind"], "amount_paise": int(round(float(r["amount"]) * 100)),
                    "description": r["description"], "category": r.get("category"), "source": "statement"})
    for e in entries:
        out.append({"date": e["entry_date"], "kind": e["kind"], "amount_paise": int(round(float(e["amount"]) * 100)),
                    "description": e["description"], "category": e.get("category"), "source": "entry"})
    for t in payments:
        if t.get("status") != "COMPLETED" or not t.get("created_at"):
            continue
        out.append({"date": str(t["created_at"])[:10], "kind": "debit", "amount_paise": int(round(float(t.get("amount", 0)) * 100)),
                    "description": str(t.get("to") or t.get("note") or "Simulated payment"), "category": t.get("category"),
                    "source": "payment"})
    return [t for t in out if t["amount_paise"] > 0]
