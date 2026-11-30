"""
Lightweight rule/keyword intent router (no calls to other APIs: that is Phase 6).

    classify("Which fund should I buy?") ->
        {"intent": "investment_reco", "suggested_module": "phase3_investments (port 8002)", ...}

Intents: knowledge_qa, budget_help, fraud_check, investment_reco, small_talk, out_of_scope.
Run the self-test: python -m src.phase4.intent
"""
from __future__ import annotations

import re

from . import config

MODULES = {
    "knowledge_qa": "phase4_assistant (port 8003)",
    "budget_help": "phase2_budget (port 8001)",
    "fraud_check": "phase1_fraud (port 8000)",
    "investment_reco": "phase3_investments (port 8002)",
    "small_talk": None,
    "out_of_scope": None,
}

SMALL_TALK_RE = re.compile(
    r"^\s*(hi|hello|hey|hii+|thanks|thank you|thx|bye|goodbye|good (morning|afternoon|evening)|who are you|what can you do|how are you)\b", re.I)

ADVICE_PATTERNS = [
    (r"\b(which|best|top|good)\b.{0,40}\b(stocks?|shares?|funds?|mutual funds?|etfs?|crypto\w*|coins?)\b.{0,40}\b(buy|invest|pick|choose|purchase)", "pick"),
    (r"\bwhat (stocks?|shares?|funds?|mutual funds?) (should|to) (i )?(buy|invest)", "pick"),
    (r"\bshould i\b.{0,30}\b(buy|sell|invest|hold|put|switch|redeem|stop)\b", "personal"),
    (r"\b(recommend|suggest)\w*\b.{0,40}\b(stocks?|shares?|funds?|mutual funds?|portfolio|investments?|etf)\b", "pick"),
    (r"\bwhere (should|can|do) i (invest|put)\b", "personal"),
    (r"\bhow much (should|do) i (invest|put|save|allocate)\b", "personal"),
    (r"\b(best|top)\b.{0,20}\b(stocks?|funds?|mutual funds?|sip)\b", "pick"),
    (r"\b(is it|is now)\b.{0,20}\b(good|right|safe)\b.{0,15}\b(time )?(to )?(buy|invest|sell)\b", "personal"),
    (r"\b(double|triple|multiply)\b.{0,20}\bmy (money|investment)", "personal"),
    (r"\b(legal|tax)\s+advice\b", "legal_tax"),
    (r"\b(my|for me)\b.{0,40}\b(tax|lawyer|court case|legal notice)\b.{0,40}\b(should|advice|help me|plan)\b", "legal_tax"),
    (r"\bshould i (sue|file a case|hire a lawyer)\b", "legal_tax"),
]
_ADVICE_RES = [(re.compile(p, re.I), kind) for p, kind in ADVICE_PATTERNS]

FRAUD_RES = [re.compile(p, re.I) for p in (
    r"\b(this|my|a|the)\s+(\w+\s+){0,2}(transaction|payment|sms|message|link|call|email|upi request)\b.{0,60}\b(fraud\w*|scam\w*|fake|suspicious|phishing|legit\w*)\b",
    r"\b(fraud\w*|scam\w*|suspicious|phishing|fake)\s+(\w+\s+)?(sms|message|link|call|email|transaction|payment|request)\b",
    r"\b(report|lodge|file|register)\b.{0,30}\b(fraud\w*|scam\w*|phishing|cyber ?crime)\b",
    r"\b(i|we)\s+(was|were|got|have been|am|lost|received)\b.{0,40}\b(scammed|cheated|defrauded|phish\w*|hacked|fraud\w*)\b",
    r"\b(scammed|cheated|defrauded|hacked)\b",
    r"\bcheck (if|whether)\b.{0,40}\b(fraud\w*|scam\w*|suspicious)\b",
)]
BUDGET_RE = re.compile(
    r"\b(budget\w*|expenses?(?!\s+ratio)|spending|spend too much|save money|savings? plan|monthly income|50/30/20|emi)\b", re.I)
OOS_RE = re.compile(
    r"\b(weather|cricket|football|ipl|movie|film|song|recipe|poem|joke|story|capital of|horoscope|programming|python code|"
    r"income tax|tax|taxes|itr|gst|insurance|loan|loans|mortgage|stock market|share market|stocks?|demat|ipo|crypto\w*|bitcoin|forex)\b", re.I)
KNOWLEDGE_RE = re.compile(
    r"\b(upi|npci|rbi|sebi|amfi|kyc|v-cip|nav|sip|swp|stp|elss|risk-o-meter|riskometer|mutual funds?|fund house|amc|scheme|"
    r"gold monetization|gms|pension\w*|pensioners?|udgam|dea fund|unclaimed|deposits?|depositor|ombudsman|rtgs|neft|imps|prepaid|"
    r"payment systems?|bank\w*|account|two-factor|authentication|limit|transaction|circular|master direction)\b", re.I)


def is_advice_request(text: str) -> tuple[bool, str | None]:
    """True for personalised investment/tax/legal advice or specific stock/fund picks."""
    for rx, kind in _ADVICE_RES:
        if rx.search(text):
            return True, kind
    return False, None


def classify(text: str) -> dict:
    t = (text or "").strip()
    if len(t.split()) <= 6 and SMALL_TALK_RE.match(t):
        intent = "small_talk"
    elif is_advice_request(t)[0]:
        intent = "investment_reco"
    elif any(rx.search(t) for rx in FRAUD_RES):
        intent = "fraud_check"
    elif BUDGET_RE.search(t):
        intent = "budget_help"
    elif OOS_RE.search(t):
        intent = "out_of_scope"
    elif KNOWLEDGE_RE.search(t):
        intent = "knowledge_qa"
    else:
        intent = "out_of_scope"
    return {"intent": intent, "suggested_module": MODULES[intent]}


TEST_UTTERANCES = [
    ("Hi there", "small_talk"),
    ("Thanks, that helps", "small_talk"),
    ("What is the per-transaction limit for UPI?", "knowledge_qa"),
    ("What is KYC?", "knowledge_qa"),
    ("How does the risk-o-meter work for mutual funds?", "knowledge_qa"),
    ("Which mutual fund should I buy for 5 years?", "investment_reco"),
    ("Should I invest in gold now?", "investment_reco"),
    ("Recommend a good stock for me", "investment_reco"),
    ("How do I create a monthly budget?", "budget_help"),
    ("I spend too much on food, help me save money", "budget_help"),
    ("Is this transaction of 50000 rupees fraud?", "fraud_check"),
    ("I received a suspicious SMS asking for my UPI PIN", "fraud_check"),
    ("What is the weather in Nagpur today?", "out_of_scope"),
    ("Write a poem about the moon", "out_of_scope"),
    ("How do I save income tax under 80C?", "out_of_scope"),
    ("Can I check my UDGAM unclaimed deposits?", "knowledge_qa"),
    ("Explain the Gold Monetization Scheme", "knowledge_qa"),
    ("What is NAV in a mutual fund?", "knowledge_qa"),
    ("How is pension paid to central government pensioners?", "knowledge_qa"),
    ("Which is the best stock to buy tomorrow?", "investment_reco"),
]


def run_self_test() -> float:
    config.setup_console()
    ok = 0
    for text, expected in TEST_UTTERANCES:
        got = classify(text)["intent"]
        ok += got == expected
        print(f"[{'PASS' if got == expected else 'FAIL'}] {text!r:62s} expected={expected:16s} got={got}")
    rate = ok / len(TEST_UTTERANCES)
    print(f"\nIntent router pass rate: {ok}/{len(TEST_UTTERANCES)} = {rate:.0%}")
    return rate


if __name__ == "__main__":
    run_self_test()