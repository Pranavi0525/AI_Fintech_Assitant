
"""Probe Phase 2 /categorize: prints the real request/response schema and a sample call."""
import json
import time

import requests

BASE = "http://127.0.0.1:8001"
spec = requests.get(BASE + "/openapi.json", timeout=5).json()
op = spec["paths"]["/categorize"]["post"]


def resolve(schema):
    ref = (schema or {}).get("$ref", "")
    return spec["components"]["schemas"].get(ref.split("/")[-1], schema)


req = op["requestBody"]["content"]["application/json"]["schema"]
print("REQUEST schema:\n", json.dumps(resolve(req), indent=1))
ok = op.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {})
print("RESPONSE schema:\n", json.dumps(resolve(ok.get("schema")), indent=1))

for i in (1, 2):
    t = time.time()
    r = requests.post(
        BASE + "/categorize",
        json={"description": "Demo Electricity Board", "amount": 1500.0},
        timeout=90
    )
    print(
        f"SAMPLE CALL {i}: "
        f"{r.status_code} in {time.time() - t:.1f}s -> {r.text[:600]}"
    )
