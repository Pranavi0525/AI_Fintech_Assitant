"""Capture round 2 (read-only; no money moves). Writes sample_responses2.txt and phase5_sources.txt.
Token/password/secret/hash/jwt keys are redacted. No .env or config.py content is written."""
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
                for k, v in list(o.items())[:60]}
    if isinstance(o, list):
        out = [shrink(x) for x in o[:3]]
        if len(o) > 3:
            out.append(f"... {len(o)} items in total")
        return out
    if isinstance(o, str):
        return o if len(o) <= 160 else o[:160] + "..."
    return o


def call(svc, method, path, body=None, token=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URLS[svc] + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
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
    d = p.get("data") if isinstance(p, dict) else None
    return d.get("access_token") if isinstance(d, dict) else None


def first_list(o):
    if isinstance(o, list):
        return o
    if isinstance(o, dict):
        for v in o.values():
            r = first_list(v)
            if r:
                return r
    return []


def find_key(o, key):
    if isinstance(o, dict):
        if key in o and o[key] not in (None, "", [], {}):
            return o[key]
        for v in o.values():
            r = find_key(v, key)
            if r not in (None, "", [], {}):
                return r
    elif isinstance(o, list):
        for v in o:
            r = find_key(v, key)
            if r not in (None, "", [], {}):
                return r
    return None


def txn(i, ts, amt, direction, desc):
    return {"txn_id": f"t{i}", "user_id": "u1", "timestamp": ts, "amount": amt,
            "direction": direction, "description": desc}


def main():
    log("=== payments as asha_demo (read-only) ===")
    tok = login("asha_demo")
    if tok:
        call("pay", "GET", "/accounts/me", token=tok)
        call("pay", "GET", "/beneficiaries", token=tok)
        _, tl = call("pay", "GET", "/transactions?limit=3", token=tok)
        rows = first_list(tl)
        if rows and isinstance(rows[0], dict):
            tid = rows[0].get("id", rows[0].get("txn_id"))
            if tid is not None:
                call("pay", "GET", f"/transactions/{tid}", token=tok)
        call("pay", "GET", "/bills", token=tok)
        call("pay", "GET", "/reminders", token=tok)
    else:
        log("asha_demo login failed")

    log("\n=== payments as admin_demo (read-only) ===")
    atok = login("admin_demo")
    if atok:
        call("pay", "GET", "/admin/audit?limit=2", token=atok)
        call("pay", "GET", "/admin/audit/verify", token=atok)

    log("\n=== investments ===")
    _, q = call("invest", "GET", "/risk-questions")
    ans = {}
    for it in (q or {}).get("questions", []):
        opts = it.get("options") or []
        if it.get("key") and opts:
            ans[it["key"]] = opts[len(opts) // 2]["code"]
    log(f"(answers by code: {ans})")
    _, prof = call("invest", "POST", "/risk-profile", ans)
    band = find_key(prof, "band") or find_key(prof, "risk_band")
    if isinstance(band, dict):
        band = band.get("name")
    log(f"(band found: {band})")
    _, rec = call("invest", "POST", "/recommend", {"band": band} if band else {"answers": ans})
    gp = {"goal_amount": 1000000, "years": 10, "current_savings": 50000, "monthly_sip": 10000}
    if band:
        gp["band"] = band
    call("invest", "POST", "/goal-plan", gp)
    code = find_key(rec, "scheme_code")
    if code:
        call("invest", "GET", f"/fund/{code}")

    log("\n=== budget: heavier sample so alerts / recurring appear ===")
    s = [txn(1, "2026-11-01T10:00:00", 50000, "credit", "Salary credit"),
         txn(2, "2026-11-02T13:00:00", 9000, "debit", "Swiggy food order"),
         txn(3, "2026-11-03T13:00:00", 3000, "debit", "Zomato dinner"),
         txn(4, "2026-11-04T18:00:00", 8000, "debit", "Amazon shopping"),
         txn(5, "2026-11-05T09:00:00", 20000, "debit", "House rent"),
         txn(6, "2026-09-05T09:00:00", 649, "debit", "Netflix subscription"),
         txn(7, "2026-10-05T09:00:00", 649, "debit", "Netflix subscription"),
         txn(8, "2026-11-05T09:30:00", 649, "debit", "Netflix subscription")]
    call("budget", "POST", "/analyze", {"transactions": s})

    (ROOT / "sample_responses2.txt").write_text("\n".join(lines), encoding="utf-8")

    def rd(rel, a=None, b=None):
        p = ROOT / rel
        if not p.exists():
            return [f"NOT FOUND: {rel}"]
        ls = p.read_text(encoding="utf-8-sig").splitlines()
        return [f"{i}: {t}" for i, t in enumerate(ls, 1) if (a is None or i >= a) and (b is None or i <= b)]

    out = ["##### app\\routers dir: " + ", ".join(x.name for x in (ROOT / "app" / "routers").glob("*"))]
    for title, rel, a, b in [("app\\routers\\payments.py (full)", "app/routers/payments.py", None, None),
                             ("src\\phase5\\fraud_hook.py (full)", "src/phase5/fraud_hook.py", None, None),
                             ("src\\phase5\\services.py 1-100", "src/phase5/services.py", 1, 100),
                             ("src\\phase5\\services.py 225-400", "src/phase5/services.py", 225, 400),
                             ("tests\\test_phase5.py 1-70", "tests/test_phase5.py", 1, 70)]:
        out.append(f"\n##### {title}")
        out.extend(rd(rel, a, b))
    (ROOT / "phase5_sources.txt").write_text("\n".join(out), encoding="utf-8")
    print("\nWrote sample_responses2.txt and phase5_sources.txt")


main()