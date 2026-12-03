"""Idempotent patch: (1) route 'screen stocks for a moderate investor' to the stock screener,
(2) ML_WEIGHT 0.35 -> 0.10, (3) call the ML estimate 'experimental' in chat text, (4) regression tests.
Run from the project root:  python patch_stock_route.py
Each step edits only the text it expects; if that text is missing it SKIPS and says so. Safe to run twice."""
import os, re, sys

ROOT = os.path.dirname(os.path.abspath(__file__))

def read(p):
    with open(os.path.join(ROOT, p), encoding="utf-8", newline="") as f:
        raw = f.read()
    return raw.replace("\r\n", "\n"), ("\r\n" if "\r\n" in raw else "\n")

def write(p, text, nl):
    with open(os.path.join(ROOT, p), "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\n", nl))

def step(name, path, fn):
    if not os.path.exists(os.path.join(ROOT, path)):
        print(f"SKIPPED {name}: {path} not found"); return
    text, nl = read(path)
    new, status = fn(text)
    if status == "applied":
        write(path, new, nl); print(f"APPLIED {name}")
    elif status == "done":
        print(f"ALREADY DONE {name}")
    else:
        print(f"SKIPPED {name}: expected text not found in {path}")

# 1. router ---------------------------------------------------------------------------------
NEW_RE = '''# "screen stocks for a moderate investor": screening words and risk-band words also mean a stock screen request
_STOCK_SCREEN = re.compile(r"\\b(?:screen\\w*|filter\\w*|shortlist\\w*)\\b|\\b(?:conservative|moderate|aggressive|balanced)\\s+(?:investor|risk|band|profile)\\b")


'''
OLD_RULE = "if not knowledge_start and _STOCK_WORDS.search(t) and (_STOCK_ASK.search(t) or _STOCK_TIMING.search(t)):"
NEW_RULE = "if not knowledge_start and _STOCK_WORDS.search(t) and (_STOCK_ASK.search(t) or _STOCK_TIMING.search(t) or _STOCK_SCREEN.search(t)):"

def route_fix(t):
    if "_STOCK_SCREEN" in t:
        return t, "done"
    if OLD_RULE not in t or "\ndef route(message: str)" not in t:
        return t, "missing"
    t = t.replace("\ndef route(message: str)", "\n" + NEW_RE + "def route(message: str)", 1)
    return t.replace(OLD_RULE, NEW_RULE, 1), "applied"

# 2. ML weight --------------------------------------------------------------------------------
def weight_fix(t):
    if re.search(r"^ML_WEIGHT = 0\.10\b", t, re.M):
        return t, "done"
    new, n = re.subn(r"^ML_WEIGHT = 0\.35[^\n]*",
                     "ML_WEIGHT = 0.10     # share of the final score from the ML resilience estimate (rules keep 90%); "
                     "experimental: walk-forward AUC was only 0.541", t, count=1, flags=re.M)
    return (new, "applied") if n else (t, "missing")

# 3. wording ----------------------------------------------------------------------------------
def wording_fix(t):
    if "an experimental trained model's resilience estimate" in t:
        return t, "done"
    old = "The order also uses a trained model's resilience estimate"
    if old not in t:
        return t, "missing"
    return t.replace(old, "The order also uses an experimental trained model's resilience estimate (low weight, rules stay in charge)", 1), "applied"

step("stock screen routing rule", os.path.join("src", "phase6", "intent.py"), route_fix)
step("ML_WEIGHT 0.35 -> 0.10", os.path.join("src", "phase3", "stock_screen.py"), weight_fix)
step("'experimental' wording in chat text", os.path.join("src", "phase6", "orchestrator.py"), wording_fix)

# 4. tests (new file, never overwrites) -------------------------------------------------------
TEST = '''"""Router regression: stock-screen wording goes to the screener, textbook questions still go to the RAG."""
import pytest
from src.phase6.intent import route
from src.phase3 import stock_screen


def _intent(msg):
    r = route(msg)
    try:
        return r.intent
    except AttributeError:
        return r[0]


@pytest.mark.parametrize("msg", [
    "screen stocks for a moderate investor",
    "screen stocks for a conservative investor",
    "stocks for an aggressive investor",
    "shortlist some stocks for a balanced profile",
])
def test_screen_wording_reaches_the_stock_screener(msg):
    assert _intent(msg) == "stock_screen"


@pytest.mark.parametrize("msg", [
    "what is a stock",
    "what is a stock screener",
    "what is a liquid fund",
])
def test_textbook_questions_do_not_reach_the_stock_screener(msg):
    assert _intent(msg) != "stock_screen"


def test_ml_weight_is_low_because_the_real_result_was_weak():
    assert stock_screen.ML_WEIGHT <= 0.10
'''
tp = os.path.join(ROOT, "tests", "test_stock_routing.py")
if os.path.exists(tp):
    print("ALREADY DONE tests\\test_stock_routing.py")
else:
    os.makedirs(os.path.dirname(tp), exist_ok=True)
    with open(tp, "w", encoding="utf-8", newline="\n") as f:
        f.write(TEST)
    print("APPLIED tests\\test_stock_routing.py")
