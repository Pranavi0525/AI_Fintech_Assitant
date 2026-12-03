"""Chat orchestrator: handle_chat(message, history, user_token) -> structured JSON.

Every response has the shape
    {reply_text, intent, module, cards: [...], citations: [...], module_status, disclaimer}
(plus the extra keys `modules_used`, `second_opinion` and, for the UI, `requires_login`).

HARD RULES enforced here
  * Chat text NEVER moves money. The payments branch only returns a "confirm_payment" card; the
    browser calls /transfer or /bill (with an Idempotency-Key) when the user presses Confirm.
    This module contains no call to POST /payments/transfer or /payments/bill at all.
  * Every figure in reply_text comes from a service response. Nothing is estimated or invented.
    If a module is offline the answer says so.

PAYMENTS -> PHASE 2 FIELD MAPPING (budget_help)
  Source: GET /payments/transactions?status=COMPLETED (only money that really left the account;
  BLOCKED, FAILED, PENDING_REVIEW and REVERSED payments are excluded).
    payments field        ->  Phase 2 TxnIn field   rule
    id                    ->  txn_id                str(id)
    user_id               ->  user_id               str(user_id)
    created_at            ->  timestamp             first 19 chars: "YYYY-MM-DDTHH:MM:SS" (UTC, no zone)
    amount ("1500.00")    ->  amount                float(Decimal(amount)), always positive
    (constant)            ->  direction             "debit"  (the payments history has outflows only)
    to + type             ->  description           BILL_PAYMENT: "Bill payment to <to>"
                                                    TRANSFER:     "Transfer to <to>"
    to (BILL_PAYMENT)     ->  merchant              <to>
  NOT sent: category (Phase 2 re-categorises from the description), channel, balance_after.
  Consequence, stated honestly in the summary: the payments history has no income credits, so Phase 2
  cannot see income unless it infers it; the summary only quotes income/savings if Phase 2 returns them.

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from . import config
from . import loan as loan_engine
from . import moneyq, personal, savings_plan
from .clients import AuthExpired, ModuleOffline, Registry, Reply, UpstreamError
from .intent import IntentResult, extract_amount, mentions_foreign_market, normalise_rag_intent, route
from .store import Store

_default: dict[str, Any] = {}


def get_defaults() -> tuple[Registry, Store]:
    if "registry" not in _default:
        _default["registry"] = Registry()
        _default["store"] = Store(config.DB_PATH)
    return _default["registry"], _default["store"]


# ---------------------------------------------------------------- formatting helpers
def inr(value: Any) -> str:
    """Indian digit grouping: 1234567.5 -> 'Rs 12,34,567.50'."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "Rs ?"
    sign = "-" if v < 0 else ""
    v = abs(v)
    whole = round(v) if abs(v - round(v)) < 0.005 else None
    if whole is not None:
        digits, frac = str(int(whole)), ""
    else:
        digits, frac = f"{int(v):d}", f".{round((v - int(v)) * 100):02d}"
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])
    return f"{sign}Rs {digits}{frac}"


def _num(d: Any, key: str) -> float | None:
    v = d.get(key) if isinstance(d, dict) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _label(module: str) -> str:
    spec = config.MODULES.get(module)
    return spec.label if spec else module


def respond(registry: Registry, intent: str, module: str, text: str, *, cards=None, citations=None,
            disclaimer: str | None = None, modules_used=None, **extra) -> dict:
    out = {
        "reply_text": text, "intent": intent, "module": module,
        "cards": cards or [], "citations": citations or [],
        "module_status": dict(registry.status),
        "disclaimer": disclaimer or config.SIMULATED_BANNER,
        "modules_used": modules_used or [module],
    }
    out.update(extra)
    return out


def offline_response(registry: Registry, intent: str, exc: ModuleOffline) -> dict:
    label = _label(exc.module)
    text = (f"The {label} module is offline right now ({exc.reason}), so I can't answer this from live data. "
            f"Everything else keeps working. Please try again once that module is back.")
    return respond(registry, intent, exc.module, text,
                   cards=[{"type": "module_offline", "data": {"module": exc.module, "label": label,
                                                              "reason": exc.reason}}])


def login_required(registry: Registry, intent: str, module: str = "payments") -> dict:
    return respond(registry, intent, module, "Please log in first. This answer needs your own account data.",
                   requires_login=True)


# ---------------------------------------------------------------- payments helpers
def unwrap(reply: Reply, module: str = "payments") -> Any:
    """Payments wraps success as {simulated, notice, disclaimer, data} and errors as {error: {status, message}}."""
    if reply.status == 401:
        raise AuthExpired()
    body = reply.data
    if reply.status >= 400:
        msg = ""
        if isinstance(body, dict):
            err = body.get("error")
            msg = (err.get("message") if isinstance(err, dict) else None) or str(body.get("detail") or "")
        raise UpstreamError(module, reply.status, msg or "request failed")
    if isinstance(body, dict) and "data" in body:
        return body["data"]
    return body


def _claims_unverified(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload.encode()))
    except Exception:  # noqa: BLE001
        return {}


_identity_cache: dict[str, tuple[float, int]] = {}


async def identify(registry: Registry, token: str | None) -> int:
    """Return the numeric user id for a Bearer token.

    The payments module is the only component that can verify the JWT, so the token is first
    validated by calling GET /accounts/me. Only after that succeeds are the (unverified) claims
    read to learn the user id (claim "uid"). A forged token fails at payments, so it never
    reaches the claim-reading step.
    """
    if not token:
        raise AuthExpired()
    key = hashlib.sha256(token.encode()).hexdigest()
    hit = _identity_cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    unwrap(await registry.payments.request("GET", "/accounts/me", token=token))  # raises AuthExpired on 401
    uid = _claims_unverified(token).get("uid")
    if isinstance(uid, str) and uid.isdigit():
        uid = int(uid)
    if not isinstance(uid, int) or isinstance(uid, bool):
        raise UpstreamError("payments", 502, "could not read the user id from the token")
    if len(_identity_cache) > 500:
        _identity_cache.clear()
    _identity_cache[key] = (time.time() + 60, uid)
    return uid


_GENERIC_NAME_TOKENS = {"demo", "ltd", "limited", "pvt", "private", "co", "company", "the", "board", "dept", "inc"}


def _norm_name(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())).strip()


def match_beneficiaries(payee: str, items: list[dict]) -> list[dict]:
    p = _norm_name(payee)
    if not p:
        return []
    exact = [b for b in items if _norm_name(b.get("name", "")) == p]
    if exact:
        return exact
    if len(p) >= 3:
        contains = [b for b in items if p in _norm_name(b.get("name", "")) or
                    (len(_norm_name(b.get("name", ""))) >= 3 and _norm_name(b.get("name", "")) in p)]
        if contains:
            return contains
    sig = {t for t in p.split() if t not in _GENERIC_NAME_TOKENS and len(t) >= 3}
    return [b for b in items if sig & {t for t in _norm_name(b.get("name", "")).split()
                                       if t not in _GENERIC_NAME_TOKENS}] if sig else []


async def fetch_completed_transactions(registry: Registry, token: str) -> tuple[list[dict], int]:
    items: list[dict] = []
    offset, page, total = 0, 100, 0
    while len(items) < config.TRANSACTION_FETCH_CAP:
        reply = await registry.payments.request(
            "GET", "/transactions", token=token,
            params={"status": "COMPLETED", "limit": page, "offset": offset})
        data = unwrap(reply)
        batch = data.get("items", []) if isinstance(data, dict) else []
        total = data.get("total", len(batch)) if isinstance(data, dict) else len(batch)
        items.extend(batch)
        offset += page
        if not batch or offset >= total:
            break
    return [i for i in items if i.get("status") == "COMPLETED"], total


def to_budget_txn(item: dict) -> dict:
    """Map one payments transaction to the Phase 2 TxnIn schema (see the table in the module docstring)."""
    label = item.get("to") or "Unknown payee"
    is_bill = item.get("type") == "BILL_PAYMENT"
    out = {
        "txn_id": str(item.get("id")), "user_id": str(item.get("user_id")),
        "timestamp": (item.get("created_at") or "")[:19] or None,
        "amount": float(Decimal(str(item.get("amount", "0")))),
        "direction": "debit",
        "description": f"Bill payment to {label}" if is_bill else f"Transfer to {label}",
    }
    if is_bill:
        out["merchant"] = label
    return out


async def analyze_user(registry: Registry, token: str, store=None) -> tuple[dict | None, dict]:
    """Fetch the user's completed payments (plus, when a store is given, their manual entries and saved budget
    limits), map them, call Phase 2 /analyze. Returns (analysis, meta)."""
    items, total = await fetch_completed_transactions(registry, token)
    txns = [to_budget_txn(i) for i in items]
    entries, limits = [], {}
    if store is not None:
        uid = await identify(registry, token)
        entries, limits = store.list_entries(uid), store.get_limits(uid)
        txns += [personal.entry_to_budget_txn(e) for e in entries]
    meta = {"completed_payments_found": len(items), "completed_payments_total": total,
            "manual_entries_found": len(entries), "custom_limits_applied": len(limits),
            "mapping": "payments COMPLETED -> Phase 2 TxnIn (direction=debit; see orchestrator docstring); "
                       "manual entries -> TxnIn (direction=their own)"}
    if not txns:
        return None, meta
    body: dict = {"transactions": txns}
    if limits:
        body.update(limits=limits, limit_type="amount")
    reply = await registry.budget.request("POST", "/analyze", json_body=body)
    if reply.status >= 400:
        detail = reply.data.get("detail") if isinstance(reply.data, dict) else None
        raise UpstreamError("budget", reply.status, str(detail)[:200] if detail else "analysis failed")
    return reply.data, meta


# ---------------------------------------------------------------- budget summary
def summarize_budget(a: dict) -> str:
    s = a.get("summary") or {}
    lines = []
    spend, n_used = _num(s, "total_spend"), a.get("transactions_used")
    month = a.get("month") or "your latest month"
    if spend is not None:
        extra = f" across {n_used} transactions" if isinstance(n_used, int) else ""
        lines.append(f"In {month} you spent {inr(spend)}{extra}.")
    cats = s.get("spend_by_category") or []
    top = [f"{c.get('category')} {inr(c.get('amount'))} ({c.get('share_pct'):.0f}%)"
           for c in cats[:3] if isinstance(c, dict) and isinstance(c.get("share_pct"), (int, float))]
    if top:
        lines.append("Biggest categories: " + ", ".join(top) + ".")
    income = _num(s, "total_income")
    if income is not None and income > 0:
        saved, rate = _num(s, "net_saved"), _num(s, "savings_rate_pct")
        bit = f"Income recorded: {inr(income)}"
        if saved is not None:
            bit += f"; net saved {inr(saved)}"
        if rate is not None:
            bit += f" ({rate:.1f}% savings rate)"
        lines.append(bit + ".")
    elif income is not None:
        lines.append("The payments history has no income credits, so I can't calculate a savings rate.")
    if a.get("limit_basis"):
        lines.append(f"Category limits are based on {a['limit_basis']}.")
    alerts = [x for x in (a.get("alerts") or []) if isinstance(x, dict)]
    if alerts:
        high = sum(1 for x in alerts if str(x.get("severity")).lower() == "high")
        lines.append(f"The budget module raised {len(alerts)} alert(s)" + (f", {high} high severity" if high else "") + ":")
        for x in alerts[:3]:
            lines.append(f"- {str(x.get('severity', '')).title()}: {x.get('message')}")
    else:
        lines.append("The budget module raised no alerts.")
    fc = a.get("forecast") or {}
    proj = _num(fc, "projected_month_end_spend")
    if proj is not None and fc.get("complete") is False:
        lines.append(f"At this pace the month could end near {inr(proj)} "
                     f"(confidence: {fc.get('confidence')}; {fc.get('days_elapsed')} of {fc.get('days_in_month')} days elapsed).")
    rec = [r for r in (a.get("recurring_payments") or []) if isinstance(r, dict)]
    if rec:
        parts = [f"{r.get('merchant')} about {inr(r.get('expected_amount'))} {r.get('frequency')}" for r in rec[:3]]
        lines.append("Recurring payments detected: " + "; ".join(parts) + ".")
    return "\n".join(lines)


# ---------------------------------------------------------------- fraud explanation
FEATURE_WORDS = {
    "amount": "the payment amount",
    "oldbalanceOrg": "your balance before the payment",
    "newbalanceOrig": "your balance after the payment",
    "oldbalanceDest": "the receiver's balance before the payment",
    "newbalanceDest": "the receiver's balance after the payment",
    "errorBalanceOrig": "a mismatch between the amount sent and the change in your balance",
    "errorBalanceDest": "a mismatch between the amount received and the change in the receiver's balance",
    "type_TRANSFER": "this being a transfer to another account",
    "type_PAYMENT": "this being a bill or merchant payment",
    "type_CASH_OUT": "this being a cash-out",
    "type_CASH_IN": "this being a cash-in",
    "type_DEBIT": "this being a debit",
    "step": "when in the month it happens",
}

DECISION_TEXT = {
    "ALLOW": "It would be allowed to go through.",
    "REVIEW": "It would be held for admin review before any money moves.",
    "BLOCK": "It would be blocked and no money would move.",
    "UNAVAILABLE": "The fraud service is unavailable, so the payment would be held for review (fail-safe). No score is available.",
}


def explain_reason(r: dict) -> str:
    name = FEATURE_WORDS.get(str(r.get("feature")), str(r.get("feature")))
    effect = str(r.get("effect") or "").lower()
    if "rais" in effect:
        arrow = "pushes the risk up"
    elif "lower" in effect:
        arrow = "pulls the risk down"
    else:
        arrow = effect or "affects the score"
    return f"{name} ({arrow})"


def explain_precheck(d: dict, payee: str, amount: str) -> str:
    decision = str(d.get("decision"))
    score = d.get("score")
    lines = [f"Safety check for {inr(amount)} to {payee}: {decision}."]
    if isinstance(score, (int, float)):
        lines.append(f"Fraud score {score:.4f} (scale 0 to 1; higher means more suspicious).")
    lines.append(DECISION_TEXT.get(decision, "The result could not be interpreted."))
    reasons = [r for r in (d.get("reasons") or []) if isinstance(r, dict)]
    if reasons:
        lines.append("Main factors: " + "; ".join(explain_reason(r) for r in reasons) + ".")
    problem = d.get("funds_and_limits_problem")
    if problem:
        lines.append(f"Separately, this payment would also fail the account rules: {problem}.")
    lines.append("No money was moved and no transaction was created.")
    return "\n".join(lines)


# ---------------------------------------------------------------- branches
async def _knowledge(registry, intent, message, history, prefetched=None):
    if prefetched is None:
        reply = await registry.assistant.request("POST", "/ask", json_body={"question": message, "history": []})
        if reply.status >= 400 or not isinstance(reply.data, dict):
            raise UpstreamError("assistant", reply.status, "the knowledge module returned an error")
        data = reply.data
    else:
        data = prefetched
    answer = str(data.get("answer", "")).strip()
    disclaimer = data.get("disclaimer") or "Educational information from public documents, not financial, tax or legal advice."
    if disclaimer and disclaimer in answer:
        answer = answer.replace(disclaimer, "").strip()
    return respond(registry, "knowledge_qa", "assistant", answer or "I could not find an answer in the documents.",
                   citations=data.get("citations") or [], disclaimer=disclaimer,
                   rag={"outcome": data.get("outcome"), "mode": data.get("mode"), "latency_ms": data.get("latency_ms")})


async def _budget(registry, token, store=None):
    if not token:
        return login_required(registry, "budget_help", "budget")
    analysis, meta = await analyze_user(registry, token, store=store)
    if analysis is None:
        return respond(registry, "budget_help", "payments",
                       "I found no completed payments or manual entries on your account yet, so there is nothing to "
                       "analyse. Make a payment or add an entry first and ask me again.", modules_used=["payments"])
    card = {"type": "budget_summary", "data": {
        "month": analysis.get("month"), "summary": analysis.get("summary"), "alerts": analysis.get("alerts") or [],
        "tips": analysis.get("tips") or [], "forecast": analysis.get("forecast"),
        "recurring_payments": analysis.get("recurring_payments") or [], "limit_basis": analysis.get("limit_basis"),
        "monthly_trend": analysis.get("monthly_trend") or [], "meta": meta}}
    return respond(registry, "budget_help", "budget", summarize_budget(analysis), cards=[card],
                   disclaimer=analysis.get("disclaimer") or config.BUDGET_FALLBACK_DISCLAIMER,
                   modules_used=["payments", "budget"])


_CATEGORY_CACHE: dict[tuple[str, str], str] = {}
MONEY_DISCLAIMER = ("Computed by code from your own recorded transactions (bank-statement imports, manual entries and "
                    "completed simulated payments). Educational insight only, not financial advice.")


async def _categorise_for_questions(registry, txns: list[dict]) -> bool:
    """Give every transaction a Phase 2 category name (imported rows have none; payments use their own labels).
    Returns False if the budget module could not be reached for some descriptions. Results are cached in memory."""
    import asyncio
    need: dict[tuple[str, str], float] = {}
    for t in txns:
        if t.get("category") not in personal.CATEGORIES:
            need.setdefault((t["description"], t["kind"]), t["amount_paise"] / 100)
    todo = [k for k in need if k not in _CATEGORY_CACHE][:300]
    reachable = True
    sem = asyncio.Semaphore(8)

    async def one(key):
        async with sem:
            r = await registry.budget.request("POST", "/categorize", retries=0,
                                              json_body={"description": key[0], "amount": need[key], "direction": key[1]})
        if r.ok and isinstance(r.data, dict) and r.data.get("category") in personal.CATEGORIES:
            if len(_CATEGORY_CACHE) > 5000:
                _CATEGORY_CACHE.clear()
            _CATEGORY_CACHE[key] = r.data["category"]

    if todo:
        try:
            await asyncio.gather(*(one(k) for k in todo))
        except ModuleOffline:
            reachable = False
    for t in txns:
        if t.get("category") not in personal.CATEGORIES:
            t["category"] = _CATEGORY_CACHE.get((t["description"], t["kind"]))
    return reachable


async def _my_money(registry, store, token, message):
    if not token:
        return login_required(registry, "my_money", "payments")
    uid = await identify(registry, token)
    entries = store.list_entries(uid)
    payments, payments_note = [], None
    try:
        payments, _ = await fetch_completed_transactions(registry, token)
    except ModuleOffline:
        payments_note = "The payments module is offline, so simulated payments are not included."
    txns = moneyq.normalise_sources([], entries, payments)
    reachable = await _categorise_for_questions(registry, txns) if txns else True
    res = moneyq.answer(message, txns)
    text = res["reply_text"]
    notes = list(res.get("notes") or [])
    if payments_note:
        notes.append(payments_note)
    if not reachable:
        notes.append("The budget module is offline, so some transactions show as uncategorised.")
    # a card whenever the reply quotes figures (even a zero result), so the number validator can check them
    has_figures = bool(res.get("rows")) or any(k in res for k in ("total", "current", "data_covers", "period_total_spend"))
    if not res.get("ok") or not has_figures:
        return respond(registry, "my_money", "gateway", text, disclaimer=MONEY_DISCLAIMER, modules_used=["gateway"])
    data = {k: v for k, v in res.items() if k not in ("reply_text", "ok", "question", "notes")}
    data["notes"] = notes
    data["data_sources"] = {"entries": len(entries), "payments": len(payments)}
    if notes and notes != list(res.get("notes") or []):
        text += " Note: " + " ".join(n for n in notes if n not in text)
    return respond(registry, "my_money", "gateway", text, cards=[{"type": "money_answer", "data": data}],
                   disclaimer=MONEY_DISCLAIMER, modules_used=["payments", "budget", "gateway"])


def summarize_stock_screen(d: dict) -> str:
    """Chat text built ONLY from numbers that are also in the card, so the agent's number validator can check it."""
    picks = d.get("picks") or []
    lines = [f"Educational screen of Indian large-cap stocks for your {d.get('band_used')} band, using the last "
             f"{d.get('window_years')} years of prices (data as of {d.get('data_as_of')})."]
    if d.get("band_used") != d.get("band_requested") and d.get("savings_rate_pct") is not None:
        lines.append(f"Your band was lowered from {d.get('band_requested')} to {d.get('band_used')} because your recorded "
                     f"savings rate is {d['savings_rate_pct']}%.")
    elif d.get("savings_rate_pct") is None:
        lines.append("No income was recorded, so I could not check your savings rate and used your saved band as it is.")
    if not picks:
        lines.append(f"No stock passes this band's risk limits in the price data I have ({d.get('with_data')} of "
                     f"{d.get('universe_size')} stocks had enough history).")
    else:
        lines.append(f"{d.get('passing')} of {d.get('with_data')} stocks with enough history pass this band's limits. "
                     "Best matches on historical risk and return:")
        ml = d.get("ml") or {}
        if ml.get("used"):
            lines.append(f"The order also uses an experimental trained model's resilience estimate (low weight, rules stay in charge): the chance that a stock's worst fall over "
                         f"the next {ml.get('horizon_days')} trading days stays shallower than {ml.get('drawdown_limit_pct')}%.")
        for p in picks:
            res = f", resilience estimate {p['resilience_pct']}%" if p.get("resilience_pct") is not None else ""
            lines.append(f"- {p['name']} ({p['sector']}): beta {p['beta']:.2f}, volatility {p['vol_pct']}%, "
                         f"worst fall {p['drawdown_pct']}%{res}.")
    lines.append("This is a screen of past data, not a recommendation to buy or sell any security.")
    return "\n".join(lines)


async def _stock_screen(registry, store, token, message):
    if not token:
        return login_required(registry, "stock_screen", "investments")
    uid = await identify(registry, token)
    saved = store.get_band(uid)
    if not saved:
        return respond(registry, "stock_screen", "investments",
                       "I need your risk profile before I can screen stocks for you. It takes about two minutes: "
                       "eight questions on the Invest page.",
                       cards=[{"type": "risk_questionnaire", "data": {"href": "/invest"}}], disclaimer=config.DISCLAIMER)
    rate, note = None, None
    try:
        analysis, _ = await analyze_user(registry, token, store=store)
        s = (analysis or {}).get("summary") or {}
        income = _num(s, "total_income")
        if income is not None and income > 0:
            rate = _num(s, "savings_rate_pct")
    except (ModuleOffline, UpstreamError):
        note = "The budget module was not reachable, so I could not adjust for your savings rate."
    body: dict = {"band": saved["band"], "n": 5}
    if rate is not None:
        body["savings_rate_pct"] = rate
    reply = await registry.investments.request("POST", "/screen-stocks", json_body=body)
    if reply.status == 409:
        return respond(registry, "stock_screen", "investments",
                       "The stock price data has not been downloaded yet, so I can't screen stocks. The project owner can "
                       "download it once with: python -m src.phase3.stock_screen --refresh", disclaimer=config.DISCLAIMER)
    if reply.status >= 400 or not isinstance(reply.data, dict):
        raise UpstreamError("investments", reply.status, "stock screen failed")
    d = reply.data
    text = summarize_stock_screen(d)
    if note:
        text += " Note: " + note
    return respond(registry, "stock_screen", "investments", text,
                   cards=[{"type": "stock_screen", "data": {**d, "note": note}}],
                   disclaimer=d.get("disclaimer") or config.DISCLAIMER, modules_used=["budget", "investments"])


def _today():
    return date.today()


def summarize_savings_plan(p: dict) -> str:
    """Chat text built ONLY from numbers that are also in the card, so the agent's number validator can check it.
    (No numbered steps and no example amounts: every digit in the text must come from the card.)"""
    b, ms, ef = p.get("basis"), p.get("monthly_saving"), p.get("emergency_fund")
    lines: list[str] = []
    if b and b.get("income_known"):
        head = (f"From your own records for {b['period_label']} ({b['months_used']} month(s) of data): you earned about "
                f"{inr(b['avg_income'])} and spent about {inr(b['avg_spend'])} a month, ")
        if b["avg_surplus"] >= 0:
            lines.append(head + f"leaving about {inr(b['avg_surplus'])} ({b['savings_rate_pct']}% savings rate).")
        else:
            lines.append(head + f"so you spend about {inr(b['avg_shortfall'])} more than you earn each month "
                                f"({b['savings_rate_abs_pct']}% of your income).")
        if b.get("partial_month_excluded"):
            lines.append("The current month is not finished, so I left it out.")
        elif b.get("only_partial_month"):
            lines.append("Only the current, unfinished month has data, so these averages may change.")
    elif b:
        lines.append(f"Your records show spending of about {inr(b['avg_spend'])} a month but no income, so I cannot work out "
                     "your surplus.")
    if p.get("status") == "no_surplus":
        if b and b.get("income_known"):
            lines.append("That leaves too little to set aside a regular amount safely, so a savings plan would not help yet. "
                         "Review your spending on the Budget page, or tell me how much you can save each month.")
        else:
            lines.append("Add your income as an entry or import a bank statement, or tell me how much you can save each "
                         "month, and I will compare your options.")
        return "\n".join(lines)

    for w in p.get("warnings") or []:
        if w["code"] == "requested_above_surplus" and b and b.get("avg_surplus") is not None:
            if b["avg_surplus"] > 0:
                lines.append(f"Note: the amount you named is more than your average surplus of {inr(b['avg_surplus'])}, "
                             "so it may be hard to keep up.")
            else:
                lines.append("Note: your records show no monthly surplus right now, so this amount would have to come from "
                             "cutting spending or from money you already hold.")
        elif w["code"] == "tenure_adjusted":
            lines.append(f"I changed the tenure from {w['requested_months']} to {w['used_months']} months, the range I can model.")
        elif w["code"] == "amount_ignored":
            lines.append("The monthly amount you typed was outside what I can model, so I ignored it.")
    if not b:
        lines.append("I have no income or spending records for you yet, so this uses only the amount you named.")
    if ms["source"] == "recommended":
        lines.append(f"I suggest saving {inr(ms['amount'])} a month: {ms['recommended_share_pct']}% of that surplus, keeping the "
                     "rest as slack for months that cost more.")
    else:
        lines.append(f"Using the {inr(ms['amount'])} a month you named.")
    lines.append(f"Over {p['tenure_months']} months that puts {inr(p['total_deposited'])} aside.")
    if ef:
        tail = (" which is longer than this whole plan, so for now keep all of it where you can reach it quickly."
                if ef["fills_whole_plan"] else ", so once that is done the rest can go into a fixed-tenure option.")
        lines.append(f"First, safety: an emergency fund of {ef['months_of_spending']} months of spending is {inr(ef['target'])}. "
                     f"At {inr(ms['amount'])} a month that takes about {ef['months_to_build']} months," + tail +
                     " I cannot see money you already hold elsewhere, so skip this if you already have such a fund.")
    lines.append(f"Here is what that monthly amount grows to over {p['tenure_months']} months, before tax:")
    access = {"savings_account": "Instant access.", "liquid_fund": "Quick access; returns are not guaranteed.",
              "recurring_deposit": "Locked in; leaving early usually costs a penalty."}
    for o in p["options"]:
        if o["rate_you_set"]:
            body = f"{inr(o['maturity_typical'])} at your rate of {o['rate_typical_pct']}%"
        else:
            body = (f"{inr(o['maturity_typical'])} at a typical {o['rate_typical_pct']}% (from {inr(o['maturity_low'])} at "
                    f"{o['rate_low_pct']}% to {inr(o['maturity_high'])} at {o['rate_high_pct']}%)")
        lines.append(f"- {o['label']}: {body}. {access[o['key']]}")
    by_key = {o["key"]: o for o in p["options"]}
    first, second = by_key[p["liquid_ranking"][0]], by_key[p["liquid_ranking"][1]]
    lines.append(f"For high interest, a short tenure and quick access, the best fit by typical maturity among the options you can "
                 f"leave without a penalty is the {first['label'].lower()} ({inr(first['maturity_typical'])}), ahead of the "
                 f"{second['label'].lower()} ({inr(second['maturity_typical'])}).")
    d = p["lock_in_difference"]
    if d["rd_is_higher"]:
        lines.append(f"The recurring deposit would end {inr(d['amount_abs'])} higher at these rates but locks the money, so it "
                     "suits only money you are sure you will not need during the tenure.")
    else:
        lines.append(f"The recurring deposit would end {inr(d['amount_abs'])} lower at these rates and locks the money, so it "
                     f"does not beat the {first['label'].lower()} here.")
    lines.append("These rates are assumptions, not quotes. Type your own, for example \"recurring deposit at 7%\", or check the "
                 "current rate with your bank or fund house before you decide.")
    return "\n".join(lines)


async def _savings_plan(registry, store, token, message):
    if not token:
        return login_required(registry, "savings_plan", "payments")
    uid = await identify(registry, token)
    entries = store.list_entries(uid)
    payments, note = [], None
    try:
        payments, _ = await fetch_completed_transactions(registry, token)
    except ModuleOffline:
        note = "The payments module is offline, so simulated payments are not included."
    txns = moneyq.normalise_sources([], entries, payments)
    req = savings_plan.parse_request(message)
    base = savings_plan.baseline(txns, _today())
    if base is None and req["monthly"] is None:
        return respond(registry, "savings_plan", "gateway",
                       "I can't see any income or spending in your records yet, so I have nothing to base a plan on. Add your "
                       "income and spending as entries or import a bank statement, or tell me how much you can save each month "
                       "and I will compare your options.", disclaimer=savings_plan.DISCLAIMER, modules_used=["gateway"])
    plan = savings_plan.build_plan(base, req["monthly"], req["tenure_months"], req["rates"])
    plan["note"] = note
    plan["data_sources"] = {"entries": len(entries), "payments": len(payments)}
    text = summarize_savings_plan(plan)
    if note:
        text += " Note: " + note
    return respond(registry, "savings_plan", "gateway", text, cards=[{"type": "savings_plan", "data": plan}],
                   disclaimer=savings_plan.DISCLAIMER, modules_used=["payments", "gateway"])


async def _list_beneficiaries(registry, token) -> list[dict]:
    data = unwrap(await registry.payments.request("GET", "/beneficiaries", token=token))
    return [b for b in (data or []) if isinstance(b, dict)]


def _names(items: list[dict]) -> str:
    return ", ".join(str(b.get("name")) for b in items) or "none yet"


async def _fraud(registry, token, result: IntentResult):
    if not token:
        return login_required(registry, "fraud_check", "fraud")
    amount, payee = result.amount, result.payee
    if amount is None or not payee:
        bens = await _list_beneficiaries(registry, token)
        need = []
        if amount is None:
            need.append("the amount")
        if not payee:
            need.append("who you would pay")
        return respond(registry, "fraud_check", "fraud",
                       f"I can check that, but I still need {' and '.join(need)}. "
                       "Try: \"Is paying 5000 rupees to Ravi safe?\"\n"
                       f"Your saved beneficiaries: {_names(bens)}.", modules_used=["payments", "fraud"])
    bens = await _list_beneficiaries(registry, token)
    matches = match_beneficiaries(payee, bens)
    if not matches:
        return respond(registry, "fraud_check", "fraud",
                       f"\"{payee}\" is not in your beneficiary list, and the safety check works on saved "
                       f"beneficiaries only. Your beneficiaries: {_names(bens)}. "
                       "Add the payee on the Pay page, then ask again.",
                       cards=[{"type": "add_beneficiary", "data": {"href": "/pay", "payee": payee}}],
                       modules_used=["payments", "fraud"])
    if len(matches) > 1:
        return respond(registry, "fraud_check", "fraud",
                       f"\"{payee}\" matches more than one beneficiary: {_names(matches)}. Which one do you mean?",
                       modules_used=["payments", "fraud"])
    ben = matches[0]
    amount_str = f"{amount:.2f}"
    reply = await registry.payments.request("POST", "/payments/precheck", token=token,
                                            json_body={"beneficiary_id": ben["id"], "amount": amount_str})
    data = unwrap(reply)
    if str(data.get("decision")) == "UNAVAILABLE":
        registry.status["fraud"] = "offline"
    else:
        registry.status["fraud"] = "online"
    card = {"type": "fraud_result", "data": {
        "decision": data.get("decision"), "score": data.get("score"), "payee": ben.get("name"),
        "beneficiary_id": ben.get("id"), "amount": amount_str, "currency": "INR",
        "would_status": data.get("would_status"), "problem": data.get("funds_and_limits_problem"),
        "reasons": [dict(r, plain=explain_reason(r)) for r in (data.get("reasons") or []) if isinstance(r, dict)],
        "moved_money": False}}
    return respond(registry, "fraud_check", "fraud", explain_precheck(data, ben.get("name", payee), amount_str),
                   cards=[card], disclaimer=config.FRAUD_NOTE, modules_used=["payments", "fraud"])


async def _investment(registry, store, token):
    if not token:
        return login_required(registry, "investment_reco", "investments")
    uid = await identify(registry, token)
    saved = store.get_band(uid)
    if not saved:
        return respond(registry, "investment_reco", "investments",
                       "I need your risk profile before I can show an educational allocation. "
                       "It takes about two minutes: eight questions on the Invest page.",
                       cards=[{"type": "risk_questionnaire", "data": {"href": "/invest"}}],
                       disclaimer=config.DISCLAIMER)
    reply = await registry.investments.request("POST", "/recommend", json_body={"band": saved["band"]})
    if reply.status >= 400 or not isinstance(reply.data, dict):
        raise UpstreamError("investments", reply.status, "recommendation failed")
    d = reply.data
    alloc = [a for a in (d.get("allocation") or []) if isinstance(a, dict)]
    funds = [f for f in (d.get("funds") or []) if isinstance(f, dict)]
    lines = [f"Your saved risk band is {d.get('band', saved['band'])}. Educational allocation for that band:"]
    lines.append(", ".join(f"{a.get('asset_class')} {a.get('applied_pct')}%" for a in alloc) + ".")
    if d.get("allocation_rationale"):
        lines.append(str(d["allocation_rationale"]))
    top = sorted(funds, key=lambda f: -(f.get("weight_pct") or 0))[:3]
    if top:
        bits = []
        for f in top:
            c3 = f.get("cagr_3y")
            bits.append(f"{f.get('scheme_name')} ({f.get('weight_pct')}% of the mix"
                        + (f", 3-year CAGR {c3 * 100:.1f}%" if isinstance(c3, (int, float)) else "") + ")")
        lines.append("Largest holdings: " + "; ".join(bits) + ".")
    st = d.get("portfolio_historical_stats") or {}
    if st.get("available") and isinstance(st.get("cagr"), (int, float)):
        lines.append(f"Historical, illustrative only: this mix returned about {st['cagr'] * 100:.1f}% a year "
                     f"from {st.get('start')} to {st.get('end')}.")
    lines.append(config.DISCLAIMER)
    card = {"type": "allocation", "data": {
        "band": d.get("band", saved["band"]), "allocation": alloc, "funds": funds[:10],
        "portfolio_historical_stats": st, "data_as_of": d.get("data_as_of"),
        "rationale": d.get("allocation_rationale")}}
    return respond(registry, "investment_reco", "investments", "\n".join(lines), cards=[card],
                   disclaimer=config.DISCLAIMER)


async def _payments(registry, token, message, result: IntentResult):
    """NEVER moves money. Returns confirm_payment cards; the UI's Confirm button does the rest."""
    if not token:
        return login_required(registry, "payments")
    low = message.lower()
    note = "Nothing has been paid. I never move money from chat text; press Confirm on the card to pay."
    if re.search(r"\bbills?\b", low):
        data = unwrap(await registry.payments.request("GET", "/bills", token=token, params={"status": "PENDING"}))
        pending = [b for b in (data or []) if isinstance(b, dict) and b.get("status") == "PENDING"]
        if not pending:
            return respond(registry, "payments", "payments", "You have no pending bills to pay.")
        sig = lambda b: [t for t in _norm_name(b.get("biller", "")).split()  # noqa: E731
                         if t not in _GENERIC_NAME_TOKENS and t not in {"bill", "bills"} and len(t) >= 3]
        named = [b for b in pending if any(t in low for t in sig(b))]
        cands = sorted(named or pending, key=lambda b: str(b.get("due_date")))[:5]
        cards = [{"type": "confirm_payment", "data": {
            "action": "pay_bill", "bill_id": b["id"], "payee": b.get("biller"), "amount": b.get("amount"),
            "currency": "INR", "due_date": b.get("due_date")}} for b in cands]
        if len(cands) == 1:
            b = cands[0]
            text = f"I found your pending bill: {b.get('biller')}, {inr(b.get('amount'))}, due {b.get('due_date')}. {note}"
        else:
            text = f"You have {len(cands)} pending bills to choose from. Each card has its own Confirm button. {note}"
        return respond(registry, "payments", "payments", text, cards=cards)
    bens = await _list_beneficiaries(registry, token)
    if not result.payee:
        return respond(registry, "payments", "payments",
                       f"Who should receive the money? Your saved beneficiaries: {_names(bens)}. "
                       "Try: \"send 500 to Ravi\".")
    matches = match_beneficiaries(result.payee, bens)
    if not matches:
        return respond(registry, "payments", "payments",
                       f"\"{result.payee}\" is not in your beneficiary list. Your beneficiaries: {_names(bens)}. "
                       "Add the payee on the Pay page first.",
                       cards=[{"type": "add_beneficiary", "data": {"href": "/pay", "payee": result.payee}}])
    if len(matches) > 1:
        return respond(registry, "payments", "payments",
                       f"\"{result.payee}\" matches more than one beneficiary: {_names(matches)}. Which one?")
    ben = matches[0]
    if result.amount is None:
        return respond(registry, "payments", "payments",
                       f"How much do you want to send to {ben.get('name')}? Try: \"send 500 to {ben.get('name')}\".")
    amount_str = f"{result.amount:.2f}"
    card = {"type": "confirm_payment", "data": {
        "action": "transfer", "beneficiary_id": ben["id"], "payee": ben.get("name"), "amount": amount_str,
        "currency": "INR"}}
    return respond(registry, "payments", "payments",
                   f"I can set up a transfer of {inr(amount_str)} to {ben.get('name')}. {note}", cards=[card])


async def _reminders(registry, token):
    if not token:
        return login_required(registry, "reminders")
    d = unwrap(await registry.payments.request("GET", "/reminders", token=token))
    d = d if isinstance(d, dict) else {}
    overdue, upcoming = d.get("overdue") or [], d.get("upcoming") or []
    sug = d.get("suggested_recurring") or []
    lines = [f"Bills as of {d.get('as_of')} (window: next {d.get('window_days')} days)."]
    if overdue:
        lines.append(f"{len(overdue)} overdue:")
        for b in overdue:
            lines.append(f"- {b.get('biller')} {inr(b.get('amount'))}, due {b.get('due_date')} "
                         f"({abs(int(b.get('days_until_due', 0)))} days overdue)")
    else:
        lines.append("Nothing is overdue.")
    if upcoming:
        lines.append(f"{len(upcoming)} upcoming:")
        for b in upcoming:
            lines.append(f"- {b.get('biller')} {inr(b.get('amount'))}, due {b.get('due_date')} "
                         f"(in {b.get('days_until_due')} days)")
    else:
        lines.append(f"No bills fall due in the next {d.get('window_days')} days.")
    if sug:
        lines.append("Looks recurring: " + "; ".join(
            f"{s.get('biller')} ({str(s.get('cadence')).lower()}, typically {inr(s.get('typical_amount'))}, "
            f"last paid {s.get('last_paid')})" for s in sug) + ".")
    if overdue or upcoming:
        lines.append("To pay one, say for example: \"pay my broadband bill\". I will show a confirm card first.")
    return respond(registry, "reminders", "payments", "\n".join(lines),
                   cards=[{"type": "reminders", "data": d}])


_RATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent|percent)", re.I)
_TENURE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|months?|mos?)\b", re.I)


def parse_loan_slots(message: str) -> dict:
    """Pull principal, annual rate and tenure (months) out of a sentence. Missing slots stay None."""
    text = message or ""
    rate_m, ten_m = _RATE_RE.search(text), _TENURE_RE.search(text)
    rest = _TENURE_RE.sub(" ", _RATE_RE.sub(" ", text))
    principal = extract_amount(rest)
    months = None
    if ten_m:
        n = float(ten_m.group(1))
        months = int(round(n * 12)) if ten_m.group(2).lower().startswith(("y",)) else int(round(n))
    ltype = next((k for k in ("home", "car", "education", "personal") if re.search(rf"\b{k}\b", text, re.I)), "personal")
    return {"principal": float(principal) if principal else None,
            "annual_rate_pct": float(rate_m.group(1)) if rate_m else None, "months": months, "loan_type": ltype}


async def _loan(registry, message):
    slots = parse_loan_slots(message)
    missing = [k for k in ("principal", "annual_rate_pct", "months") if slots[k] is None]
    if missing:
        names = {"principal": "loan amount", "annual_rate_pct": "interest rate", "months": "tenure"}
        return respond(registry, "loan_emi", "gateway",
                       "I can calculate that. Please tell me the " + ", ".join(names[m] for m in missing) +
                       ", for example: \"10 lakh at 9% for 5 years\". Or open the Loan page to compare offers.",
                       cards=[{"type": "loan_form", "data": {"href": "/loan", **{k: v for k, v in slots.items() if v is not None}}}],
                       disclaimer=loan_engine.DISCLAIMER)
    try:
        c = loan_engine.calculate(slots["loan_type"], slots["principal"], slots["annual_rate_pct"], slots["months"],
                                  include_schedule=False)
    except loan_engine.LoanError as exc:
        return respond(registry, "loan_emi", "gateway", f"I could not calculate that: {exc}.",
                       cards=[{"type": "loan_form", "data": {"href": "/loan"}}], disclaimer=loan_engine.DISCLAIMER)
    s = c["summary"]
    text = (f"For a {c['loan_type']} loan of {inr(s['principal'])} at {c['annual_rate_pct']:g}% for "
            f"{c['tenure_months']} months: EMI {inr(s['emi'])}, total interest {inr(s['total_interest'])}, "
            f"total repayment {inr(s['total_payment'])}. Open the Loan page for the full schedule and prepayment scenarios.")
    return respond(registry, "loan_emi", "gateway", text,
                   cards=[{"type": "loan_summary", "data": {**c, "href": "/loan"}}], disclaimer=loan_engine.DISCLAIMER)


SMALL_TALK_REPLY = (
    "Hi! I can explain banking and investing topics with sources, analyse your spending, check whether a "
    "payment looks safe, show an educational investment allocation, list your upcoming bills, and set up a "
    "payment for you to confirm. Try: \"What is KYC?\" or \"How can I save more?\"")
OUT_OF_SCOPE_REPLY = (
    "I can't help with that one. I can answer banking and investing questions with sources, review your "
    "spending, pre-check a payment (\"Is paying 5000 rupees to Ravi safe?\"), show an educational allocation, "
    "or list your upcoming bills.")


FOREIGN_MARKET_REPLY = (
    "I can't recommend individual US stocks. My investing tools only cover Indian mutual funds, so I'd rather "
    "not show you an Indian allocation as if it answered a US-stock question. For overseas investing, look at "
    "the stock's or ETF's factsheet and your broker's rules; Indian residents also face RBI limits (LRS) and "
    "tax rules on foreign holdings. I can explain how diversification, volatility and risk bands work, or show "
    "your educational allocation for your saved risk band.")


# ---------------------------------------------------------------- entry point
async def run_intent(registry: Registry, store: Store, message: str, history: list, token: str | None,
                     result: IntentResult) -> dict:
    """Run ONE already-classified message through the matching module handler (shared by /chat and the agent)."""
    intent = result.intent
    try:
        if intent == "small_talk":
            return respond(registry, "small_talk", "gateway", SMALL_TALK_REPLY)
        if intent in ("investment_reco", "out_of_scope", "knowledge_qa", "stock_screen") and mentions_foreign_market(message):
            return respond(registry, "out_of_scope", "gateway", FOREIGN_MARKET_REPLY)
        if intent in ("out_of_scope",) or result.confidence < 0.6:
            return await _with_second_opinion(registry, store, message, history, token, result)
        return await _dispatch(registry, store, intent, message, history, token, result)
    except ModuleOffline as exc:
        return offline_response(registry, intent, exc)
    except UpstreamError as exc:
        return respond(registry, intent, exc.module,
                       f"The {_label(exc.module)} module could not complete that (HTTP {exc.status}: {exc.message}). "
                       "Nothing was changed.")


async def handle_chat(message: str, history: list | None, user_token: str | None, *,
                      registry: Registry | None = None, store: Store | None = None) -> dict:
    if registry is None or store is None:
        d_reg, d_store = get_defaults()
        registry, store = registry or d_reg, store or d_store
    history = (history or [])[-config.MAX_HISTORY_TURNS:]
    message = (message or "").strip()[:config.MAX_MESSAGE_CHARS]
    return await run_intent(registry, store, message, history, user_token, route(message))


async def _dispatch(registry, store, intent, message, history, token, result, prefetched=None):
    if intent == "knowledge_qa":
        return await _knowledge(registry, intent, message, history, prefetched)
    if intent == "budget_help":
        return await _budget(registry, token, store)
    if intent == "fraud_check":
        return await _fraud(registry, token, result)
    if intent == "investment_reco":
        return await _investment(registry, store, token)
    if intent == "payments":
        return await _payments(registry, token, message, result)
    if intent == "reminders":
        return await _reminders(registry, token)
    if intent == "loan_emi":
        return await _loan(registry, message)
    if intent == "my_money":
        return await _my_money(registry, store, token, message)
    if intent == "stock_screen":
        return await _stock_screen(registry, store, token, message)
    if intent == "savings_plan":
        return await _savings_plan(registry, store, token, message)
    return respond(registry, "out_of_scope", "gateway", OUT_OF_SCOPE_REPLY)


async def _with_second_opinion(registry, store, message, history, token, result):
    """Rules found nothing (or only a weak topic hint): ask Phase 4 /ask once, if it is online."""
    try:
        reply = await registry.assistant.request("POST", "/ask", json_body={"question": message, "history": []},
                                                 retries=0)
    except ModuleOffline:
        out = respond(registry, "out_of_scope", "gateway", OUT_OF_SCOPE_REPLY)
        out["second_opinion"] = "unavailable (knowledge module offline)"
        return out
    data = reply.data if reply.ok and isinstance(reply.data, dict) else None
    if data is None:
        return respond(registry, "out_of_scope", "gateway", OUT_OF_SCOPE_REPLY, second_opinion="unavailable")
    mapped = normalise_rag_intent(data.get("intent"))
    if mapped and mapped not in ("knowledge_qa", "small_talk", "out_of_scope"):
        out = await _dispatch(registry, store, mapped, message, history, token, IntentResult(mapped, 0.5, "rag_second_opinion"))
        out["second_opinion"] = f"phase4 intent={data.get('intent')}"
        return out
    if data.get("outcome") == "answered" and data.get("citations"):
        out = await _knowledge(registry, "knowledge_qa", message, history, prefetched=data)
        out["second_opinion"] = f"phase4 answered (intent={data.get('intent')})"
        return out
    return respond(registry, "out_of_scope", "gateway", OUT_OF_SCOPE_REPLY,
                   second_opinion=f"phase4 outcome={data.get('outcome')}")
