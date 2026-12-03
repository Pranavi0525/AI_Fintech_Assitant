"""Chat router evaluation (offline: no server, no login, no LLM). Run from the project root:
    python scripts\\eval_router.py
Two sets are scored SEPARATELY:
  * TUNED set  = the TEST_UTTERANCES already inside src/phase6/intent.py. The rules were written while looking at these,
                 so this number is optimistic. Report it as 'regression set'.
  * NEW set    = the prompts below, written without running the router. The expected intent is what a user SHOULD get
                 (my intended label, not copied from router output). A miss means a router bug OR a wrong label;
                 look at every miss before deciding which.
Writes reports\\router_eval.json (date, counts, every miss). Exit code 1 if any prompt in the NEW set fails."""
import json, os, sys, datetime
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.phase6.intent import route, TEST_UTTERANCES  # noqa: E402

NEW_SET = [
    # stock screen vs stock knowledge / tips
    ("screen stocks for a moderate investor", "stock_screen"),
    ("screen stocks for a conservative investor", "stock_screen"),
    ("suggest some stable stocks for me", "stock_screen"),
    ("what is a stock screener", "knowledge_qa"),
    ("will this stock double next month", "knowledge_qa"),
    ("best stocks to buy today", "knowledge_qa"),
    # payments and fraud (chat never moves money; routing only)
    ("send 500 to Ravi", "payments"),
    ("pay 2000 rupees to Rahul", "payments"),
    ("Is paying 90000 rupees to Offshore Demo Ltd safe?", "fraud_check"),
    # the user's own records
    ("how much did I spend on groceries last month", "my_money"),
    ("what did I spend in November", "my_money"),
    # personalised savings plan vs product knowledge
    ("suggest me a savings plan", "savings_plan"),
    ("plan my savings", "savings_plan"),
    ("how much can I save every month", "savings_plan"),
    ("what is a recurring deposit", "knowledge_qa"),
    # knowledge base
    ("What is KYC?", "knowledge_qa"),
    ("what is a mutual fund", "knowledge_qa"),
    ("what is the difference between NEFT and RTGS", "knowledge_qa"),
    ("how does UPI work", "knowledge_qa"),
    # loans, budget, reminders, investing
    ("calculate EMI for a 5 lakh loan at 10% for 3 years", "loan_emi"),
    ("How can I save more?", "budget_help"),
    ("am I overspending", "budget_help"),
    ("show my upcoming bill reminders", "reminders"),
    ("Which fund should I invest in?", "investment_reco"),
    ("how should I invest 10000 a month", "investment_reco"),
    # chit-chat and out of scope
    ("hello", "small_talk"),
    ("thank you", "small_talk"),
    ("what is the weather in Mumbai", "out_of_scope"),
    ("write me a poem about monsoon", "out_of_scope"),
    ("who won the cricket match yesterday", "out_of_scope"),
]

def score(rows):
    hits, misses, per = 0, [], defaultdict(lambda: [0, 0])
    for text, expected in rows:
        got = route(text).intent
        per[expected][1] += 1
        if got == expected:
            hits += 1
            per[expected][0] += 1
        else:
            misses.append({"prompt": text, "expected": expected, "got": got})
    return hits, misses, per

def show(title, rows):
    hits, misses, per = score(rows)
    n = len(rows)
    print(f"\n== {title}: {hits}/{n} = {100.0 * hits / n:.1f}%")
    for k in sorted(per):
        print(f"   {k:16} {per[k][0]}/{per[k][1]}")
    for m in misses:
        print(f"   MISS {m['prompt']!r}: expected {m['expected']}, got {m['got']}")
    return hits, n, misses

th, tn, tm = show("TUNED regression set (rules were written against this: optimistic)", TEST_UTTERANCES)
nh, nn, nm = show("NEW set (not used to write the rules)", NEW_SET)

os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
out = {"date": datetime.date.today().isoformat(),
       "tuned": {"hits": th, "total": tn, "misses": tm},
       "new": {"hits": nh, "total": nn, "misses": nm}}
with open(os.path.join(ROOT, "reports", "router_eval.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, indent=2)
print("\nwrote reports\\router_eval.json")
sys.exit(1 if nm else 0)
