"""Phase 6 gateway configuration.

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.

The gateway deliberately does NOT read the Phase 5 .env (JWT_SECRET / FERNET_KEY). It holds no
secrets: it forwards the user's Bearer token to the payments module, which is the only
component that can verify it. Optional overrides go in .env.gateway (never committed).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env.gateway")
except ImportError:  # python-dotenv missing: environment variables still work
    pass


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class ModuleSpec:
    key: str
    label: str
    base_url: str
    timeout: float  # seconds for a normal call


# The five finished modules. Keys are used everywhere (health, module badges, module_status).
MODULES: dict[str, ModuleSpec] = {
    "fraud": ModuleSpec("fraud", "Fraud detection", os.getenv("FRAUD_API_URL", "http://127.0.0.1:8000"),
                        _env_float("FRAUD_TIMEOUT", 8.0)),
    "budget": ModuleSpec("budget", "Budget and expenses", os.getenv("BUDGET_API_URL", "http://127.0.0.1:8001"),
                         _env_float("BUDGET_TIMEOUT", 20.0)),
    "investments": ModuleSpec("investments", "Investments", os.getenv("INVEST_API_URL", "http://127.0.0.1:8002"),
                              _env_float("INVEST_TIMEOUT", 45.0)),
    # The RAG module can take 20+ seconds when the local LLM (Ollama) is cold.
    "assistant": ModuleSpec("assistant", "Knowledge assistant", os.getenv("RAG_API_URL", "http://127.0.0.1:8003"),
                            _env_float("RAG_TIMEOUT", 120.0)),
    "payments": ModuleSpec("payments", "Simulated payments", os.getenv("PAYMENTS_API_URL", "http://127.0.0.1:8004"),
                           _env_float("PAYMENTS_TIMEOUT", 30.0)),
}

HEALTH_TIMEOUT = _env_float("HEALTH_TIMEOUT", 2.5)
RETRIES = 1  # one retry, only for connection failures and 502/503/504

# Browser origins allowed to call the gateway. Default: the local frontend. Set CORS_ORIGINS=a,b in the environment for
# another address. A wildcard is never accepted.
def _parse_origins(raw: str) -> list[str]:
    out = [o.strip().rstrip("/") for o in raw.split(",") if o.strip() and o.strip() != "*"]
    return out or ["http://localhost:3000", "http://127.0.0.1:3000"]


CORS_ORIGINS = _parse_origins(os.getenv("CORS_ORIGINS", ""))

# Rate limits: (max requests, per seconds)
CHAT_RATE = (_env_int("CHAT_RATE_MAX", 20), 60)
LOGIN_RATE = (_env_int("LOGIN_RATE_MAX", 10), 60)

AGENT_DB_PATH = Path(os.getenv("AGENT_DB_PATH", str(ROOT / "data" / "processed" / "gateway" / "agent_memory.db")))
AGENT_MAX_TURNS = 20  # messages kept per user in agent memory
DB_PATH = Path(os.getenv("GATEWAY_DB_PATH", str(ROOT / "data" / "processed" / "gateway" / "gateway.db")))

# ---------------------------------------------------------------- notices
SIMULATED_BANNER = "Simulated payments for demonstration only. No real money moves."
SIMULATED_NOTICE = "SIMULATED - all accounts, balances, payments and results are fake."
DISCLAIMER = ("Educational insights only, not licensed investment advice. Past performance does not "
              "guarantee future returns. This is not SEBI-registered advice.")
FRAUD_NOTE = ("The safety check uses an educational model trained on simulated PaySim-style data. "
              "It is not a real bank fraud decision.")
BUDGET_FALLBACK_DISCLAIMER = ("Educational insights only, not licensed financial advice. "
                              "Figures come from the transactions you supplied.")

MAX_MESSAGE_CHARS = 1000
MAX_HISTORY_TURNS = 20
TRANSACTION_FETCH_CAP = 300
