"""FastAPI router for the Phase 2 expense and budget module. Standalone: no Phase 1 imports."""
from typing import Dict, List, Optional, Union

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.phase2 import adapters, budget_engine, config
from src.phase2.predictor import CategoryPredictor

router = APIRouter(tags=["expense-budget"])

_predictor = None


def get_predictor():
    global _predictor
    if _predictor is None:
        _predictor = CategoryPredictor()
    return _predictor


class TxnIn(BaseModel):
    txn_id: Optional[str] = None
    user_id: Optional[str] = None
    timestamp: Optional[str] = None
    amount: Union[float, str]
    direction: Optional[str] = None      # debit / credit (a negative amount also means debit)
    description: str = ""
    merchant: Optional[str] = None
    category: Optional[str] = None
    channel: Optional[str] = None
    balance_after: Optional[Union[float, str]] = None


class AnalyzeRequest(BaseModel):
    transactions: List[TxnIn]
    limits: Optional[Dict[str, float]] = None
    limit_type: str = "percent_of_income"    # or "amount"
    month: Optional[str] = None              # YYYY-MM, default = latest month in the data


class BudgetCheckRequest(BaseModel):
    limits: Dict[str, float]
    transactions: List[TxnIn]
    limit_type: str = "amount"               # or "percent_of_income"
    month: Optional[str] = None


def _to_frame(txns):
    df = adapters.from_api_json([t.model_dump() for t in txns])
    if df.empty:
        raise HTTPException(status_code=400,
                            detail="No valid transactions: each needs a parseable amount and timestamp.")
    return get_predictor().categorize_frame(df)


@router.post("/categorize")
def categorize(txn: TxnIn):
    amount, negative = adapters.parse_amount(txn.amount)
    if amount != amount:  # NaN
        raise HTTPException(status_code=400, detail="amount could not be parsed")
    direction = adapters.norm_direction(txn.direction) or "debit"
    channel = txn.channel or adapters.norm_channel(None, txn.description)
    result = get_predictor().predict_one(txn.description, amount, direction, channel)
    result["model_loaded"] = get_predictor().model_loaded
    result["disclaimer"] = config.DISCLAIMER
    return result


@router.post("/analyze")
def analyze(req: AnalyzeRequest):
    df = _to_frame(req.transactions)
    try:
        result = budget_engine.analyze(df, req.limits, req.limit_type, req.month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    result["transactions_received"] = len(req.transactions)
    result["transactions_used"] = int(len(df))
    return result


@router.post("/budget/check")
def budget_check(req: BudgetCheckRequest):
    df = _to_frame(req.transactions)
    try:
        return budget_engine.budget_check(df, req.limits, req.limit_type, req.month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))