"""Capture REAL response shapes from the five running services. Read-only; no money moves.
Writes sample_responses.txt and phase5_signatures.txt in the project root.
Tokens/passwords are never written (keys matching token|password|secret|hash|jwt are redacted)."""
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.phase5 import config as C  # noqa: E402

URLS = {"fraud": "http://127.0.0.1:8000", "budget": "http://127.0.0.1:8001",
        "invest": "http://127.0.0.1:8002", "rag": "http://127.0.0.1:8003",
        "pay": "http://127.0.0.1:8004"}
SECRET = re.compile(r"token|password|secret|hash|jwt", re.I)
lines = []


def log(s=""):
    print(s)
    lines.append(s)


def shrink(o):
    if isinstance(o, dict):
        return {k: ("<redacted>" if SECRET.search(str(k)) else shrink(v))
                for k, v in list(o.items())[:40]}
    if isinstance(o, list):
        out = [shrink(x) for x in o[:2]]
        if len(o) > 2:
            out.append(f"... {len(o)} items in total")
        return out
    if isinstance(o, str):
        return o if len(o) <= 120 else o[:120] + "..."
    return o


def call(svc, method, path, body=None, token=None, headers=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URLS[svc] + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except Exception as e:  # noqa: BLE001
        log(f"\n### {method} {svc}{path}\n  FAILED: {type(e).__name__}")
        return None, None
    try:
        parsed = json.loads(raw)
    except Exception:  # noqa: BLE001
        parsed = raw[:200].decode("utf-8", "replace")
    log(f"\n### {method} {svc}{path}  -> HTTP {status}")
    log(json.dumps(shrink(parsed), indent=2, ensure_ascii=False))
    return status, parsed


def login(user):
    _, p = call("pay", "POST", "/auth/login", {"username": user, "password": C.DEMO_PASSWORD})
    if isinstance(p, dict):
        for k in ("access_token", "token", "jwt"):
            if isinstance(p.get(k), str):
                return p[k]
    return None


def first_list(p):
    if isinstance(p, list):
        return p
    if isinstance(p, dict):
        for v in p.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []


def find_key(o, key):
    if isinstance(o, dict):
        if key in o and isinstance(o[key], str):
            return o[key]
        for v in o.values():
            r = find_key(v, key)
            if r:
                return r
    return None


def pick_answers(q):
    items = q.get("questions", q) if isinstance(q, dict) else q
    pairs = []
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict):
                pairs.append((it.get("id") or it.get("key") or it.get("name"), it))
    elif isinstance(items, dict):
        pairs = [(k, v) for k, v in items.items() if isinstance(v, dict)]
    ans = {}
    for key, it in pairs:
        opts = it.get("options") or it.get("choices") or []
        if key and opts:
            o = opts[len(opts) // 2]
            ans[key] = o if isinstance(o, str) else (
                o.get("value") or o.get("id") or o.get("key") or o.get("label"))
    return ans


def main():
    log("=== health ===")
    for s in URLS:
        call(s, "GET", "/health")

    log("\n=== fraud (Phase 1) ===")
    F = C.FRAUD_FIELD_NAMES
    tx = {F["step"]: 100, F["type"]: "TRANSFER", F["amount"]: 500.0, F["old_orig"]: 10000.0,
          F["new_orig"]: 9500.0, F["old_dest"]: 0.0, F["new_dest"]: 0.0,
          "nameOrig": "C1", "nameDest": "C9"}
    call("fraud", "POST", "/predict-fraud", {"transaction": tx})

    log("\n=== payments as asha_demo (read-only) ===")
    tok = login("asha_demo")
    if tok:
        call("pay", "GET", "/accounts/me", token=tok)
        call("pay", "GET", "/beneficiaries", token=tok)
        _, tl = call("pay", "GET", "/transactions?limit=3", token=tok)
        rows = first_list(tl)
        tid = rows[0].get("id") or rows[0].get("txn_id") if rows and isinstance(rows[0], dict) else None
        if tid is not None:
            call("pay", "GET", f"/transactions/{tid}", token=tok)
        call("pay", "GET", "/bills", token=tok)
        call("pay", "GET", "/reminders", token=tok)
    else:
        log("login failed for asha_demo")

    log("\n=== payments as admin_demo (read-only) ===")
    atok = login("admin_demo")
    if atok:
        call("pay", "GET", "/admin/audit?limit=2", token=atok)
        call("pay", "GET", "/admin/audit/verify", token=atok)

    log("\n=== budget (Phase 2), tiny hand-made sample ===")
    sample = [
        {"txn_id": "t1", "user_id": "u1", "timestamp": "2026-11-01T10:00:00", "amount": 50000,
         "direction": "credit", "description": "Salary"},
        {"txn_id": "t2", "user_id": "u1", "timestamp": "2026-11-03T13:10:00", "amount": 1200,
         "direction": "debit", "description": "Swiggy food order"},
        {"txn_id": "t3", "user_id": "u1", "timestamp": "2026-11-05T09:00:00", "amount": 999,
         "direction": "debit", "description": "Broadband bill"},
        {"txn_id": "t4", "user_id": "u1", "timestamp": "2026-11-09T19:30:00", "amount": 2500,
         "direction": "debit", "description": "Uber ride"},
    ]
    call("budget", "POST", "/categorize", sample[1])
    call("budget", "POST", "/analyze", {"transactions": sample})

    log("\n=== investments (Phase 3) ===")
    _, q = call("invest", "GET", "/risk-questions")
    ans = pick_answers(q)
    log(f"(answers built for the probe: {ans})")
    _, prof = call("invest", "POST", "/risk-profile", ans)
    band = find_key(prof, "band")
    log(f"(band found: {band})")
    call("invest", "POST", "/recommend", {"band": band} if band else {"answers": ans})
    gp = {"goal_amount": 1000000, "years": 10, "current_savings": 50000, "monthly_sip": 10000}
    if band:
        gp["band"] = band
    call("invest", "POST", "/goal-plan", gp)
    call("invest", "GET", "/market-snapshot")

    log("\n=== RAG (Phase 4) ===")
    call("rag", "GET", "/sources")
    call("rag", "POST", "/ask", {"question": "What is KYC?", "history": [], "top_k": 3}, timeout=180)

    (ROOT / "sample_responses.txt").write_text("\n".join(lines), encoding="utf-8")

    keep = re.compile(r"^\s*(async def |def |class |@|router\s*=|from |import )|Depends\(|Idempotency", re.I)
    out = []
    for p in sorted((ROOT / "src" / "phase5").glob("*.py")):
        out.append(f"\n##### {p.relative_to(ROOT)}")
        for n, ln in enumerate(p.read_text(encoding="utf-8-sig").splitlines(), 1):
            if keep.search(ln) and len(ln) < 170:
                out.append(f"{n}: {ln}")
    mp = ROOT / "app" / "payments_main.py"
    out.append("\n##### app\\payments_main.py (full)")
    out.append(mp.read_text(encoding="utf-8-sig") if mp.exists() else "NOT FOUND")
    (ROOT / "phase5_signatures.txt").write_text("\n".join(out), encoding="utf-8")
    print("\nWrote sample_responses.txt and phase5_signatures.txt")


main()