"""Load test for the local gateway (stdlib only). Read-only and chat endpoints; it never calls /transfer or /bill.
    cmd.exe:  set FIN_USER=demo_balanced  &  set FIN_PASS=...  &  python scripts\\load_test.py
Options:  --levels 1,2,4,8,16  --requests 40  (light endpoints: chat hello / savings plan / my money + GET /transactions)
          --rag  --rag-levels 1,2,4,6  (the slow knowledge chat on /chat/agent, tested SEPARATELY; each answer ~50 s on CPU)
          --base http://127.0.0.1:8010  --timeout 300
The gateway limits chat to CHAT_RATE_MAX per 60 s per IP (default 20). Raise it for the test only (see the notes in the
reply), otherwise most requests return HTTP 429. 429s are counted separately and are NOT counted as errors or in latency.
Latency stats use successful (2xx) responses only. Writes reports\\load_test.json."""
import argparse, datetime, itertools, json, os, queue, statistics, sys, threading, time
import urllib.request, urllib.error
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIGHT = [("POST", "/chat", {"message": "hello", "history": []}),
         ("POST", "/chat", {"message": "suggest me a savings plan", "history": []}),
         ("POST", "/chat", {"message": "how much did I spend on groceries last month", "history": []}),
         ("GET", "/transactions", None)]
RAG = [("POST", "/chat/agent", {"message": m, "history": []}) for m in (
    "what is a liquid fund", "what is KYC", "what is a mutual fund", "what is the difference between NEFT and RTGS",
    "what is UPI", "what is a recurring deposit", "what is SIP", "what is repo rate", "what is a demat account",
    "what is the NPCI", "what is an ETF", "what is net asset value")]

def call(base, method, path, body, token, timeout):
    req = urllib.request.Request(base + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read(); code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception:
        code = "timeout/connection"
    return code, time.perf_counter() - t0

def pct(xs, p):
    if not xs: return None
    xs = sorted(xs); return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]

def run_level(base, token, plan, conc, n, timeout):
    jobs = queue.Queue()
    for i in range(n): jobs.put(plan[i % len(plan)])
    out, lock = [], threading.Lock()
    def worker():
        while True:
            try: m, p, b = jobs.get_nowait()
            except queue.Empty: return
            code, secs = call(base, m, p, b, token, timeout)
            with lock: out.append((p, code, secs))
    t0 = time.perf_counter()
    ts = [threading.Thread(target=worker) for _ in range(conc)]
    [t.start() for t in ts]; [t.join() for t in ts]
    wall = time.perf_counter() - t0
    ok = [s for _, c, s in out if isinstance(c, int) and 200 <= c < 300]
    limited = sum(1 for _, c, _ in out if c == 429)
    errors = len(out) - len(ok) - limited
    return {"concurrency": conc, "requests": len(out), "ok": len(ok), "rate_limited_429": limited, "errors": errors,
            "error_rate_pct": round(100.0 * errors / len(out), 1), "wall_s": round(wall, 1),
            "throughput_rps": round(len(ok) / wall, 2) if wall else None,
            "median_s": round(statistics.median(ok), 2) if ok else None,
            "p95_s": round(pct(ok, 95), 2) if ok else None, "max_s": round(max(ok), 2) if ok else None}

def table(title, rows):
    print(f"\n== {title}")
    print(f"{'conc':>4} {'reqs':>5} {'ok':>4} {'429':>4} {'err':>4} {'err%':>5} {'rps':>6} {'median s':>9} {'p95 s':>7} {'max s':>7}")
    for r in rows:
        print(f"{r['concurrency']:>4} {r['requests']:>5} {r['ok']:>4} {r['rate_limited_429']:>4} {r['errors']:>4} {r['error_rate_pct']:>5} "
              f"{str(r['throughput_rps']):>6} {str(r['median_s']):>9} {str(r['p95_s']):>7} {str(r['max_s']):>7}")
        if r["requests"] and r["rate_limited_429"] > r["requests"] / 2:
            print("     NOTE: most requests were rate limited (HTTP 429). Raise CHAT_RATE_MAX for the test or the numbers mean little.")

def login(base, user, pw):
    req = urllib.request.Request(base + "/auth/login", method="POST", data=json.dumps({"username": user, "password": pw}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        obj = json.loads(r.read().decode())
    def find(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if "token" in k.lower() and isinstance(v, str) and len(v) > 20: return v
                f = find(v)
                if f: return f
    tok = find(obj)
    if not tok: sys.exit(f"No token in login response; keys: {sorted(obj) if isinstance(obj, dict) else type(obj)}")
    return tok

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8010"); ap.add_argument("--levels", default="1,2,4,8,16")
    ap.add_argument("--requests", type=int, default=40); ap.add_argument("--rag", action="store_true")
    ap.add_argument("--rag-levels", default="1,2,4,6"); ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--allow-remote", action="store_true")
    a = ap.parse_args()
    host = urlparse(a.base).hostname
    if host not in ("127.0.0.1", "localhost") and not a.allow_remote:
        sys.exit("Refusing to load-test a non-local address. Use --allow-remote only for a system you own.")
    user, pw = os.environ.get("FIN_USER"), os.environ.get("FIN_PASS")
    if not user or not pw: sys.exit("Set FIN_USER and FIN_PASS first (see the top of this file).")
    token = login(a.base, user, pw)
    report = {"date": datetime.date.today().isoformat(), "base": a.base, "light": [], "rag": []}
    for c in [int(x) for x in a.levels.split(",")]:
        report["light"].append(run_level(a.base, token, LIGHT, c, a.requests, a.timeout))
    table(f"Light endpoints ({a.requests} requests per level)", report["light"])
    if a.rag:
        for c in [int(x) for x in a.rag_levels.split(",")]:
            report["rag"].append(run_level(a.base, token, RAG, c, max(4, 2 * c), a.timeout))
        table("Knowledge chat on /chat/agent (slow: model on CPU)", report["rag"])
    with open(os.path.join(ROOT, "reports", "load_test.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print("\nwrote reports\\load_test.json")

if __name__ == "__main__":
    main()
