"""Rule-based intent router for the chat box (no ML, fully explainable).

Intents: knowledge_qa, budget_help, fraud_check, investment_reco, payments, reminders,
small_talk, out_of_scope.  Rules are tried in a fixed order (first match wins):
small_talk -> fraud_check -> payments -> reminders -> budget_help -> loan_emi -> investment_reco ->
knowledge_qa -> out_of_scope.

It also extracts the slots needed by fraud_check and payments: an amount (rupees, lakh, crore, k)
and a payee name.  Run `python -m src.phase6.intent` to print the pass rate on the test utterances.

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from . import moneyq

# Questions about overseas markets/stocks. The investments module only knows Indian mutual funds,
# so these must NOT be answered with the Indian allocation.
_FOREIGN_MARKET = re.compile(
    r"\b(?:us|u\.s\.|usa|american|wall street|nyse|nasdaq|dow jones|s&p ?500|s and p 500|"
    r"apple|tesla|nvidia|microsoft|amazon|google|alphabet|meta)\b.*\b(?:stocks?|shares?|equit(?:y|ies)|etfs?)\b"
    r"|\b(?:stocks?|shares?|etfs?)\b.*\b(?:in the us|in america|on nasdaq|on nyse|on wall street)\b"
    r"|\bus (?:stocks?|shares|equities|etfs?|market)\b|\bamerican (?:stocks?|shares|market)\b")


_SAVINGS_PRODUCT = re.compile(
    r"\b(?:savings? (?:plan|plans|scheme|schemes|account|option|options)|fixed deposits?|recurring deposits?|"
    r"term deposits?|liquid funds?|high interest|interest rate|tenure|liquidity)\b")


# "suggest me a savings plan / where should I park my surplus" about the user's OWN money -> the personalised planner.
# A product word AND an ask AND a pointer to their own situation are all required, so textbook questions
# ("what is a liquid fund", "what is the interest rate on an FD") still go to the documents.
_PLAN_PRODUCT = re.compile(
    r"\b(?:savings? (?:plan|plans|scheme|schemes|option|options|product|products)|fixed deposits?|recurring deposits?|rd|"
    r"term deposits?|liquid funds?|high interest|emergency fund|park\w*|surplus|tenure|liquidity)\b")
_PLAN_ASK = re.compile(
    r"\b(?:suggest\w*|recommend\w*|advise|advice|plan|help me|best|good|where (?:should|can|do) i|what should i|"
    r"which|right for|suit\w*|ideas?|options?)\b")
_PLAN_OWN = re.compile(r"\b(?:my|i|i'm|im|i've|me|mine|income|salary|surplus|earn\w*|afford)\b")
_PLAN_STRONG_OWN = re.compile(r"\b(?:my|income|salary|surplus|earn\w*|afford|i can save|i save)\b")

# "which stocks suit me" style questions -> the educational screen; tip/timing questions stay refused (RAG advice redirect)
_STOCK_WORDS = re.compile(r"\b(?:stocks?|shares|equities)\b")
_STOCK_ASK = re.compile(r"\b(?:suggest\w*|recommend\w*|best|good|pick|which|suit\w*|right for|my profile|my risk|safe|stable|"
                        r"low[- ]risk|should i (?:buy|invest)|worth)\b")
_STOCK_TIMING = re.compile(r"\b(?:this week|today|tomorrow|right now|intraday|target|tips?|multibagger|double|guarantee\w*|"
                           r"quick|short[- ]term trade|next year|next month)\b")


def mentions_foreign_market(message: str) -> bool:
    return bool(_FOREIGN_MARKET.search(message.lower()))


INTENTS = ("knowledge_qa", "budget_help", "fraud_check", "investment_reco", "payments",
           "reminders", "loan_emi", "my_money", "stock_screen", "savings_plan", "small_talk", "out_of_scope")


@dataclass
class IntentResult:
    intent: str
    confidence: float
    rule: str
    amount: Decimal | None = None
    payee: str | None = None


# ---------------------------------------------------------------- text helpers
def normalise(message: str) -> str:
    t = (message or "").lower().replace("\u2019", "'")
    return re.sub(r"\s+", " ", t).strip()


def _words_only(t: str) -> str:
    return re.sub(r"[^\w\s']", " ", t).strip()


# ---------------------------------------------------------------- slot extraction
_NUM = r"(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_UNIT = r"(lakhs?|lacs?|crores?|thousand|k)\b"
_MULT = {"lakh": 100_000, "lac": 100_000, "crore": 10_000_000, "thousand": 1_000, "k": 1_000}
_CUR_PRE = r"(?:₹|\brs\.?|\binr\b|\brupees?\b)\s*"
_CUR_POST = r"\s*(?:rupees?\b|\brs\b\.?|\binr\b|₹|/-)"

_AMOUNT_PATTERNS = [
    re.compile(_CUR_PRE + _NUM + r"(?:\s*" + _UNIT + r")?", re.I),
    re.compile(_NUM + r"(?:\s*" + _UNIT + r")?" + _CUR_POST, re.I),
    re.compile(_NUM + r"\s*" + _UNIT, re.I),
    re.compile(r"(?<![\w.,])" + _NUM + r"(?![\w,]|\.\d)", re.I),
]


def _to_decimal(num: str, unit: str | None) -> Decimal | None:
    try:
        value = Decimal(num.replace(",", ""))
    except InvalidOperation:
        return None
    if unit:
        unit = unit.lower().rstrip("s")
        value *= _MULT.get(unit, 1)
    if value <= 0 or value > Decimal("1000000000"):
        return None
    return value.quantize(Decimal("0.01"))


def extract_amount(message: str) -> Decimal | None:
    for pattern in _AMOUNT_PATTERNS:
        m = pattern.search(message or "")
        if m:
            unit = m.group(2) if m.lastindex and m.lastindex >= 2 else None
            value = _to_decimal(m.group(1), unit)
            if value is not None:
                return value
    return None


_PAYEE_STOP = re.compile(
    r"\s+(?:is|are|was|be|could|would|will|can|should|might|safe|safely|ok|okay|secure|legit|legitimate|genuine|fraud|fraudulent|a scam|"
    r"for|using|via|from|today|now|tomorrow|please|right|or|and then|before|if)\b"
    r"|\s+(?:₹|rs\.?|inr)?\s*\d|[?.!,;]", re.I)
_PAYEE_BAD_START = re.compile(
    r"^(?:(?:pay|paying|send|sending|transfer|transferring|make|do|use|check|be|get|it|this|that|me|my|him|"
    r"her|them|someone|somebody|another|the same|a|an|rs|inr)\b|₹|\d)", re.I)
_PAYEE_PRE_VERB = re.compile(
    r"\b(?:pay|paying|send|sending|transfer|transferring)\s+"
    r"(?!money\b|funds\b|rupees\b|rs\b|inr\b|₹|\d|my\b|the\b|a\b|an\b|to\b)([A-Za-z][^?.!;]{0,60})", re.I)


def _clean_payee(raw: str) -> str | None:
    cut = _PAYEE_STOP.search(raw)
    name = raw[:cut.start()] if cut else raw
    name = re.sub(r"\s+", " ", name).strip(" -'\"")
    if not name or len(name) > 60 or _PAYEE_BAD_START.match(name):
        return None
    if name.lower() in {"me", "my account", "him", "her", "them", "someone", "somebody"}:
        return None
    return name


def extract_payee(message: str) -> str | None:
    text = message or ""
    candidates = []
    for m in re.finditer(r"(?=\bto\s+([^?.!;]+))", text, re.I):  # overlapping: try every "to"
        name = _clean_payee(m.group(1))
        if name:
            candidates.append(name)
    if candidates:
        return candidates[-1]
    m = _PAYEE_PRE_VERB.search(text)
    if m:
        return _clean_payee(m.group(1))
    return None


# ---------------------------------------------------------------- rules
_SMALL_TALK = re.compile(
    r"^(?:hi+|hello+|hey+|hola|namaste|good (?:morning|afternoon|evening|night)|thanks?(?: a lot| you(?: so much)?)?|"
    r"thank you(?: so much)?|ok(?:ay)?|cool|great|nice|bye|goodbye|see you|how are you|who are you|"
    r"what can you do|help|what do you do)(?: (?:there|assistant|bot|claude|buddy|friend))?$")

_KNOWLEDGE_START = re.compile(
    r"^(?:what is|what are|what's|whats|what does|what do|explain|define|describe|tell me about|how does|"
    r"how do|how is|how are|why is|why do|why does|meaning of|difference between|can you explain|compare)\b")
_KNOWLEDGE_ANY = re.compile(
    r"\b(?:stands? for|full form|meaning of|difference between|eligibility|documents? required|"
    r"how (?:to|do i) (?:open|apply|register|link|update))\b")
_KNOWLEDGE_TOPIC = re.compile(
    r"\b(?:kyc|upi|npci|rbi|sebi|amfi|mutual funds?|nav|elss|ppf|nps|aadhaar|demat|credit score|cibil|ifsc|"
    r"neft|rtgs|imps|bbps|npa|inflation|repo rate|e-?mandate|vpa|chargeback)\b")

_SAFETY = re.compile(r"\b(?:safe|safely|secure|legit|legitimate|genuine|fraud|fraudulent|scam|scammy|"
                     r"suspicious|risky|trustworthy)\b")
_PAYWORDS = re.compile(r"\b(?:transaction|transactions|transfer|transferring|payment|payments|paying|pay|"
                       r"send|sending|sent|txn|remit|wire)\b")

_PAYMENT_RULES = [
    re.compile(r"\b(?:pay|paying)\b.*\bbills?\b"),
    re.compile(r"\b(?:send|transfer|wire|remit)\b.*\b(?:money|funds|rupees|rs|inr|₹|\d)"),
    re.compile(r"\b(?:send|transfer)\s+(?:money|funds)\b"),
    re.compile(r"\bmake (?:a )?(?:payment|transfer)\b"),
    re.compile(r"\b(?:pay|send|transfer)\b.*\bto\b"),
    re.compile(r"^(?:pay|send|transfer)\b"),
]

_REMINDER_RULES = [
    re.compile(r"\b(?:upcoming|overdue|due)\b.*\b(?:bills?|payments?|dues?|reminders?|emis?)\b"),
    re.compile(r"\b(?:bills?|payments?|emis?|dues?)\b.*\b(?:due|overdue|upcoming|unpaid)\b"),
    re.compile(r"\breminders?\b|\bremind me\b|\bunpaid\b|\bdue (?:date|this|next|soon|today)\b"),
]

_BUDGET_RULES = [
    re.compile(r"\bsav(?:e|ing|ings)\b.*\b(?:more|money)\b|\bhow (?:can|do|could|should) i save\b"),
    re.compile(r"\bover[- ]?spend|\bspending too|\bspend too much|\bspent too much"),
    re.compile(r"\b(?:my|the) (?:budget|spending|expenses|expenditure)\b|\bbudget (?:check|summary|analysis|status|tips)\b"),
    re.compile(r"\bwhere (?:is|does|did|has) my money\b"),
    re.compile(r"\bspend(?:ing)? (?:by|on|per) \w+|\bhow much (?:did|have) i (?:spend|spent)\b"),
    re.compile(r"\bcut (?:my )?(?:costs|expenses|spending)\b"),
]

_LOAN_WORD = re.compile(r"\b(?:emi|emis|loan|loans|mortgage)\b")
_LOAN_VERB = re.compile(r"\b(?:calculat\w*|compar\w*|prepay\w*|amorti[sz]\w*|schedule|repayment|interest rate)\b")

_INVEST_RULES = [
    re.compile(r"\b(?:which|what)\b.*\b(?:fund|funds|etf|sip|stocks?)\b.*\b(?:buy|invest|choose|pick|select|good|best|suit)\b"),
    re.compile(r"\bhow (?:should|do|can|much should) i invest\b|\bwhere (?:should|can) i invest\b"),
    re.compile(r"\b(?:recommend|suggest|suggestion|advise)\b.*\b(?:fund|funds|invest|investment|portfolio|sip|allocation)\b"),
    re.compile(r"\b(?:fund|funds|portfolio|allocation|sip)\b.*\b(?:recommend|suggest|for me)\b"),
    re.compile(r"\bmy risk (?:profile|band|score|appetite|tolerance)\b|\brisk (?:questionnaire|assessment|quiz)\b|\bassess my risk\b"),
    re.compile(r"\binvest(?:ing)? (?:my|some)\b"),
]

# Plan-style investment phrasing ("suggest a long term investment plan", "plan for retirement").
# Skipped for textbook questions ("what is an investment plan") so those still go to the RAG.
_INVEST_PLAN_RULES = [
    re.compile(r"\b(?:invest|investment|investing|wealth)\s+(?:plan|plans|planning|strategy|advice|options?|ideas?|portfolio)\b"),
    re.compile(r"\b(?:long|medium|short)[- ]?term\b.*\b(?:invest|investment|plan|wealth|sip|goal)"),
    re.compile(r"\b(?:retire|retirement|corpus|wealth creation|financial goals?)\b"),
    re.compile(r"\bsip\s+(?:plan|amount|for)\b|\bplan (?:my|a|an|the)\s+(?:sip|investments?|portfolio)\b"),
    re.compile(r"\b(?:save|invest|accumulate|build|grow)\b.*\b(?:lakh|lakhs|lac|crore|\d{5,})\b.*\b(?:years?|yrs?)\b"),
]


# "screen stocks for a moderate investor": screening words and risk-band words also mean a stock screen request
_STOCK_SCREEN = re.compile(r"\b(?:screen\w*|filter\w*|shortlist\w*)\b|\b(?:conservative|moderate|aggressive|balanced)\s+(?:investor|risk|band|profile)\b")


# short personal savings asks: "plan my savings", "how much can I save every month"
_PLAN_SHORT = re.compile(r"\bplan (?:my|our) (?:savings?|money|surplus)\b|\bhow much (?:can|could|should|do) i (?:save|put aside|set aside)\b")
# long-horizon goals ("save for retirement", "in 5 years") belong to the investment planner, not this rule
_PLAN_LONG_GOAL = re.compile(r"\b(?:retire\w*|lakhs?|lacs?|crores?|years?|yrs?)\b")


def route(message: str) -> IntentResult:
    t = normalise(message)
    if not t:
        return IntentResult("out_of_scope", 0.0, "empty")
    if _SMALL_TALK.match(_words_only(t)):
        return IntentResult("small_talk", 0.95, "small_talk")

    knowledge_start = bool(_KNOWLEDGE_START.match(t))
    has_digit = bool(re.search(r"\d", t))
    amount, payee = extract_amount(message), extract_payee(message)

    if _SAFETY.search(t) and _PAYWORDS.search(t) and (not knowledge_start or has_digit):
        return IntentResult("fraud_check", 0.9, "safety+payment words", amount, payee)

    # exact questions about the user's own recorded money ("how much did I spend on food in October?")
    if not re.match(r"^(?:pay|send|transfer)\b", t) and not (_LOAN_WORD.search(t) and has_digit) \
            and not (knowledge_start and not t.startswith("compare") and not re.search(r"\b(?:my|i)\b", t)) and moneyq.looks_like_money_question(t):
        return IntentResult("my_money", 0.85, "my_money_rule")

    if not knowledge_start:
        for i, rule in enumerate(_PAYMENT_RULES):
            if rule.search(t):
                return IntentResult("payments", 0.9, f"payment_rule_{i}", amount, payee)

    for i, rule in enumerate(_REMINDER_RULES):
        if rule.search(t):
            return IntentResult("reminders", 0.85, f"reminder_rule_{i}")

    for i, rule in enumerate(_BUDGET_RULES):
        if rule.search(t):
            return IntentResult("budget_help", 0.85, f"budget_rule_{i}")

    if _LOAN_WORD.search(t) and (has_digit or _LOAN_VERB.search(t)) \
            and not (knowledge_start and not has_digit and not t.startswith("compare")):
        return IntentResult("loan_emi", 0.85, "loan_rule")

    # "looking at my income, suggest a savings plan ..." -> personalised plan from the user's own records
    if _PLAN_PRODUCT.search(t) and _PLAN_ASK.search(t) and _PLAN_OWN.search(t) \
            and (not knowledge_start or _PLAN_STRONG_OWN.search(t)):
        return IntentResult("savings_plan", 0.85, "savings_plan_rule")

    # short personal savings asks -> the planner, from the user's own records
    if not knowledge_start and _PLAN_SHORT.search(t) and not _PLAN_LONG_GOAL.search(t):
        return IntentResult("savings_plan", 0.8, "savings_plan_short_rule")

    # product-type savings questions (savings plan / FD / RD / liquid fund, interest, tenure, liquidity) are
    # answered from the documents, not from the user's own transactions.
    if _SAVINGS_PRODUCT.search(t):
        return IntentResult("knowledge_qa", 0.8, "savings_product_rule")

    if not knowledge_start and _STOCK_WORDS.search(t) and (_STOCK_ASK.search(t) or _STOCK_TIMING.search(t) or _STOCK_SCREEN.search(t)):
        if _STOCK_TIMING.search(t):
            return IntentResult("knowledge_qa", 0.8, "stock_tip_to_rag")
        return IntentResult("stock_screen", 0.85, "stock_screen_rule")

    for i, rule in enumerate(_INVEST_RULES):
        if rule.search(t):
            return IntentResult("investment_reco", 0.85, f"invest_rule_{i}")
    if not knowledge_start:
        for i, rule in enumerate(_INVEST_PLAN_RULES):
            if rule.search(t):
                return IntentResult("investment_reco", 0.8, f"invest_plan_rule_{i}")

    if knowledge_start or _KNOWLEDGE_ANY.search(t):
        return IntentResult("knowledge_qa", 0.85, "knowledge_phrase")
    if _KNOWLEDGE_TOPIC.search(t):
        return IntentResult("knowledge_qa", 0.6, "knowledge_topic")
    return IntentResult("out_of_scope", 0.2, "no_rule")


# The Phase 4 /ask response has an `intent` field. Only "knowledge_qa" has been observed; the other
# names below are ASSUMED aliases so a second opinion can still be mapped if Phase 4 uses them.
RAG_INTENT_ALIASES = {
    "knowledge_qa": "knowledge_qa", "knowledge": "knowledge_qa", "qa": "knowledge_qa",
    "budget_help": "budget_help", "budget": "budget_help", "expense": "budget_help",
    "fraud_check": "fraud_check", "fraud": "fraud_check",
    "investment_reco": "investment_reco", "investment": "investment_reco", "investments": "investment_reco",
    "payments": "payments", "payment": "payments",
    "reminders": "reminders", "reminder": "reminders",
    "loan_emi": "loan_emi", "loan": "loan_emi",
    "my_money": "my_money",
    "savings_plan": "savings_plan",
}


def normalise_rag_intent(value) -> str | None:
    if not isinstance(value, str):
        return None
    return RAG_INTENT_ALIASES.get(value.strip().lower())


# ---------------------------------------------------------------- 30 test utterances
TEST_UTTERANCES: list[tuple[str, str]] = [
    ("what is KYC", "knowledge_qa"),
    ("how does UPI work", "knowledge_qa"),
    ("explain mutual funds to me", "knowledge_qa"),
    ("what is the difference between SIP and lump sum", "knowledge_qa"),
    ("tell me about NPCI rules", "knowledge_qa"),
    ("how can I save more", "budget_help"),
    ("where am I overspending", "budget_help"),
    ("my budget", "budget_help"),
    ("show my spending by category", "budget_help"),
    ("am I spending too much on food", "budget_help"),
    ("is this transaction safe", "fraud_check"),
    ("Is paying 90000 rupees to Offshore Demo Ltd safe?", "fraud_check"),
    ("is it safe to send Rs 5,000 to Ravi", "fraud_check"),
    ("check if this payment is fraud", "fraud_check"),
    ("could sending 2 lakh to Meera be fraudulent", "fraud_check"),
    ("which fund should I buy", "investment_reco"),
    ("how should I invest my money", "investment_reco"),
    ("my risk profile", "investment_reco"),
    ("recommend mutual funds for me", "investment_reco"),
    ("I want to start a SIP, what do you suggest", "investment_reco"),
    ("pay my bill", "payments"),
    ("send money to Ravi", "payments"),
    ("transfer 500 rupees to Meera", "payments"),
    ("pay the electricity bill", "payments"),
    ("upcoming bills", "reminders"),
    ("any bills due this week", "reminders"),
    ("remind me about overdue payments", "reminders"),
    ("hello", "small_talk"),
    ("thanks!", "small_talk"),
    ("who won the cricket match yesterday", "out_of_scope"),
    ("suggest a long term investment plan", "investment_reco"),
    ("Can you suggest a long term investment plan for me?", "investment_reco"),
    ("I want to plan for retirement", "investment_reco"),
    ("I want to save 50 lakh in 15 years", "investment_reco"),
    ("give me a SIP plan", "investment_reco"),
    ("what is an investment plan", "knowledge_qa"),
    ("explain what retirement planning means", "knowledge_qa"),
    ("If I take a 10 lakh loan at 9% interest for 5 years, what will my EMI be?", "loan_emi"),
    ("calculate EMI for a home loan", "loan_emi"),
    ("compare two loan offers", "loan_emi"),
    ("what is EMI", "knowledge_qa"),
    ("how much did I spend on food in October", "my_money"),
    ("how much did I earn last month", "my_money"),
    ("compare this month with last month", "my_money"),
    ("what are my biggest expenses", "my_money"),
    ("where did my money go in September", "my_money"),
    ("who do I pay the most", "my_money"),
    ("how much did I spend on Swiggy this year", "my_money"),
    ("how much did I save last month", "my_money"),
    ("what is a savings account", "knowledge_qa"),
    ("Looking at the income suggest me a good savings plan that gives high interest and less tenure period with liquidity", "savings_plan"),
    ("where should I park my surplus money", "savings_plan"),
    ("I can save 20000 a month, which is better a recurring deposit or a liquid fund", "savings_plan"),
    ("suggest a good fixed deposit for me based on my income", "savings_plan"),
    ("what is a liquid fund", "knowledge_qa"),
    ("what is the interest rate on a fixed deposit", "knowledge_qa"),
    ("explain the difference between a fixed deposit and a recurring deposit", "knowledge_qa"),
    ("which fixed deposit has the highest interest rate", "knowledge_qa"),
    ("how can I increase my income", "out_of_scope"),
    ("home loan eligibility documents required", "knowledge_qa"),
]


def evaluate(verbose: bool = True) -> float:
    ok = 0
    for text, expected in TEST_UTTERANCES:
        got = route(text).intent
        good = got == expected
        ok += good
        if verbose:
            print(f"  [{'PASS' if good else 'FAIL'}] {text!r:60} expected={expected:16} got={got}")
    rate = 100.0 * ok / len(TEST_UTTERANCES)
    if verbose:
        print(f"\nIntent router pass rate: {ok}/{len(TEST_UTTERANCES)} = {rate:.1f}%")
    return rate


if __name__ == "__main__":
    evaluate()
