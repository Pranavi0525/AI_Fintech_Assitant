
"""
Per-asset risk/return metrics. Every function takes an `asof` date and uses ONLY data up to it
(no look-ahead). Short histories return NaN plus a flag; nothing is fabricated.

Metrics: CAGR 1y/3y/5y, annualised volatility, Sharpe, Sortino, max drawdown and beta vs NIFTY 50
(the last four over the most recent 3 years). Run:  python -m src.phase3.metrics
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl

METRIC_KEYS = ["n_obs", "first_date", "last_date", "history_years", "cagr_1y", "cagr_3y", "cagr_5y",
               "vol_ann", "sharpe", "sortino", "max_drawdown", "beta", "beta_obs", "beta_end", "rf_used", "flags"]


def _trim(s: pd.Series, asof: pd.Timestamp) -> pd.Series:
    s = s.dropna().sort_index()
    s = s[s.index <= asof]
    return s[s > 0]


def cagr_over(s: pd.Series, years: int):
    """(value, flag). NaN with a flag when history does not cover the window."""
    if len(s) < 2:
        return np.nan, "no_data"
    end_date = s.index[-1]
    target = end_date - pd.DateOffset(years=years)
    if s.index[0] > target + pd.Timedelta(days=cfg.HISTORY_TOLERANCE_DAYS):
        return np.nan, f"short_history_{years}y"
    before = s.loc[:target]
    start_date, start_px = (before.index[-1], before.iloc[-1]) if len(before) else (s.index[0], s.iloc[0])
    yrs = (end_date - start_date).days / 365.25
    if yrs < 0.5 * years:
        return np.nan, f"bad_span_{years}y"
    return float((s.iloc[-1] / start_px) ** (1.0 / yrs) - 1.0), ""


def compute_series_metrics(prices: pd.Series, index: Optional[pd.Series] = None,
                           asof=None, rf_annual: Optional[float] = None) -> Dict:
    asof = pd.Timestamp(asof) if asof is not None else pd.Timestamp(prices.dropna().index.max())
    s = _trim(prices, asof)
    out = {k: np.nan for k in METRIC_KEYS}
    out.update(n_obs=len(s), flags="")
    flags = []
    if len(s) < 30:
        out["flags"] = "insufficient_data"
        return out
    assert s.index.max() <= asof, "look-ahead guard failed"
    end = s.index[-1]
    out["first_date"], out["last_date"] = s.index[0], end
    out["history_years"] = (end - s.index[0]).days / 365.25
    if (asof - end).days > cfg.STALE_NAV_DAYS:
        flags.append("stale_series")
    for y in (1, 3, 5):
        v, f = cagr_over(s, y)
        out[f"cagr_{y}y"] = v
        if f:
            flags.append(f)
    w = s[s.index > end - pd.DateOffset(years=cfg.METRIC_WINDOW_YEARS)]
    w = w[w.index.dayofweek < 5]            # some liquid funds publish weekend NAVs; keep the 252-day convention
    r = w.pct_change().dropna()
    if rf_annual is None:
        rf_d = dl.rf_series(r.index).values / cfg.TRADING_DAYS     # rate in force on each day (past data only)
    else:
        rf_d = rf_annual / cfg.TRADING_DAYS
    out["rf_used"] = float(np.mean(rf_d) * cfg.TRADING_DAYS) if len(r) else dl.rf_asof(asof)
    if len(r) >= cfg.MIN_OBS_FOR_RISK:
        sd = r.std(ddof=1)
        ex = r - rf_d
        out["vol_ann"] = float(sd * np.sqrt(cfg.TRADING_DAYS))
        out["sharpe"] = float(ex.mean() / sd * np.sqrt(cfg.TRADING_DAYS)) if sd > 0 else np.nan
        dd = float(np.sqrt((np.minimum(ex, 0.0) ** 2).mean()) * np.sqrt(cfg.TRADING_DAYS))
        out["sortino"] = float(ex.mean() * cfg.TRADING_DAYS / dd) if dd > 0 else np.nan
        out["max_drawdown"] = float((w / w.cummax() - 1.0).min())
    else:
        flags.append("risk_window_too_short")
    if index is not None and len(index) and len(r) >= cfg.MIN_OBS_BETA:
        ix = index[index.index <= asof]
        joined = pd.concat([w.rename("f"), ix.rename("i")], axis=1, join="inner").dropna()
        jr = joined.pct_change().dropna()
        if len(jr) >= cfg.MIN_OBS_BETA and jr["i"].var() > 0:
            out["beta"] = float(jr["f"].cov(jr["i"]) / jr["i"].var())
            out["beta_obs"] = len(jr)
            out["beta_end"] = joined.index[-1]
            if (end - joined.index[-1]).days > 30:
                flags.append("beta_index_stale")
        else:
            flags.append("beta_unavailable")
    else:
        flags.append("beta_unavailable")
    out["flags"] = ";".join(flags)
    return out


def compute_all_metrics(price_df: pd.DataFrame, meta: pd.DataFrame, index: Optional[pd.Series],
                        asof, kind: str = "mutual_fund") -> pd.DataFrame:
    rows = []
    for code in price_df.columns:
        code = str(code)
        base = {"scheme_code": code, "kind": kind, "asof": pd.Timestamp(asof)}
        if code in meta.index:
            for c in ("scheme_name", "amc", "bucket", "asset_class"):
                if c in meta.columns:
                    base[c] = meta.at[code, c]
        base.update(compute_series_metrics(price_df[code], index, asof))
        rows.append(base)
    return pd.DataFrame(rows)


def portfolio_history_stats(weights: Dict[str, float], prices: pd.DataFrame, asof, years: int = 5) -> Dict:
    """Constant-mix (daily rebalanced) composite of the given funds over the common recent window."""
    asof = pd.Timestamp(asof)
    codes = [c for c in weights if c in prices.columns]
    if not codes:
        return {"available": False, "reason": "no price history for the recommended funds"}
    w = pd.Series({c: weights[c] for c in codes})
    w = w / w.sum()
    px = prices[codes].copy()
    px = px[px.index.dayofweek < 5]
    px = px[px.index <= asof].ffill(limit=cfg.MAX_FFILL_DAYS)
    px = px[px.index > px.index.max() - pd.DateOffset(years=years)].dropna()
    if len(px) < cfg.MIN_OBS_FOR_RISK:
        return {"available": False, "reason": f"only {len(px)} common observations (need {cfg.MIN_OBS_FOR_RISK})"}
    pr = (px.pct_change().dropna() * w).sum(axis=1)
    yrs = (px.index[-1] - px.index[0]).days / 365.25
    return {"available": True, "cagr": float((1 + pr).prod() ** (1 / yrs) - 1),
            "vol": float(pr.std(ddof=1) * np.sqrt(cfg.TRADING_DAYS)), "years": round(yrs, 2),
            "start": px.index[0], "end": px.index[-1], "n_obs": int(len(pr)),
            "method": "constant-mix daily-rebalanced composite of the recommended funds (historical, illustrative)"}


def compute_other_assets(index: pd.Series, asof) -> pd.DataFrame:
    """Index, gold ETF and the optional stock examples from the yfinance cache (educational only)."""
    rows = []
    items = [("NIFTY 50 index", cfg.INDEX_TICKER, "index"), ("GOLDBEES (gold ETF)", cfg.GOLD_TICKER, "gold_etf")]
    items += [(t, t, "stock_example") for t in cfg.YF_STOCK_TICKERS]
    for name, ticker, kind in items:
        s = index if kind == "index" else dl.load_yf_cached(ticker)
        if s is None or not len(s):
            continue
        m = compute_series_metrics(s, index, asof)
        rows.append({"scheme_code": ticker, "scheme_name": name, "kind": kind, "asof": pd.Timestamp(asof), **m})
    return pd.DataFrame(rows)


def main() -> None:
    from src.phase3.fund_universe import load_universe
    cfg.ensure_dirs()
    print("=" * 78)
    print("PHASE 3 - ASSET METRICS")
    print("=" * 78)
    uni = load_universe()
    print(f"Universe: {len(uni)} funds. Loading NAV history (cache first, mfapi.in if stale)...")
    prices, status = dl.load_fund_prices(uni["scheme_code"].tolist())
    if prices.empty:
        print("No NAV history available (offline and no cache). Run once with internet access.")
        return
    index, info = dl.load_index_series(verbose=True)
    asof = prices.index.max()
    if info["last_date"] and (asof - pd.Timestamp(info["last_date"])).days > 30:
        print(f"  WARNING: index ends {info['last_date']} but NAVs run to {asof.date()}. "
              f"Beta uses the overlap only. Fix: python -m src.phase3.data_loader --refresh-yf")
    print(f"As-of date: {asof.date()} | risk-free: {dl.rf_description()}")
    meta = uni.set_index("scheme_code")
    funds = compute_all_metrics(prices, meta, index, asof)
    others = compute_other_assets(index, asof)
    allm = pd.concat([funds, others], ignore_index=True)
    allm.to_csv(cfg.METRICS_CSV, index=False)
    show = ["scheme_code", "scheme_name", "bucket", "history_years", "cagr_1y", "cagr_3y", "cagr_5y",
            "vol_ann", "sharpe", "sortino", "max_drawdown", "beta"]
    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 30)
    pd.set_option("display.max_colwidth", 38)
    view = funds[show].copy()
    for c in ("cagr_1y", "cagr_3y", "cagr_5y", "vol_ann", "max_drawdown"):
        view[c] = (view[c] * 100).round(1)
    print("\nMutual-fund metrics (percent columns in %):")
    print(view.round(2).to_string(index=False))
    flagged = funds[funds["flags"].fillna("") != ""]
    print(f"\nFunds with data flags: {len(flagged)} (see 'flags' column in the CSV; NaN means 'not computable', never estimated)")
    if dl.SKIPPED:
        print("Skipped:")
        for x in dl.SKIPPED:
            print("  -", x)
    print(f"\nSaved: {cfg.METRICS_CSV}")
    print(cfg.DISCLAIMER)


if __name__ == "__main__":
    main()
