
"""
Maps a risk band to asset-class targets (config.ALLOCATION_TABLE), ranks funds inside each class
with a documented weighted percentile rank, and builds 3-5 picks per class with weights summing to 100.
A mean-variance allocation is available as a labelled COMPARISON only.

Run:  python -m src.phase3.allocation
     (prints all five bands, saves JSON + joblib artifact)
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.covariance import LedoitWolf

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl
from src.phase3 import metrics as M
from src.phase3.fund_universe import load_universe


REQUIRED = ["cagr_3y", "sharpe", "sortino", "max_drawdown"]

METRIC_LABELS = {
    "sharpe": "Sharpe",
    "cagr_3y": "3y CAGR",
    "max_drawdown": "drawdown",
    "sortino": "Sortino"
}


@dataclass
class Context:
    universe: pd.DataFrame
    prices: pd.DataFrame
    index: pd.Series
    index_info: dict
    metrics: pd.DataFrame
    asof: pd.Timestamp
    price_status: dict

    @property
    def data_as_of(self) -> str:
        return str(self.asof.date())


def load_context(
    prefer_cache: bool = True,
    recompute_metrics: bool = False
) -> Context:

    universe = load_universe()

    prices, status = dl.load_fund_prices(
        universe["scheme_code"].tolist(),
        prefer_cache=prefer_cache,
        verbose=False
    )

    if prices.empty:
        raise RuntimeError(
            "No NAV history available (no cache and mfapi.in unreachable). "
            "Run python -m src.phase3.metrics once with internet access."
        )

    index, info = dl.load_index_series()

    asof = prices.index.max()

    metrics = None

    if not recompute_metrics and cfg.METRICS_CSV.exists():
        try:
            m = pd.read_csv(
                cfg.METRICS_CSV,
                dtype={"scheme_code": str},
                parse_dates=["asof", "first_date", "last_date", "beta_end"]
            )

            m = m[m["kind"] == "mutual_fund"].copy()

            if len(m) and pd.Timestamp(m["asof"].iloc[0]) == asof:
                metrics = m

        except Exception:
            metrics = None

    if metrics is None:
        metrics = M.compute_all_metrics(
            prices,
            universe.set_index("scheme_code"),
            index,
            asof
        )

        metrics["flags"] = (
            metrics["flags"].astype("string").fillna("")
        )

    return Context(
        universe,
        prices,
        index,
        info,
        metrics.reset_index(drop=True),
        asof,
        status
    )


@lru_cache(maxsize=1)
def get_context() -> Context:
    return load_context()


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

def _pct(x, d=1) -> str:
    return "n/a" if pd.isna(x) else f"{x * 100:.{d}f}%"


def _num(x, d=2) -> str:
    return "n/a" if pd.isna(x) else f"{x:.{d}f}"


def eligible_mask(m: pd.DataFrame) -> pd.Series:
    """
    A fund is eligible when all required metrics are available
    and its NAV series is not marked stale.
    """

    ok = m[REQUIRED].notna().all(axis=1)

    flags = m["flags"].astype("string").fillna("")

    return ok & ~flags.str.contains("stale_series")


def _round_to_total(
    vals,
    total: float = 100.0,
    step: float = 0.1
) -> List[float]:

    units = np.array(vals, dtype=float) / step

    base = np.floor(units + 1e-9)

    rem = int(round(total / step - base.sum()))

    order = np.argsort(
        -(units - base),
        kind="stable"
    )

    for i in order[:max(rem, 0)]:
        base[i] += 1

    return [
        round(float(x) * step, 1)
        for x in base
    ]


# -----------------------------------------------------------------------------
# Fund scoring and ranking
# -----------------------------------------------------------------------------

def _score(pool: pd.DataFrame) -> pd.DataFrame:

    c = pool.sort_values("scheme_code").copy()

    total_w = sum(cfg.RANK_WEIGHTS.values())

    score = 0.0

    for col, w in cfg.RANK_WEIGHTS.items():

        # Higher is better for all four metrics.
        score = score + w * c[col].rank(
            pct=True,
            method="average"
        )

    c["score"] = 100.0 * score / total_w

    c = c.sort_values(
        ["score", "scheme_code"],
        ascending=[False, True]
    )

    c["rank"] = np.arange(1, len(c) + 1)

    return c


def _reason(
    r: pd.Series,
    rank: int,
    n: int,
    asof: pd.Timestamp
) -> str:

    wtxt = ", ".join(
        f"{METRIC_LABELS.get(k, k)} {int(round(v * 100))}%"
        for k, v in cfg.RANK_WEIGHTS.items()
    )

    return (
        f"{r['scheme_name']} "
        f"[{str(r['bucket']).replace('_', ' ')}]: "
        f"3-year CAGR {_pct(r['cagr_3y'])}, "
        f"Sharpe {_num(r['sharpe'])}, "
        f"Sortino {_num(r['sortino'])}, "
        f"max drawdown {_pct(r['max_drawdown'])}, "
        f"volatility {_pct(r['vol_ann'])}, "
        f"beta vs NIFTY 50 {_num(r['beta'])}. "
        f"Ranked #{rank} of {n} eligible {r['asset_class']} funds "
        f"(composite score {r['score']:.0f}/100; "
        f"metric weights: {wtxt}). "
        f"Direct-growth plan (lower cost than regular; "
        f"no expense-ratio data in the source files). "
        f"NAV history to {asof.date()}, "
        f"risk-free {_pct(r['rf_used'], 2)}."
    )


def _pick_class(
    ac: str,
    band: str,
    m: pd.DataFrame,
    elig: pd.Series
):

    notes: List[str] = []

    pool = m[(m["asset_class"] == ac) & elig]

    mix = None

    if ac == "equity":

        mix = cfg.EQUITY_BUCKET_MIX[band]

        pool = pool[pool["bucket"].isin(list(mix))]

    n_elig = len(pool)

    if n_elig == 0:

        notes.append(
            f"No eligible {ac} funds "
            f"(need >=3 years of fresh NAV history); "
            f"its weight was redistributed."
        )

        return [], 0, notes

    scored = _score(pool)

    target_n = cfg.FUNDS_PER_CLASS[ac]

    chosen: List[int] = []

    if mix:

        for b in sorted(
            mix,
            key=lambda k: (-mix[k], k)
        ):

            sub = scored[scored["bucket"] == b]

            if len(sub):

                chosen.append(sub.index[0])

            else:

                notes.append(
                    f"No eligible '{b}' fund for the {band} equity mix; "
                    f"its share went to the other buckets."
                )

    for i in scored.index:

        if len(chosen) >= target_n:
            break

        if i not in chosen:
            chosen.append(i)

    if len(chosen) < cfg.MIN_FUNDS_PER_CLASS:

        notes.append(
            f"Only {len(chosen)} eligible {ac} fund(s) available "
            f"(target is 3-5)."
        )

    sel = scored.loc[chosen].sort_values(
        ["score", "scheme_code"],
        ascending=[False, True]
    )

    if mix:

        cnt = sel["bucket"].value_counts()

        shares = {
            b: mix[b]
            for b in cnt.index
        }

        tot = sum(shares.values())

        within = [
            shares[b] / tot / cnt[b]
            for b in sel["bucket"]
        ]

    else:

        raw = np.arange(
            len(sel),
            0,
            -1,
            dtype=float
        )

        within = list(raw / raw.sum())

    items = [
        dict(
            row=sel.loc[i],
            within=w,
            rank=int(sel.loc[i, "rank"])
        )
        for i, w in zip(sel.index, within)
    ]

    return items, n_elig, notes


# -----------------------------------------------------------------------------
# Portfolio construction
# -----------------------------------------------------------------------------

def build_portfolio(
    band: str,
    metrics: pd.DataFrame
) -> Dict:
    """
    Pure function: uses only the metrics table passed in
    (so backtests can pass as-of-date metrics).
    """

    if band not in cfg.ALLOCATION_TABLE:

        raise ValueError(
            f"Unknown band '{band}'. Use one of {cfg.BAND_ORDER}"
        )

    m = metrics.copy().reset_index(drop=True)

    m["scheme_code"] = m["scheme_code"].astype(str)

    # Fix Pandas dtype warning when filling missing flags.
    m["flags"] = (
        m["flags"].astype("string").fillna("")
    )

    elig = eligible_mask(m)

    target = cfg.ALLOCATION_TABLE[band]

    picks_by, n_by, notes = {}, {}, []

    for ac in cfg.ASSET_CLASSES:

        picks_by[ac], n_by[ac], cn = _pick_class(
            ac,
            band,
            m,
            elig
        )

        notes += cn

    empty = [
        ac
        for ac in cfg.ASSET_CLASSES
        if not picks_by[ac]
    ]

    live_total = sum(
        target[ac]
        for ac in cfg.ASSET_CLASSES
        if ac not in empty
    )

    if live_total == 0:

        return {
            "band": band,
            "picks": [],
            "class_weights_target": target,
            "class_weights_applied": {},
            "notes": notes + ["No eligible funds at all."],
            "n_eligible": n_by
        }

    applied = {
        ac: (
            0.0
            if ac in empty
            else target[ac] * 100.0 / live_total
        )
        for ac in cfg.ASSET_CLASSES
    }

    if empty:

        notes.append(
            f"Classes without eligible funds: {empty}. "
            f"Remaining classes were scaled up proportionally."
        )

    flat = [
        (ac, it)
        for ac in cfg.ASSET_CLASSES
        for it in picks_by[ac]
    ]

    wts = _round_to_total(
        [
            applied[ac] * it["within"]
            for ac, it in flat
        ]
    )

    asof = (
        pd.Timestamp(m["asof"].iloc[0])
        if "asof" in m.columns and m["asof"].notna().any()
        else pd.Timestamp.today()
    )

    picks = []

    for (ac, it), w in zip(flat, wts):

        r = it["row"]

        picks.append(
            dict(
                scheme_code=r["scheme_code"],
                scheme_name=r["scheme_name"],
                amc=r.get("amc"),
                asset_class=ac,
                bucket=r["bucket"],
                weight_pct=w,
                class_target_pct=target[ac],
                within_class_pct=round(it["within"] * 100, 1),
                rank_in_class=it["rank"],
                n_eligible_in_class=n_by[ac],
                score=round(float(r["score"]), 1),
                cagr_1y=r["cagr_1y"],
                cagr_3y=r["cagr_3y"],
                cagr_5y=r["cagr_5y"],
                vol_ann=r["vol_ann"],
                sharpe=r["sharpe"],
                sortino=r["sortino"],
                max_drawdown=r["max_drawdown"],
                beta=r["beta"],
                flags=r["flags"],
                reason=_reason(
                    r,
                    it["rank"],
                    n_by[ac],
                    asof
                )
            )
        )

    return {
        "band": band,
        "picks": picks,
        "class_weights_target": target,
        "class_weights_applied": {
            k: round(v, 1)
            for k, v in applied.items()
        },
        "notes": notes,
        "n_eligible": n_by
    }


# -----------------------------------------------------------------------------
# Mean-variance comparison + equity sleeve
# -----------------------------------------------------------------------------

def mean_variance_comparison(
    codes: List[str],
    prices: pd.DataFrame,
    asof
) -> Dict:
    """
    COMPARISON ONLY:
    long-only max-Sharpe and min-variance over the picked funds
    using Ledoit-Wolf covariance.
    """

    label = (
        "COMPARISON ONLY - not the recommendation. "
        "Uses historical means (noisy) and ignores the band's "
        "target asset mix, so it can be far more concentrated "
        "in one asset class."
    )

    codes = [
        c
        for c in codes
        if c in prices.columns
    ]

    if len(codes) < 3:

        return {
            "available": False,
            "label": label,
            "reason": "fewer than 3 funds with price history"
        }

    # FIX: Initialize px before using it.
    px = prices[codes].copy()

    # Keep weekdays only.
    px = px[px.index.dayofweek < 5]

    # Keep prices up to the requested as-of date.
    px = px[
        px.index <= pd.Timestamp(asof)
    ].ffill(
        limit=cfg.MAX_FFILL_DAYS
    )

    # Restrict the data to the configured historical window.
    px = px[
        px.index > px.index.max() - pd.DateOffset(
            years=cfg.METRIC_WINDOW_YEARS
        )
    ].dropna()

    if len(px) < cfg.MIN_OBS_FOR_RISK:

        return {
            "available": False,
            "label": label,
            "reason": f"only {len(px)} common observations"
        }

    rets = px.pct_change().dropna()

    mu = rets.mean().values * cfg.TRADING_DAYS

    cov = (
        LedoitWolf()
        .fit(rets.values)
        .covariance_
        * cfg.TRADING_DAYS
    )

    rf = dl.rf_asof(asof)

    n = len(codes)

    cap = max(
        cfg.MV_MAX_WEIGHT,
        1.0 / n + 0.05
    )

    cons = (
        {
            "type": "eq",
            "fun": lambda w: w.sum() - 1.0
        },
    )

    bounds = [
        (0.0, cap)
        for _ in range(n)
    ]

    x0 = np.full(
        n,
        1.0 / n
    )

    def neg_sharpe(w):

        v = float(
            np.sqrt(w @ cov @ w)
        )

        return (
            1e6
            if v <= 0
            else -(float(w @ mu) - rf) / v
        )

    def summarise(w):

        v = float(
            np.sqrt(w @ cov @ w)
        )

        return dict(
            weights_pct={
                c: round(float(x) * 100, 1)
                for c, x in zip(codes, w)
            },
            expected_return_pct=round(
                float(w @ mu) * 100,
                2
            ),
            volatility_pct=round(
                v * 100,
                2
            ),
            sharpe=(
                round(
                    (float(w @ mu) - rf) / v,
                    2
                )
                if v > 0
                else None
            )
        )

    r1 = minimize(
        neg_sharpe,
        x0,
        method="SLSQP",
        bounds=bounds,
        constraints=cons
    )

    r2 = minimize(
        lambda w: float(w @ cov @ w),
        x0,
        method="SLSQP",
        bounds=bounds,
        constraints=cons
    )

    return {
        "available": True,
        "label": label,
        "window": (
            f"{px.index[0].date()} "
            f"to {px.index[-1].date()}"
        ),
        "per_fund_cap_pct": round(cap * 100, 1),
        "max_sharpe": {
            **summarise(r1.x),
            "converged": bool(r1.success)
        },
        "min_variance": {
            **summarise(r2.x),
            "converged": bool(r2.success)
        }
    }


def equity_sleeve_example(
    asof,
    index: Optional[pd.Series]
) -> Dict:

    items = []

    for t in cfg.YF_STOCK_TICKERS:

        s = dl.load_yf_cached(t)

        if s is None:
            continue

        m = M.compute_series_metrics(
            s,
            index,
            asof
        )

        items.append(
            dict(
                ticker=t,
                cagr_3y=m["cagr_3y"],
                vol_ann=m["vol_ann"],
                sharpe=m["sharpe"],
                max_drawdown=m["max_drawdown"],
                beta=m["beta"],
                flags=m["flags"]
            )
        )

    note = (
        "EDUCATIONAL EXAMPLE of how a direct-equity sleeve could be analysed. "
        "These are NOT recommendations, carry no weights, and single stocks "
        "are far riskier than diversified funds."
    )

    if not items:

        note += (
            " No stock data is cached "
            "(run: python -m src.phase3.data_loader --refresh-yf)."
        )

    return {
        "note": note,
        "examples": items
    }


# -----------------------------------------------------------------------------
# Recommendation
# -----------------------------------------------------------------------------

def portfolio_stats_for_band(
    band: str,
    ctx: Context
) -> Dict:

    pf = build_portfolio(
        band,
        ctx.metrics
    )

    weights = {
        p["scheme_code"]: p["weight_pct"] / 100.0
        for p in pf["picks"]
    }

    return {
        "portfolio": pf,
        "stats": M.portfolio_history_stats(
            weights,
            ctx.prices,
            ctx.asof
        )
    }


def recommend(
    band: str,
    ctx: Context,
    include_mean_variance: bool = False,
    include_equity_sleeve: bool = False
) -> Dict:

    res = portfolio_stats_for_band(
        band,
        ctx
    )

    pf, stats = res["portfolio"], res["stats"]

    out = {
        "band": band,

        "allocation": [
            dict(
                asset_class=ac,
                target_pct=cfg.ALLOCATION_TABLE[band][ac],
                applied_pct=pf["class_weights_applied"].get(ac)
            )
            for ac in cfg.ASSET_CLASSES
        ],

        "allocation_rationale": cfg.ALLOCATION_RATIONALE[band],

        "equity_bucket_mix": cfg.EQUITY_BUCKET_MIX[band],

        "funds": pf["picks"],

        "weights_sum_pct": round(
            sum(p["weight_pct"] for p in pf["picks"]),
            1
        ),

        "portfolio_historical_stats": stats,

        "ranking_method": {
            "weights": cfg.RANK_WEIGHTS,
            "how": (
                "percentile rank inside the asset class "
                "(among allowed buckets), weighted sum scaled 0-100; "
                "equity takes the best fund of each allowed bucket first"
            )
        },

        "notes": pf["notes"],

        "risk_free": dl.rf_description(),

        "data_as_of": ctx.data_as_of,

        "data_sources": {
            "nav_history": {
                str(k): int(v)
                for k, v in pd.Series(
                    ctx.price_status
                ).value_counts().items()
            },
            "index": ctx.index_info
        }
    }

    if include_mean_variance:

        out["mean_variance_comparison"] = mean_variance_comparison(
            [
                p["scheme_code"]
                for p in pf["picks"]
            ],
            ctx.prices,
            ctx.asof
        )

    if include_equity_sleeve:

        out["equity_sleeve_example"] = equity_sleeve_example(
            ctx.asof,
            ctx.index
        )

    out["disclaimer"] = cfg.DISCLAIMER

    return out


# -----------------------------------------------------------------------------
# Save artifacts
# -----------------------------------------------------------------------------

def save_artifacts(
    ctx: Context,
    recs: Dict[str, Dict]
) -> None:

    import joblib

    cfg.ensure_dirs()

    joblib.dump(
        {
            "rank_weights": cfg.RANK_WEIGHTS,
            "allocation_table": cfg.ALLOCATION_TABLE,
            "equity_bucket_mix": cfg.EQUITY_BUCKET_MIX,
            "universe_codes": ctx.universe["scheme_code"].tolist(),
            "data_as_of": ctx.data_as_of,
            "seed": cfg.SEED,
            "disclaimer": cfg.DISCLAIMER
        },
        cfg.RECOMMENDER_ARTIFACT
    )

    cfg.RECOMMENDATIONS_JSON.write_text(
        json.dumps(
            cfg.to_jsonable(recs),
            indent=2
        ),
        encoding="utf-8"
    )


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------

def main() -> None:

    print("=" * 78)

    print(
        "PHASE 3 - ALLOCATION & FUND RANKING (all bands)"
    )

    print("=" * 78)

    ctx = load_context(
        prefer_cache=False
    )

    print(
        f"Data as of {ctx.data_as_of} | "
        f"{len(ctx.universe)} funds in universe | "
        f"risk-free: {dl.rf_description()}"
    )

    recs = {}

    for band in cfg.BAND_ORDER:

        r = recommend(
            band,
            ctx,
            include_mean_variance=True
        )

        recs[band] = r

        print(
            f"\n--- {band} --- "
            f"target {cfg.ALLOCATION_TABLE[band]} | "
            f"weights sum {r['weights_sum_pct']}"
        )

        for p in r["funds"]:

            print(
                f"  {p['weight_pct']:>5.1f}%  "
                f"{p['asset_class']:<7} "
                f"{p['scheme_code']}  "
                f"{p['scheme_name'][:58]}"
            )

        for n in r["notes"]:
            print("  note:", n)

    save_artifacts(
        ctx,
        recs
    )

    print(
        f"\nSaved: {cfg.RECOMMENDATIONS_JSON}"
        f"\nSaved: {cfg.RECOMMENDER_ARTIFACT}"
    )

    print(cfg.DISCLAIMER)


if __name__ == "__main__":
    main()
