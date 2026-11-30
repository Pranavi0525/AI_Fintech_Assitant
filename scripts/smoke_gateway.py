r"""Smoke test for the Phase 6 gateway against the REAL running services (SIMULATED data).
Run from the project root, with all services and the gateway running:
    python scripts\smoke_gateway.py
Logs in as asha_demo (password = DEMO_PASSWORD from src\phase5\config.py) and sends sample chats."""
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.phase5 import config as p5  # noqa: E402

BASE = "http://127.0.0.1:8010"
MESSAGES = [
    "What is KYC?",
    "How can I save more?",
    "Is paying 500 rupees to Ravi safe?",
    "Is paying 90000 rupees to Offshore Demo Ltd safe?",
    "send 500 rupees to Ravi",
    "pay my electricity bill",
    "upcoming bills",
    "which fund should I buy",
]


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=120)
    try:
        health = c.get("/health").json()
    except httpx.HTTPError as exc:
        print(f"Gateway not reachable on {BASE} ({type(exc).__name__}). Start it first.")
        return 1
    print("health:", health["status"], health["modules"], "\n")
    r = c.post("/auth/login", json={"username": "asha_demo", "password": p5.DEMO_PASSWORD})
    if r.status_code != 200:
        print("login failed:", r.status_code, r.text[:200])
        return 1
    hdr = {"Authorization": "Bearer " + r.json()["data"]["access_token"]}
    for msg in MESSAGES:
        t0 = time.time()
        r = c.post("/chat", json={"message": msg}, headers=hdr)
        took = time.time() - t0
        if r.status_code != 200:
            print(f"> {msg}\n  HTTP {r.status_code}: {r.text[:200]}\n")
            continue
        d = r.json()
        print(f"> {msg}")
        print(f"  intent={d['intent']} module={d['module']} status={d['module_status']} ({took:.1f}s)")
        print(f"  cards={[x['type'] for x in d['cards']]} citations={len(d['citations'])}")
        print(f"  reply: {d['reply_text'][:600]}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
