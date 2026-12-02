"""
Phase 3 API router (no prefix, so the standalone app serves /risk-profile etc.).
Mount elsewhere with a prefix to avoid path clashes with other phases.
Every response carries `disclaimer` and `data_as_of`.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl
from src.phase3 import metrics as M
from src.phase3.allocation import get_context, portfolio_stats_for_band, recommend
from src.phase3.goal_planner import plan_goal
from src.phase3.risk_profile import get_questionnaire, score_answers

router = APIRouter(tags=["Phase 3 - Investment recommendations (educational)"])


class RiskAnswers(BaseModel):
    age: str
    income_stability: str
    dependents: str
    horizon: str
    goal: str
    loss_tolerance: str
    experience: str
    emergency_fund: str


class RecommendRequest(BaseModel):
    answers: Optional[RiskAnswers] = None
    band: Optional[str] = None
    include_mean_variance: bool = False
    include_equity_sleeve_example: bool = False


class GoalPlanRequest(BaseModel):
    goal_amount: float = Field(gt=0)
    years: float = Field(gt=0, le=50)
    current_savings: float = Field(default=0, ge=0)
    monthly_sip: float = Field(default=0, ge=0)
    band: Optional[str] = None
    annual_return_pct: Optional[float] = None
    annual_volatility_pct: Optional[float] = Field(default=None, ge=0)


def _dump(model) -> dict:
    return model.model_dump() if hasattr(model, "model_dump") else model.dict()


def _ctx():
    try:
        return get_context()
    except FileNotFoundError as exc:
        raise HTTPException(503, f"{exc}")
    except Exception as exc:
        raise HTTPException(503, f"Market data not ready: {exc}")


def _safe_asof() -> str:
    try:
        return get_context().data_as_of
    except Exception:
        pass
    try:
        m = pd.read_csv(cfg.METRICS_CSV, usecols=["asof"])
        return str(pd.to_datetime(m["asof"]).max().date())
    except Exception:
        return "n/a (this endpoint uses no market data; build data first with python -m src.phase3.metrics)"


def _wrap(payload: dict, data_as_of: Optional[str] = None) -> dict:
    out = dict(payload)
    out["data_as_of"] = data_as_of or _safe_asof()
    out["disclaimer"] = cfg.DISCLAIMER
    return cfg.to_jsonable(out)


def _match_band(band: str) -> str:
    for b in cfg.BAND_ORDER:
        if b.lower() == band.strip().lower():
            return b
    raise HTTPException(422, f"Unknown band '{band}'. Use one of {cfg.BAND_ORDER}")


@router.get("/risk-questions")
def risk_questions():
    return _wrap({"questions": get_questionnaire(), "bands": [dict(name=n, min_score=lo, max_score=hi) for n, lo, hi in cfg.RISK_BANDS]})


@router.post("/risk-profile")
def risk_profile(body: RiskAnswers):
    try:
        res = score_answers(_dump(body))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return _wrap(res)


@router.post("/recommend")
def recommend_endpoint(body: RecommendRequest):
    profile = None
    if body.answers is not None:
        try:
            profile = score_answers(_dump(body.answers))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        band = profile["band"]
    elif body.band:
        band = _match_band(body.band)
    else:
        raise HTTPException(422, "Provide either 'answers' or 'band'.")
    ctx = _ctx()
    rec = recommend(band, ctx, body.include_mean_variance, body.include_equity_sleeve_example)
    rec["risk_profile"] = profile
    rec["band_source"] = "questionnaire answers" if profile else "band supplied by caller"
    return _wrap(rec, ctx.data_as_of)


@router.post("/goal-plan")
def goal_plan(body: GoalPlanRequest):
    ctx_asof = None
    ret, vol, basis = None, None, None
    if body.annual_return_pct is not None:
        ret, basis = body.annual_return_pct / 100.0, "caller-supplied return"
    if body.annual_volatility_pct is not None:
        vol = body.annual_volatility_pct / 100.0
    if (ret is None or vol is None):
        if not body.band:
            raise HTTPException(422, "Provide 'band' or both annual_return_pct and annual_volatility_pct.")
        band = _match_band(body.band)
        ctx = _ctx()
        ctx_asof = ctx.data_as_of
        st = portfolio_stats_for_band(band, ctx)["stats"]
        if not st.get("available"):
            raise HTTPException(503, f"Portfolio history not available: {st.get('reason')}")
        ret = st["cagr"] if ret is None else ret
        vol = st["vol"] if vol is None else vol
        basis = f"historical {band} mix {st['start'].date()} to {st['end'].date()} ({st['method']})"
    try:
        plan = plan_goal(body.goal_amount, body.years, body.current_savings, body.monthly_sip, ret, vol)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    plan["assumption_basis"] = basis
    return _wrap(plan, ctx_asof)


@router.get("/fund/{scheme_code}")
def fund(scheme_code: str):
    ctx = _ctx()
    row = ctx.metrics[ctx.metrics["scheme_code"] == scheme_code]
    if len(row):
        rec, in_uni = row.iloc[0].to_dict(), True
        rec["source"] = "precomputed universe metrics"
    else:
        s, src, meta = dl.fetch_mfapi(scheme_code, max_age_days=1e9)
        if s is None:
            raise HTTPException(404, f"No NAV history for scheme {scheme_code} (not in universe, and mfapi.in/cache unavailable).")
        rec = M.compute_series_metrics(s, ctx.index, s.index.max())
        rec.update(scheme_code=scheme_code, scheme_name=(meta or {}).get("scheme_name"), category=(meta or {}).get("scheme_category"),
                   source=f"computed on demand from mfapi.in data ({src})")
        in_uni = False
    return _wrap({"in_recommendation_universe": in_uni, "fund": rec,
                  "metric_window": f"{cfg.METRIC_WINDOW_YEARS} years for volatility/Sharpe/Sortino/drawdown/beta",
                  "risk_free": dl.rf_description()}, ctx.data_as_of)


@router.get("/market-snapshot")
def market_snapshot():
    snap = dl.market_snapshot()
    dates = [snap[k]["date"] for k in ("index", "gold_etf") if snap.get(k)]
    return _wrap(snap, max(dates) if dates else "n/a (nothing cached)")


class StockScreenRequest(BaseModel):
    band: str
    n: int = Field(default=5, ge=1, le=10)
    savings_rate_pct: Optional[float] = Field(default=None, ge=-1000, le=100)


@router.post("/screen-stocks")
def screen_stocks(req: StockScreenRequest):
    """Educational Indian large-cap stock SCREEN for a risk band (optionally lowered by the user's savings rate).
    Reads cached prices only; run `python -m src.phase3.stock_screen --refresh` once to download them."""
    from src.phase3 import stock_screen as ss
    if req.band not in cfg.BAND_ORDER:
        raise HTTPException(422, f"band must be one of {cfg.BAND_ORDER}")
    try:
        return ss.screen_from_cache(req.band, n=req.n, savings_rate_pct=req.savings_rate_pct)
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc))
