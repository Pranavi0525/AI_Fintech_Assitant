"""Probe Phase 1 /predict-fraud: prints the real status and body so field names can be fixed."""
import json

import requests

from . import config, fraud_hook


def post(label, tx):
    url = config.FRAUD_URL.rstrip("/") + config.FRAUD_PREDICT_PATH
    r = requests.post(url, json={"transaction": tx}, timeout=10)
    print(f"--- {label}: HTTP {r.status_code}")
    print(r.text[:1500])


payload, _ = fraud_hook.build_payload("TRANSFER", 50_000, 1, 8_500_000, "internal",
                                      "C000000002", 18_000_000)
print("sent:", json.dumps(payload))
post("our payload", payload)
post("empty transaction", {})