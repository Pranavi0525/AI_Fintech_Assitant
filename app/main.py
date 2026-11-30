"""FastAPI service for fraud scoring.

Start from the project root:   uvicorn app.main:app --port 8000
Environment variables (cmd: set NAME=value):
  FRAUD_MODEL       saved model to serve: paysim (default), paysim_nobalance, ulb, ieee
  BLOCK_THRESHOLD   overrides the threshold chosen on validation
  REVIEW_THRESHOLD  overrides the review threshold chosen on validation

fraud_probability is the model's score. Class weighting / SMOTE distort it, so it is
NOT a calibrated real-world probability. Only load .joblib files you created.
"""
import math
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import joblib
import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config  # noqa: E402
from data_loader import IEEE_TEXT  # noqa: E402
from explain import contributions  # noqa: E402

STATE: dict = {}


class PredictRequest(BaseModel):
    transaction: dict[str, Any] = Field(..., description="Raw fields of ONE transaction")


class Reason(BaseModel):
    feature: str
    value: float | None
    shap_value: float
    effect: str


class PredictResponse(BaseModel):
    model: str
    fraud_probability: float
    decision: str
    thresholds: dict[str, float]
    top_reasons: list[Reason]
    missing_fields: int


def load_state():
    name = os.getenv("FRAUD_MODEL", "paysim").strip()
    bundle = joblib.load(config.MODELS_DIR / f"{name}_model.joblib")
    prep = joblib.load(config.MODELS_DIR / f"{name}_preprocessor.joblib")
    block = float(os.getenv("BLOCK_THRESHOLD", bundle["block_threshold"]))
    default_review = min(bundle["review_threshold"], block)
    review = float(os.getenv("REVIEW_THRESHOLD", default_review))
    if not 0 <= review <= block <= 1:
        raise ValueError("Thresholds must satisfy 0 <= REVIEW <= BLOCK <= 1")
    STATE.update(name=name, bundle=bundle, prep=prep, block=block, review=review)


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        load_state()
        print(f"Loaded '{STATE['name']}' ({STATE['bundle']['model_name']})")
    except Exception as error:  # keep serving so /health can report the problem
        STATE["error"] = f"{type(error).__name__}: {error}"
        print(f"MODEL LOAD FAILED: {STATE['error']}")
    yield
    STATE.clear()


app = FastAPI(title="AI-Powered FinTech Assistant - Fraud API", version="1.0", lifespan=lifespan)


def validate(transaction: dict, prep) -> dict:
    unknown = sorted(set(transaction) - set(prep.input_columns))
    # IEEE rows may be copied straight from the CSV, so tolerate ignored/dropped columns.
    if prep.dataset == "ieee":
        ignorable = set(prep.dropped_columns) | {"TransactionID", "isFraud"}
        unknown = [c for c in unknown if c not in ignorable]
    if unknown:
        raise HTTPException(422, f"Unknown fields: {unknown[:10]}")
    absent = [c for c in prep.required_columns if transaction.get(c) is None]
    if absent:
        raise HTTPException(422, f"Missing required fields: {absent}")
    row = {}
    for col in prep.input_columns:
        value = transaction.get(col)
        is_text = (prep.dataset == "paysim" and col == "type") or (
            prep.dataset == "ieee" and col in IEEE_TEXT)
        if value is None:
            row[col] = None
        elif is_text:
            if not isinstance(value, str):
                raise HTTPException(422, f"Field '{col}' must be a string")
            row[col] = value
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(value):
                raise HTTPException(422, f"Field '{col}' must be a finite number")
            row[col] = value
    if prep.dataset == "paysim" and row["type"] not in prep.type_categories:
        raise HTTPException(422, f"'type' must be one of {prep.type_categories}")
    amount = row[config.DATASETS[prep.dataset]["amount"]]
    if amount < 0:
        raise HTTPException(422, "Amount cannot be negative")
    return row


@app.get("/health")
def health():
    if "bundle" not in STATE:
        raise HTTPException(503, STATE.get("error", "Model not loaded"))
    return {"status": "ok", "model": STATE["name"],
            "algorithm": STATE["bundle"]["model_name"],
            "thresholds": {"block": STATE["block"], "review": STATE["review"]}}


@app.post("/predict-fraud", response_model=PredictResponse)
def predict_fraud(request: PredictRequest):
    if "bundle" not in STATE:
        raise HTTPException(503, STATE.get("error", "Model not loaded"))
    prep, bundle = STATE["prep"], STATE["bundle"]
    row = validate(request.transaction, prep)
    X = prep.transform(pd.DataFrame([row], columns=prep.input_columns))
    data = X.to_numpy() if bundle["smote"] else X
    probability = float(bundle["model"].predict_proba(data)[0, 1])
    if probability >= STATE["block"]:
        decision = "BLOCK"
    elif probability >= STATE["review"]:
        decision = "REVIEW"
    else:
        decision = "ALLOW"
    values = contributions(bundle, X)[0]
    top = sorted(range(len(values)), key=lambda i: abs(values[i]), reverse=True)[:3]
    reasons = []
    for i in top:
        raw = float(X.iat[0, i])
        reasons.append(Reason(
            feature=prep.feature_names[i],
            value=None if math.isnan(raw) else raw,  # encoded model input
            shap_value=float(values[i]),
            effect="raises fraud score" if values[i] > 0 else "lowers fraud score"))
    return PredictResponse(
        model=f"{STATE['name']}:{bundle['model_name']}",
        fraud_probability=probability, decision=decision,
        thresholds={"block": STATE["block"], "review": STATE["review"]},
        top_reasons=reasons,
        missing_fields=sum(row[c] is None for c in prep.input_columns))
