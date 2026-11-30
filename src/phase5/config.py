"""
Phase 5 - SIMULATED payments, bills and security layer: configuration.

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.

DOCUMENTED ASSUMPTIONS
----------------------
1. Everything is SIMULATED. Money is integer paise (1 INR = 100 paise). Floats are used
   ONLY at the boundary when building the JSON payload for the Phase 1 model.

2. PHASE 1 FIELD MAPPING. The Phase 1 OpenAPI schema says POST /predict-fraud takes
   {"transaction": {<free-form object>}}; it does NOT list the inner fields. They are
   assumed to be PaySim-style names (FRAUD_FIELD_NAMES below; edit if Phase 1 differs).
   Derivation, per payment:
     step          hours since the start of the current UTC month + 1, capped at 743
                   (PaySim's step is an hour counter over ~30 days; this mirrors it).
     type          TRANSFER -> "TRANSFER";  BILL_PAYMENT -> "PAYMENT" (PaySim merchant payment).
     amount        amount_paise / 100.
     nameOrig      "C" + sender account id, zero padded (synthetic id, not an account number).
     oldbalanceOrg sender balance before the payment.
     newbalanceOrig  oldbalanceOrg - amount (what the balance would be if it completes).
     nameDest      internal beneficiary: "C"+dest account id; external beneficiary:
                   "C9"+beneficiary id; biller: "M"+ crc32(biller name).
     oldbalanceDest / newbalanceDest
                   internal beneficiary: real simulated balances before / after credit.
                   Biller (merchant): 0 / 0, which is the PaySim convention for "M" accounts.
                   External beneficiary: NOT knowable -> neutral default 0 / 0, which can
                   push a model towards "fraud" in PaySim-style data. Flagged in the audit
                   log as dest_balance_unavailable_neutral_default_0.
   NOT SENT: isFlaggedFraud (PaySim's own rule flag, cannot be derived honestly) and
   isFraud (the label). The API's `missing_fields` count is logged in the audit log.

3. FRAUD DECISION RULE. Use the API's own `decision` when it maps to ALLOW/REVIEW/BLOCK
   (FRAUD_DECISION_ALIASES). Otherwise apply FRAUD_REVIEW_THRESHOLD / FRAUD_BLOCK_THRESHOLD
   to `fraud_probability`. If the service is down or returns garbage: decision
   "UNAVAILABLE" -> status PENDING_REVIEW, fraud_score stays NULL (scores are never faked).

4. PENDING_REVIEW holds no funds: money moves only on admin approval (balance re-checked
   at that time). PENDING_REVIEW transfers count towards the daily limit; BLOCKED, FAILED
   and REVERSED ones do not. The daily window is the current UTC calendar day.

5. Phase 2 /categorize request/response keys are assumed (see CATEGORIZE_*). Any failure
   falls back to "Other" and the payment continues.

6. Roles are read from the DB on every request (not trusted from the JWT). Users who
   register via the API always get role "user"; admins exist only via seeding.

7. Seed history is illustrative (outflows only), not a reconciled ledger.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"


def _load_env_fallback(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


try:
    from dotenv import load_dotenv

    load_dotenv(ENV_PATH)
except ImportError:  # python-dotenv missing: tiny fallback parser
    _load_env_fallback(ENV_PATH)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- notices
DISCLAIMER = ("Simulated payments for demonstration only. No real money moves and no real "
              "bank, UPI or KYC integration exists in this system.")
SIMULATED_NOTICE = "SIMULATED - all accounts, balances, payments and results are fake."
CURRENCY = "INR"

# ---------------------------------------------------------------- paths
PAYMENTS_DIR = ROOT / "data" / "processed" / "payments"
REPORTS_DIR = ROOT / "reports"
DB_PATH = Path(os.getenv("SIM_DB_PATH", str(PAYMENTS_DIR / "sim_bank.db")))

# ---------------------------------------------------------------- auth / JWT
# JWT_SECRET and FERNET_KEY live in .env; security.ensure_env_keys() generates dev keys on
# first run and writes them to .env (values are never printed or logged).
JWT_ALGORITHM = "HS256"
JWT_EXPIRY_MINUTES = _env_int("JWT_EXPIRY_MINUTES", 30)
JWT_ISSUER = "sim-fintech-phase5"
LOGIN_MAX_FAILURES = 5
LOCKOUT_SECONDS = 900
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
DEMO_PASSWORD = "DemoPass#2026"  # demo-only, shared by all SIMULATED demo users

# ---------------------------------------------------------------- money rules (paise)
OPENING_BALANCE_PAISE = 1_000_000            # INR 10,000.00 for API-registered users
PER_TXN_LIMIT_PAISE = 20_000_000             # INR 2,00,000.00
DAILY_TRANSFER_LIMIT_PAISE = 50_000_000      # INR 5,00,000.00
MAX_AMOUNT_RUPEES = 1_000_000_000

# ---------------------------------------------------------------- fraud service (Phase 1)
FRAUD_URL = os.getenv("FRAUD_API_URL", "http://127.0.0.1:8000")
FRAUD_PREDICT_PATH = "/predict-fraud"
FRAUD_TIMEOUT = 3.0
FRAUD_RETRIES = 1
FRAUD_REVIEW_THRESHOLD = _env_float("FRAUD_REVIEW_THRESHOLD", 0.30)
FRAUD_BLOCK_THRESHOLD = _env_float("FRAUD_BLOCK_THRESHOLD", 0.80)
FRAUD_TOP_REASONS = 3
PAYSIM_MAX_STEP = 743
FRAUD_TYPE_MAP = {"TRANSFER": "TRANSFER", "BILL_PAYMENT": "PAYMENT"}
FRAUD_FIELD_NAMES = {
    "step": "step", "type": "type", "amount": "amount",
    "old_orig": "oldbalanceOrg", "new_orig": "newbalanceOrig",
    "old_dest": "oldbalanceDest", "new_dest": "newbalanceDest",
}
FRAUD_DECISION_ALIASES = {
    "ALLOW": "ALLOW", "APPROVE": "ALLOW", "APPROVED": "ALLOW", "LEGIT": "ALLOW",
    "LEGITIMATE": "ALLOW", "PASS": "ALLOW",
    "REVIEW": "REVIEW", "FLAG": "REVIEW", "FLAGGED": "REVIEW", "MANUAL_REVIEW": "REVIEW",
    "CHALLENGE": "REVIEW",
    "BLOCK": "BLOCK", "DENY": "BLOCK", "REJECT": "BLOCK", "FRAUD": "BLOCK", "DECLINE": "BLOCK",
}

# ---------------------------------------------------------------- budget service (Phase 2)
BUDGET_URL = os.getenv("BUDGET_API_URL", "http://127.0.0.1:8001")
CATEGORIZE_PATH = "/categorize"
CATEGORIZE_TEXT_FIELD = "description"                      # ASSUMED request field
CATEGORIZE_RESPONSE_KEYS = ("category", "predicted_category", "label")  # ASSUMED
CATEGORIZE_TIMEOUT = 3.0
DEFAULT_CATEGORY = "Other"

# ---------------------------------------------------------------- reminders
REMINDER_WINDOW_DAYS = 7
DEFAULT_REMIND_DAYS_BEFORE = 3
RECURRING_GAP_TOLERANCE_DAYS = 3
RECURRING_AMOUNT_TOLERANCE = 0.15

SEED = 42