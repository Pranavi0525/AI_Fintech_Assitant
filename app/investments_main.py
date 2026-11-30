"""Standalone Phase 3 app on port 8002.  Run from the project root:
       uvicorn app.investments_main:app --port 8002
"""
from fastapi import FastAPI

from app.routers.investments import router as investments_router
from src.phase3 import config as cfg

app = FastAPI(
    title="AI-Powered FinTech Assistant - Phase 3: Investment Recommendations",
    description=cfg.DISCLAIMER,
    version="1.0.0",
)
app.include_router(investments_router)

# ---- To mount this router in another app later, add exactly these two lines there: ----
# from app.routers.investments import router as investments_router
# app.include_router(investments_router, prefix="/investments")


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok", "phase": 3, "port": 8002, "disclaimer": cfg.DISCLAIMER}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.investments_main:app", host="127.0.0.1", port=8002)