"""Applies three routing fixes IN PLACE to the current files (does not replace them), safe to re-run.
Run from the project root:  python patch_routing.py
  1. US/overseas stock questions -> clear refusal (no Indian allocation)   [intent.py, orchestrator.py]
  2. advice requests ("suggest a good savings plan ... my income") are not money lookups   [moneyq.py]
  3. savings-product questions (savings plan / FD / RD / liquid fund / tenure / liquidity) -> knowledge_qa  [intent.py]
"""
import pathlib, sys

ROOT = pathlib.Path("src/phase6")
problems = []


def patch(name, marker, old, new, count_ok=1):
    p = ROOT / name
    s = p.read_text(encoding="utf-8")
    if marker in s:
        print(f"  already applied: {name} ({marker})")
        return
    if s.count(old) != 1:
        problems.append(f"{name}: anchor for '{marker}' not found exactly once")
        return
    p.write_text(s.replace(old, new, 1), encoding="utf-8")
    print(f"  patched: {name} ({marker})")


# ---- intent.py
patch("intent.py", "_FOREIGN_MARKET = ", "INTENTS = (", '''# Questions about overseas markets/stocks. The investments module only knows Indian mutual funds.
_FOREIGN_MARKET = re.compile(
    r"\\b(?:us|u\\.s\\.|usa|american|wall street|nyse|nasdaq|dow jones|s&p ?500|s and p 500|"
    r"apple|tesla|nvidia|microsoft|amazon|google|alphabet|meta)\\b.*\\b(?:stocks?|shares?|equit(?:y|ies)|etfs?)\\b"
    r"|\\b(?:stocks?|shares?|etfs?)\\b.*\\b(?:in the us|in america|on nasdaq|on nyse|on wall street)\\b"
    r"|\\bus (?:stocks?|shares|equities|etfs?|market)\\b|\\bamerican (?:stocks?|shares|market)\\b")


def mentions_foreign_market(message: str) -> bool:
    return bool(_FOREIGN_MARKET.search(message.lower()))


_SAVINGS_PRODUCT = re.compile(
    r"\\b(?:savings? (?:plan|plans|scheme|schemes|account|option|options)|fixed deposits?|recurring deposits?|"
    r"term deposits?|liquid funds?|high interest|interest rate|tenure|liquidity)\\b")


INTENTS = (''')
patch("intent.py", "savings_product_rule", "    for i, rule in enumerate(_INVEST_RULES):\n",
      '''    # product-type savings questions are answered from the documents, not from the user's own transactions.
    if _SAVINGS_PRODUCT.search(t):
        return IntentResult("knowledge_qa", 0.8, "savings_product_rule")

    for i, rule in enumerate(_INVEST_RULES):
''')

# ---- orchestrator.py
s = (ROOT / "orchestrator.py").read_text(encoding="utf-8")
if "mentions_foreign_market" not in s.split("def ")[0]:
    patch("orchestrator.py", "mentions_foreign_market, normalise_rag_intent",
          "from .intent import IntentResult, extract_amount, normalise_rag_intent, route",
          "from .intent import IntentResult, extract_amount, mentions_foreign_market, normalise_rag_intent, route")
patch("orchestrator.py", "FOREIGN_MARKET_REPLY = ", "# ---------------------------------------------------------------- entry point\nasync def run_intent",
      '''FOREIGN_MARKET_REPLY = (
    "I can't recommend individual US stocks. My investing tools only cover Indian mutual funds, so I'd rather "
    "not show you an Indian allocation as if it answered a US-stock question. For overseas investing, look at "
    "the stock's or ETF's factsheet and your broker's rules; Indian residents also face RBI limits (LRS) and "
    "tax rules on foreign holdings. I can explain how diversification, volatility and risk bands work, or show "
    "your educational allocation for your saved risk band.")


# ---------------------------------------------------------------- entry point
async def run_intent''')
patch("orchestrator.py", "if intent in (\"investment_reco\", \"out_of_scope\", \"knowledge_qa\") and mentions_foreign_market",
      '        if intent in ("out_of_scope",) or result.confidence < 0.6:\n',
      '''        if intent in ("investment_reco", "out_of_scope", "knowledge_qa") and mentions_foreign_market(message):
            return respond(registry, "out_of_scope", "gateway", FOREIGN_MARKET_REPLY)
        if intent in ("out_of_scope",) or result.confidence < 0.6:
''')

# ---- moneyq.py
patch("moneyq.py", "_ADVICE = ", "def looks_like_money_question(q: str) -> bool:\n",
      '''# Asking for advice/products is not a lookup of recorded figures.
_ADVICE = re.compile(r"\\b(?:suggest\\w*|recommend\\w*|advis\\w*|advice|should i|plan|plans|scheme|schemes|best|good|better|"
                     r"tenure|liquidity|interest rate|high interest|invest\\w*|which)\\b")


def looks_like_money_question(q: str) -> bool:
''')
patch("moneyq.py", "_ADVICE.search(q)", "    if _EVALUATIVE.search(q):\n        return False\n    kind = classify(q)",
      "    if _EVALUATIVE.search(q) or _ADVICE.search(q):\n        return False\n    kind = classify(q)")

if problems:
    print("\nSOME PATCHES COULD NOT BE APPLIED (file differs from what I expected):")
    for x in problems:
        print("  -", x)
    sys.exit(1)
print("\nDone. Now run: python -m pytest -q")
