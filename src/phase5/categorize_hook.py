"""Optional Phase 2 POST /categorize. Any failure -> "Other"; the payment continues.
Phase 2's TxnIn schema requires `amount` (rupees); `description` is the text field."""
from __future__ import annotations

import requests

from . import config


def _find_category(data):
    """Look for a known category key at the top level, then one level down."""
    if not isinstance(data, dict):
        return None
    for key in config.CATEGORIZE_RESPONSE_KEYS:
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:40]
    for val in data.values():
        if isinstance(val, dict):
            found = _find_category(val)
            if found:
                return found
    return None


def categorize(description: str, amount_paise: int | None = None) -> str:
    try:
        resp = requests.post(config.BUDGET_URL.rstrip("/") + config.CATEGORIZE_PATH,
                             json={config.CATEGORIZE_TEXT_FIELD: description,
                                   "amount": (amount_paise or 0) / 100},
                             timeout=config.CATEGORIZE_TIMEOUT)
        if resp.status_code == 200:
            found = _find_category(resp.json())
            if found:
                return found
    except (requests.RequestException, ValueError):
        pass
    return config.DEFAULT_CATEGORY