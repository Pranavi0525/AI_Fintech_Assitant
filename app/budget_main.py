"""Standalone Phase 2 app.  Run:  uvicorn app.budget_main:app --port 8001 --reload"""
from fastapi import FastAPI

from app.routers.budget import get_predictor, router as budget_router
from src.phase2 import config

app = FastAPI(title="FinTech Assistant - Phase 2: Expense and Budget", version="0.1.0")
app.include_router(budget_router)


@app.get("/health")
def health():
    predictor = get_predictor()
    return {"status": "ok", "module": "phase2-expense-budget", "model_loaded": predictor.model_loaded,
            "model_name": predictor.model_name, "disclaimer": config.DISCLAIMER}