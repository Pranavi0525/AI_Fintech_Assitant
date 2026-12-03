"""Idempotent patch: short personal savings asks ("plan my savings", "how much can I save every month") go to the
savings planner instead of falling through to out_of_scope. Run from the project root:  python patch_savings_route.py
Skips and reports if the expected text is missing. Also adds tests\\test_savings_routing.py (new file)."""
import os

ROOT = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(ROOT, "src", "phase6", "intent.py")
if not os.path.exists(PATH):
    raise SystemExit("SKIPPED: src\\phase6\\intent.py not found")
with open(PATH, encoding="utf-8", newline="") as f:
    raw = f.read()
nl = "\r\n" if "\r\n" in raw else "\n"
t = raw.replace("\r\n", "\n")

DEFS = '''# short personal savings asks: "plan my savings", "how much can I save every month"
_PLAN_SHORT = re.compile(r"\\bplan (?:my|our) (?:savings?|money|surplus)\\b|\\bhow much (?:can|could|should|do) i (?:save|put aside|set aside)\\b")
# long-horizon goals ("save for retirement", "in 5 years") belong to the investment planner, not this rule
_PLAN_LONG_GOAL = re.compile(r"\\b(?:retire\\w*|lakhs?|lacs?|crores?|years?|yrs?)\\b")


'''
RULE = '''    # short personal savings asks -> the planner, from the user's own records
    if not knowledge_start and _PLAN_SHORT.search(t) and not _PLAN_LONG_GOAL.search(t):
        return IntentResult("savings_plan", 0.8, "savings_plan_short_rule")

'''
ANCHOR = "    # product-type savings questions"

if "_PLAN_SHORT" in t:
    print("ALREADY DONE savings routing rule")
elif "\ndef route(message: str)" in t and t.count(ANCHOR) == 1:
    t = t.replace("\ndef route(message: str)", "\n" + DEFS + "def route(message: str)", 1)
    t = t.replace(ANCHOR, RULE + ANCHOR, 1)
    new = t.replace("\n", nl)
    with open(PATH, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    print("APPLIED savings routing rule")
else:
    print("SKIPPED savings routing rule: expected text not found in src\\phase6\\intent.py")

TEST = '''"""Short personal savings asks reach the planner; textbook and long-horizon questions do not."""
import pytest
from src.phase6.intent import route


@pytest.mark.parametrize("msg", [
    "plan my savings",
    "how much can I save every month",
    "how much should I save",
])
def test_short_personal_savings_asks_reach_the_planner(msg):
    assert route(msg).intent == "savings_plan"


@pytest.mark.parametrize("msg", [
    "what is a savings plan",
    "how much can I save for retirement",
])
def test_textbook_and_long_horizon_asks_do_not(msg):
    assert route(msg).intent != "savings_plan"


def test_past_tense_question_stays_a_records_question():
    assert route("how much did I save last month").intent == "my_money"
'''
tp = os.path.join(ROOT, "tests", "test_savings_routing.py")
if os.path.exists(tp):
    print("ALREADY DONE tests\\test_savings_routing.py")
else:
    os.makedirs(os.path.dirname(tp), exist_ok=True)
    with open(tp, "w", encoding="utf-8", newline="\n") as f:
        f.write(TEST)
    print("APPLIED tests\\test_savings_routing.py")
