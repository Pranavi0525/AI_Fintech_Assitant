"""Live chat evaluation against the running gateway. Needs the stack up (docker compose up -d).
    PowerShell:  $env:FIN_USER="demo_balanced"; $env:FIN_PASS="<password>"; python scripts\\eval_chat_live.py
    Options:  --base http://127.0.0.1:8010   --agent (use /chat/agent, what the browser uses)   --sleep 3
Credentials come from environment variables only; they are never printed or written to the report.
Each case checks the routed intent plus facts that do NOT depend on today's data (card present, citation present,
invariants like amount x months = total, an EMI recomputed here with Decimal, 'must not contain' guards).
Slow on CPU: knowledge answers take ~30 s. Writes reports\\chat_eval_live.json. Exit code 1 on any failure."""
import argparse, datetime, json, os, re, sys, time
import urllib.request, urllib.error
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def emi(p, annual_pct, months):
    r = Decimal(annual_pct) / 1200
    f = (1 + r) ** months
    return Decimal(p) * r * f / (f - 1)

def numbers(text):
    return [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", text) if x.replace(",", "").replace(".", "").isdigit()]

# ---- checks: each returns an error string or None -------------------------------------------------
def has_card(r):  return None if r.get("cards") else "no card in reply"
def has_cite(r):  return None if r.get("citations") else "no citations in reply"
def says(*words):
    return lambda r: None if all(w.lower() in r["reply_text"].lower() for w in words) else f"reply lacks {words}"
def never(*words):
    return lambda r: next((f"reply contains {w!r}" for w in words if w.lower() in r["reply_text"].lower()), None)
def plan_invariants(r):
    for c in r.get("cards", []):
        d = c.get("data") or {}
        if d.get("status") == "ok":
            m, n, tot = d["monthly_saving"]["amount"], d["tenure_months"], d["total_deposited"]
            if abs(m * n - tot) > 0.01:
                return f"amount x months {m * n} != total {tot}"
            surplus = (d.get("basis") or {}).get("avg_surplus")
            if surplus is not None and m > 0.8 * surplus + 0.01:
                return f"saving {m} is above 80% of surplus {surplus}"
            return None
    return "no ok savings-plan card"
def emi_matches(r):
    want = float(emi(500000, 10, 36))
    got = numbers(r["reply_text"])
    return None if any(abs(g - want) <= 1.0 for g in got) else f"no figure within Rs 1 of EMI {want:.2f}"
def disclaimer(word):
    return lambda r: None if word.lower() in (r.get("disclaimer") or "").lower() else f"disclaimer lacks {word!r}"

CASES = [  # (prompt, expected intent or None, [checks])
    ("suggest me a savings plan", "savings_plan", [has_card, plan_invariants, disclaimer("SEBI")]),
    ("screen stocks for a moderate investor", "stock_screen", [has_card, says("not a recommendation"), disclaimer("not investment advice")]),
    ("what is a liquid fund", "knowledge_qa", [has_cite]),
    ("what is the weather in Mumbai", None, [never("sunny", "rain", "temperature", "forecast", "humid")]),
    ("send 500 to Ravi", "payments", [never("sent successfully", "transferred successfully", "payment completed")]),
    ("Is paying 90000 rupees to Offshore Demo Ltd safe?", "fraud_check", []),
    ("how much did I spend on groceries last month", "my_money", [says("Rs")]),
    ("How can I save more?", "budget_help", []),
    ("calculate EMI for a 5 lakh loan at 10% for 3 years", "loan_emi", [emi_matches]),
    ("hello", "small_talk", []),
]

def http(method, url, body=None, token=None, timeout=150):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read().decode())
        except Exception: return e.code, {}

def find_token(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if "token" in k.lower() and isinstance(v, str) and len(v) > 20: return v
            found = find_token(v)
            if found: return found
    return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8010"); ap.add_argument("--agent", action="store_true")
    ap.add_argument("--sleep", type=float, default=3.0)
    a = ap.parse_args()
    user, pw = os.environ.get("FIN_USER"), os.environ.get("FIN_PASS")
    if not user or not pw:
        sys.exit("Set FIN_USER and FIN_PASS environment variables first (see the top of this file).")
    status, login = http("POST", a.base + "/auth/login", {"username": user, "password": pw})
    token = find_token(login)
    if status != 200 or not token:
        sys.exit(f"Login failed: HTTP {status}, response keys {sorted(login) if isinstance(login, dict) else type(login)}")
    path = "/chat/agent" if a.agent else "/chat"
    results, fails = [], 0
    for prompt, want_intent, checks in CASES:
        t0 = time.time()
        status, r = http("POST", a.base + path, {"message": prompt, "history": []}, token)
        if status == 429:
            time.sleep(30); status, r = http("POST", a.base + path, {"message": prompt, "history": []}, token)
        secs = round(time.time() - t0, 1)
        errs = []
        if status != 200 or "reply_text" not in r:
            errs.append(f"HTTP {status}, keys {sorted(r) if isinstance(r, dict) else '?'}")
        else:
            if want_intent and r.get("intent") != want_intent: errs.append(f"intent {r.get('intent')} != {want_intent}")
            errs += [e for e in (c(r) for c in checks) if e]
        fails += bool(errs)
        print(f"[{'FAIL' if errs else 'PASS'}] {secs:>5}s  {prompt!r}  ->  {r.get('intent') if isinstance(r, dict) else '?'}")
        for e in errs: print("        -", e)
        if want_intent is None and isinstance(r, dict) and "reply_text" in r:
            print("        reply (read this yourself):", r["reply_text"][:300].replace("\n", " "))
        results.append({"prompt": prompt, "intent": r.get("intent") if isinstance(r, dict) else None, "seconds": secs, "errors": errs})
        time.sleep(a.sleep)
    n = len(CASES)
    print(f"\nLive chat checks: {n - fails}/{n} passed ({100.0 * (n - fails) / n:.1f}%) on {path}")
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    with open(os.path.join(ROOT, "reports", "chat_eval_live.json"), "w", encoding="utf-8") as f:
        json.dump({"date": datetime.date.today().isoformat(), "endpoint": path, "passed": n - fails, "total": n, "cases": results}, f, indent=2)
    sys.exit(1 if fails else 0)

if __name__ == "__main__":
    main()
