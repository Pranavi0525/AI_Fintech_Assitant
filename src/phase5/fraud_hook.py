"""Calls Phase 1 POST /predict-fraud. FAIL-SAFE: outage or garbage -> UNAVAILABLE
(the caller turns that into PENDING_REVIEW, never a silent ALLOW). Scores are never faked."""
from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests

from . import config


@dataclass
class FraudResult:
    available: bool
    score: float | None
    decision: str                 # ALLOW | REVIEW | BLOCK | UNAVAILABLE
    reasons: list = field(default_factory=list)
    model: str | None = None
    missing_fields: int | None = None
    source: str = "api"           # api | thresholds | fail-safe
    flags: list = field(default_factory=list)
    error: str | None = None


class _BadResponse(Exception):
    pass


def customer_name(account_id: int) -> str:
    return f"C{account_id:09d}"


def external_name(beneficiary_id: int) -> str:
    return f"C9{beneficiary_id:08d}"


def merchant_name(biller: str) -> str:
    return f"M{zlib.crc32(biller.lower().encode('utf-8')):010d}"


def paysim_step(now: datetime) -> int:
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return min(int((now - start).total_seconds() // 3600) + 1, config.PAYSIM_MAX_STEP)


def build_payload(ptype, amount_paise, orig_account_id, orig_old_paise, dest_kind,
                  dest_name, dest_old_paise=None, now=None):
    """Map one payment to the Phase 1 request fields (derivations: see config.py)."""
    now = now or datetime.now(timezone.utc)
    f, flags = config.FRAUD_FIELD_NAMES, []
    if dest_kind == "internal" and dest_old_paise is not None:
        old_dest, new_dest = dest_old_paise / 100, (dest_old_paise + amount_paise) / 100
    elif dest_kind == "merchant":
        old_dest = new_dest = 0.0
        flags.append("dest_balance_merchant_convention_0")
    else:
        old_dest = new_dest = 0.0
        flags.append("dest_balance_unavailable_neutral_default_0")
    payload = {
        f["step"]: paysim_step(now),
        f["type"]: config.FRAUD_TYPE_MAP[ptype],
        f["amount"]: round(amount_paise / 100, 2),
        
        f["old_orig"]: round(orig_old_paise / 100, 2),
        f["new_orig"]: round((orig_old_paise - amount_paise) / 100, 2),
        
        f["old_dest"]: round(old_dest, 2),
        f["new_dest"]: round(new_dest, 2),
    }
    return payload, flags


def decision_from_score(score: float) -> str:
    if score >= config.FRAUD_BLOCK_THRESHOLD:
        return "BLOCK"
    if score >= config.FRAUD_REVIEW_THRESHOLD:
        return "REVIEW"
    return "ALLOW"


def _normalise(value):
    if not isinstance(value, str):
        return None
    return config.FRAUD_DECISION_ALIASES.get(value.strip().upper())


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _parse(data) -> FraudResult:
    if not isinstance(data, dict):
        raise _BadResponse("response is not a JSON object")
    p = data.get("fraud_probability")
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 <= p <= 1:
        raise _BadResponse("fraud_probability missing or invalid")
    score, flags = float(p), []
    decision = _normalise(data.get("decision"))
    if decision:
        source = "api"
    else:
        decision, source = decision_from_score(score), "thresholds"
        flags.append("api_decision_unrecognised_used_config_thresholds")
    reasons = []
    raw = data.get("top_reasons")
    if isinstance(raw, list):
        for r in raw[: config.FRAUD_TOP_REASONS]:
            if isinstance(r, dict):
                reasons.append({"feature": str(r.get("feature")), "value": _num(r.get("value")),
                                "shap_value": _num(r.get("shap_value")),
                                "effect": str(r.get("effect"))})
    missing = data.get("missing_fields")
    missing = missing if isinstance(missing, int) and not isinstance(missing, bool) else None
    if missing:
        flags.append(f"model_reported_missing_fields={missing}")
    return FraudResult(True, score, decision, reasons, str(data.get("model")), missing, source, flags)


def check_fraud(payload: dict) -> FraudResult:
    url = config.FRAUD_URL.rstrip("/") + config.FRAUD_PREDICT_PATH
    last_error = "unknown"
    for attempt in range(1 + config.FRAUD_RETRIES):
        try:
            resp = requests.post(url, json={"transaction": payload}, timeout=config.FRAUD_TIMEOUT)
            if resp.status_code != 200:
                                last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            else:
                return _parse(resp.json())
        except _BadResponse as exc:
            last_error = f"bad response: {exc}"
        except (requests.RequestException, ValueError) as exc:
            last_error = type(exc).__name__
        print(f"[fraud_hook] attempt {attempt + 1} failed ({last_error})")
    print("[fraud_hook] fraud service unavailable -> payment will be held for review (fail-safe)")
    return FraudResult(False, None, "UNAVAILABLE", [], None, None, "fail-safe",
                       ["fraud_service_unavailable"], last_error)