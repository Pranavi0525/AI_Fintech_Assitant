"""Standalone Phase 5 app (SIMULATED payments) on port 8004.
Run: uvicorn app.payments_main:app --reload --port 8004

To mount this router in another app later, add these two lines:
    from app.routers.payments import router as payments_router
    app.include_router(payments_router)
"""
import requests
from fastapi import FastAPI

from app.routers.payments import router
from app.routers.payments_precheck import router as precheck_router  # Phase 6: POST /payments/precheck
from src.phase5 import config, db

app = FastAPI(title="FinTech Assistant - Phase 5 (SIMULATED payments)", version="1.0",
              description=config.DISCLAIMER)
app.include_router(router)
app.include_router(precheck_router)  # Phase 6: POST /payments/precheck (no money moves)

import os as _os  # noqa: E402

if _os.environ.get("APP_ENV", "").strip().lower() == "production":
    from src.phase5 import security as _security  # noqa: E402

    _security.ensure_env_keys()  # APP_ENV=production: refuse to start without real secrets (never invents dev keys)


def _probe(base: str) -> bool:
    for path in ("/health", "/openapi.json"):
        try:
            if requests.get(base.rstrip("/") + path, timeout=1.5).status_code == 200:
                return True
        except requests.RequestException:
            continue
    return False


@app.get("/health")
def health():
    try:
        with db.session() as conn:
            conn.execute("SELECT 1").fetchone()
        db_ok = True
    except Exception:
        db_ok = False
    fraud_up, budget_up = _probe(config.FRAUD_URL), _probe(config.BUDGET_URL)
    return {"simulated": True, "notice": config.SIMULATED_NOTICE, "status": "ok" if db_ok else "degraded",
            "database": "ok" if db_ok else "unavailable",
            "fraud_service_reachable": fraud_up, "budget_service_reachable": budget_up,
            "fraud_fail_safe": "payments are held as PENDING_REVIEW while the fraud service is down",
            "disclaimer": config.DISCLAIMER}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.payments_main:app", host="127.0.0.1", port=8004, reload=False)
