"""
Educational Indian large-cap stock SCREEN (not a recommender).

Flow: universe -> cached daily prices (yfinance, .NS) -> risk numbers per stock (metrics.compute_series_metrics)
      -> band limits (hard filters) -> weighted percentile score -> sector cap -> picks with reasons.
The band can be LOWERED from the user's own savings rate ("capacity", not just "willingness").
Nothing here predicts prices or says buy/sell. All numbers come from code.

Refresh prices (needs internet, once in a while):   python -m src.phase3.stock_screen --refresh
Print the screen for every band from the cache:     python -m src.phase3.stock_screen
"""
from __future__ import annotations

import json
import math
import time
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl
from src.phase3 import metrics as M

DISCLAIMER = ("Educational screen based on historical price data. Not investment advice, not a recommendation to buy or "
              "sell any security, and not SEBI-registered advice. Past performance does not guarantee future returns.")

# (yfinance ticker, name, sector). Index membership changes: edit this list or data/stocks/universe.json.
UNIVERSE: List[dict] = [dict(ticker=t, name=n, sector=s) for t, n, s in [
    ("RELIANCE.NS", "Reliance Industries", "Oil & Gas"), ("ONGC.NS", "ONGC", "Oil & Gas"), ("BPCL.NS", "BPCL", "Oil & Gas"),
    ("COALINDIA.NS", "Coal India", "Mining"),
    ("TCS.NS", "TCS", "IT"), ("INFY.NS", "Infosys", "IT"), ("HCLTECH.NS", "HCL Technologies", "IT"),
    ("WIPRO.NS", "Wipro", "IT"), ("TECHM.NS", "Tech Mahindra", "IT"),
    ("HDFCBANK.NS", "HDFC Bank", "Banks"), ("ICICIBANK.NS", "ICICI Bank", "Banks"), ("SBIN.NS", "State Bank of India", "Banks"),
    ("KOTAKBANK.NS", "Kotak Mahindra Bank", "Banks"), ("AXISBANK.NS", "Axis Bank", "Banks"),
    ("BAJFINANCE.NS", "Bajaj Finance", "Financial services"),
    ("HINDUNILVR.NS", "Hindustan Unilever", "FMCG"), ("ITC.NS", "ITC", "FMCG"), ("NESTLEIND.NS", "Nestle India", "FMCG"),
    ("BRITANNIA.NS", "Britannia Industries", "FMCG"), ("TATACONSUM.NS", "Tata Consumer Products", "FMCG"),
    ("LT.NS", "Larsen & Toubro", "Capital goods"), ("BHARTIARTL.NS", "Bharti Airtel", "Telecom"),
    ("SUNPHARMA.NS", "Sun Pharma", "Pharma"), ("DRREDDY.NS", "Dr Reddy's Laboratories", "Pharma"), ("CIPLA.NS", "Cipla", "Pharma"),
    ("MARUTI.NS", "Maruti Suzuki", "Auto"), ("M&M.NS", "Mahindra & Mahindra", "Auto"), ("EICHERMOT.NS", "Eicher Motors", "Auto"),
    ("BAJAJ-AUTO.NS", "Bajaj Auto", "Auto"),
    ("TITAN.NS", "Titan Company", "Consumer discretionary"), ("ASIANPAINT.NS", "Asian Paints", "Consumer discretionary"),
    ("ULTRACEMCO.NS", "UltraTech Cement", "Materials"), ("GRASIM.NS", "Grasim Industries", "Materials"),
    ("TATASTEEL.NS", "Tata Steel", "Metals"), ("JSWSTEEL.NS", "JSW Steel", "Metals"), ("HINDALCO.NS", "Hindalco", "Metals"),
    ("POWERGRID.NS", "Power Grid", "Power"), ("NTPC.NS", "NTPC", "Power"), ("ADANIPORTS.NS", "Adani Ports", "Infrastructure"),
]]

# Hard limits per band (None = no limit) and score weights (they sum to 1). Documented, not learned.
BAND_RULES: Dict[str, dict] = {
    "Conservative":            dict(max_beta=0.80, max_vol=0.25, max_dd=0.30,
                                    weights=dict(low_vol=0.35, shallow_dd=0.35, sharpe=0.20, cagr_3y=0.10)),
    "Moderately Conservative": dict(max_beta=0.90, max_vol=0.28, max_dd=0.35,
                                    weights=dict(low_vol=0.30, shallow_dd=0.30, sharpe=0.25, cagr_3y=0.15)),
    "Moderate":                dict(max_beta=1.10, max_vol=0.32, max_dd=0.40,
                                    weights=dict(low_vol=0.20, shallow_dd=0.20, sharpe=0.30, cagr_3y=0.30)),
    "Moderately Aggressive":   dict(max_beta=1.30, max_vol=0.38, max_dd=0.50,
                                    weights=dict(low_vol=0.10, shallow_dd=0.10, sharpe=0.35, cagr_3y=0.45)),
    "Aggressive":              dict(max_beta=None, max_vol=None, max_dd=None,
                                    weights=dict(low_vol=0.05, shallow_dd=0.05, sharpe=0.35, cagr_3y=0.55)),
}
# (savings-rate below this %, highest band allowed). First match wins.
SAVINGS_CAPS = [(10.0, "Moderately Conservative"), (20.0, "Moderate")]
SECTOR_CAP = 2
ML_WEIGHT = 0.10     # share of the final score from the ML resilience estimate (rules keep 90%); experimental: walk-forward AUC was only 0.541
RF_DEFAULT = 0.065   # fallback risk-free proxy when the repo-rate series is unavailable


def load_universe() -> List[dict]:
    p = cfg.DATA_DIR / "stocks" / "universe.json"
    if p.exists():
        try:
            items = json.loads(p.read_text(encoding="utf-8"))
            ok = [dict(ticker=str(i["ticker"]), name=str(i.get("name", i["ticker"])), sector=str(i.get("sector", "Other")))
                  for i in items if isinstance(i, dict) and i.get("ticker")]
            if ok:
                return ok
        except Exception:  # noqa: BLE001
            pass
    return list(UNIVERSE)


def refresh_prices(tickers: Optional[List[str]] = None, pause: float = 1.0) -> Dict[str, str]:
    """Download (needs internet) and cache prices for the universe and the Nifty 50 index."""
    status = {}
    for t in [cfg.INDEX_TICKER] + (tickers or [u["ticker"] for u in load_universe()]):
        s, src = dl.download_yf(t, refresh=True)
        status[t] = f"{src}" + (f" ({len(s)} rows, last {s.index.max().date()})" if s is not None else "")
        print(f"  {t}: {status[t]}")
        if src == "live":
            time.sleep(pause)
    return status


def metrics_table(universe: Optional[List[dict]] = None, price_loader: Optional[Callable[[str], Optional[pd.Series]]] = None,
                  index: Optional[pd.Series] = None, rf_annual: Optional[float] = None) -> pd.DataFrame:
    universe = universe or load_universe()
    price_loader = price_loader or dl.load_yf_cached
    if index is None:
        index = dl.load_yf_cached(cfg.INDEX_TICKER)
    if index is None or not len(index):
        return pd.DataFrame()
    asof = pd.Timestamp(index.index.max())
    if rf_annual is None:
        try:
            rf_annual = float(dl.rf_asof(asof))
        except Exception:  # noqa: BLE001
            rf_annual = RF_DEFAULT
    rows = []
    for u in universe:
        s = price_loader(u["ticker"])
        row = dict(ticker=u["ticker"], name=u["name"], sector=u["sector"], has_data=s is not None and len(s) > 0)
        if row["has_data"]:
            row.update(M.compute_series_metrics(s, index, asof=asof, rf_annual=rf_annual))
        rows.append(row)
    return pd.DataFrame(rows)


def effective_band(band: str, savings_rate_pct: Optional[float]) -> tuple[str, List[str]]:
    """Lower the band when the user's own savings rate is thin. Never raises it."""
    order = cfg.BAND_ORDER
    if band not in order:
        raise ValueError(f"unknown band: {band}")
    if savings_rate_pct is None:
        return band, ["No income was recorded, so I could not check your savings rate and used your saved band as it is."]
    for limit, cap in SAVINGS_CAPS:
        if savings_rate_pct < limit:
            if order.index(band) > order.index(cap):
                return cap, [f"Your recorded savings rate is {savings_rate_pct:.1f}% (under {limit:.0f}%), so the band is capped at {cap}."]
            return band, []
    return band, []


def _pct_rank(s: pd.Series) -> pd.Series:
    return s.rank(pct=True, method="average") * 100.0


def screen(band: str, table: pd.DataFrame, n: int = 5, savings_rate_pct: Optional[float] = None,
           sector_cap: int = SECTOR_CAP, ml: Optional[pd.DataFrame] = None, ml_info: Optional[dict] = None) -> dict:
    """`ml` (optional): DataFrame indexed by ticker with `prob` and `drivers` from stock_ranker.predict_latest.
    The hard band limits always run first; the ML estimate only re-orders the stocks that passed them."""
    used, cap_reasons = effective_band(band, savings_rate_pct)
    rules = BAND_RULES[used]
    out = dict(band_requested=band, band_used=used, cap_reasons=cap_reasons,
               savings_rate_pct=None if savings_rate_pct is None else round(float(savings_rate_pct), 1),
               criteria=dict(max_beta=rules["max_beta"],
                             max_vol_pct=None if rules["max_vol"] is None else round(rules["max_vol"] * 100, 1),
                             max_drawdown_pct=None if rules["max_dd"] is None else round(rules["max_dd"] * 100, 1)),
               window_years=cfg.METRIC_WINDOW_YEARS, universe_size=int(len(table)), with_data=0, passing=0,
               picks=[], excluded={}, data_as_of=None, ml=dict(used=False), disclaimer=DISCLAIMER)
    if table is None or table.empty:
        return out
    t = table.copy()
    need = ["vol_ann", "beta", "max_drawdown", "sharpe", "cagr_3y"]
    exc = dict(no_data=0, short_history=0, stale_prices=0, no_beta=0, over_beta=0, over_volatility=0, over_drawdown=0)
    keep = []
    for _, r in t.iterrows():
        if not r.get("has_data", False):
            exc["no_data"] += 1; continue
        flags = str(r.get("flags", "") or "")
        if "insufficient_data" in flags or "risk_window_too_short" in flags or any(pd.isna(r.get(k)) for k in ("vol_ann", "max_drawdown")):
            exc["short_history"] += 1; continue
        if "stale_series" in flags:
            exc["stale_prices"] += 1; continue
        if pd.isna(r.get("beta")):
            exc["no_beta"] += 1; continue
        if pd.isna(r.get("sharpe")) or pd.isna(r.get("cagr_3y")):
            exc["short_history"] += 1; continue
        if rules["max_beta"] is not None and r["beta"] > rules["max_beta"]:
            exc["over_beta"] += 1; continue
        if rules["max_vol"] is not None and r["vol_ann"] > rules["max_vol"]:
            exc["over_volatility"] += 1; continue
        if rules["max_dd"] is not None and -r["max_drawdown"] > rules["max_dd"]:
            exc["over_drawdown"] += 1; continue
        keep.append(r)
    out["with_data"] = int(t["has_data"].sum())
    out["excluded"] = {k: v for k, v in exc.items() if v}
    if "last_date" in t.columns and t["last_date"].notna().any():
        out["data_as_of"] = str(pd.Timestamp(t["last_date"].dropna().max()).date())
    out["passing"] = len(keep)
    if not keep:
        return out
    k = pd.DataFrame(keep).reset_index(drop=True)
    w = rules["weights"]
    k["score"] = (w["low_vol"] * _pct_rank(-k["vol_ann"]) + w["shallow_dd"] * _pct_rank(k["max_drawdown"])
                  + w["sharpe"] * _pct_rank(k["sharpe"]) + w["cagr_3y"] * _pct_rank(k["cagr_3y"]))
    use_ml = ml is not None and len(ml) and all(t in ml.index for t in k["ticker"])
    if use_ml:
        k["prob"] = k["ticker"].map(ml["prob"]).astype(float)
        k["score"] = (1 - ML_WEIGHT) * k["score"] + ML_WEIGHT * _pct_rank(k["prob"])
        out["ml"] = dict(used=True, weight_pct=int(round(ML_WEIGHT * 100)), **(ml_info or {}))
    k = k.sort_values(["score", "ticker"], ascending=[False, True])
    per_sector: Dict[str, int] = {}
    for _, r in k.iterrows():
        if per_sector.get(r["sector"], 0) >= sector_cap:
            continue
        per_sector[r["sector"]] = per_sector.get(r["sector"], 0) + 1
        reasons = []
        if rules["max_beta"] is not None:
            reasons.append(f"beta {r['beta']:.2f}, within the {rules['max_beta']:.2f} limit")
        if rules["max_vol"] is not None:
            reasons.append(f"volatility {r['vol_ann'] * 100:.1f}%, within the {rules['max_vol'] * 100:.1f}% limit")
        if rules["max_dd"] is not None:
            reasons.append(f"worst fall {-r['max_drawdown'] * 100:.1f}%, within the {rules['max_dd'] * 100:.1f}% limit")
        if not reasons:
            reasons.append("this band sets no risk limits; ranked on return and Sharpe")
        out["picks"].append(dict(
            rank=len(out["picks"]) + 1, symbol=r["ticker"].replace(".NS", ""), name=r["name"], sector=r["sector"],
            score=round(float(r["score"]), 1), beta=round(float(r["beta"]), 2), vol_pct=round(float(r["vol_ann"]) * 100, 1),
            drawdown_pct=round(float(-r["max_drawdown"]) * 100, 1), cagr3y_pct=round(float(r["cagr_3y"]) * 100, 1),
            sharpe=round(float(r["sharpe"]), 2), reasons=reasons,
            resilience_pct=(round(float(r["prob"]) * 100, 1) if use_ml else None),
            drivers=(list(ml.loc[r["ticker"], "drivers"]) if use_ml else [])))
        if len(out["picks"]) >= n:
            break
    return out


def _ml_for_cache(table: pd.DataFrame):
    """Resilience estimates from the trained ranker, or (None, None) when no model has been trained yet."""
    try:
        from src.phase3 import stock_ranker as sr
        bundle = sr.load_bundle()
        if not bundle:
            return None, None
        prices = {t: dl.load_yf_cached(t) for t in table["ticker"]}
        prices = {k: v for k, v in prices.items() if v is not None}
        index = dl.load_yf_cached(cfg.INDEX_TICKER)
        ml = sr.predict_latest(prices, index, bundle)
        wf = bundle.get("walk_forward") or {}
        info = dict(horizon_days=bundle["horizon"], drawdown_limit_pct=round(bundle["dd_limit"] * 100),
                    trained_through=bundle["trained_through"], model=bundle["kind"],
                    walk_forward_auc=(round(wf["auc"], 3) if wf.get("auc") is not None else None))
        return ml, info
    except Exception:  # noqa: BLE001  (the screen must still work with rules only)
        return None, None


_INPUT_CACHE: dict = {"key": None, "value": None}


def _cache_key() -> tuple:
    """Changes whenever a cached price file, the universe override or the trained model changes (name, mtime, size)."""
    from pathlib import Path
    files = sorted(cfg.PROCESSED_DIR.glob("yf_*.csv"))
    files.append(cfg.DATA_DIR / "stocks" / "universe.json")
    try:
        from src.phase3 import stock_ranker as _sr
        files.append(Path(_sr.MODEL_PATH))
    except Exception:  # noqa: BLE001
        pass
    key = [id(metrics_table), id(_ml_for_cache)]
    for p in files:
        try:
            st = p.stat()
            key.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((p.name, 0, 0))
    return tuple(key)


def _cached_inputs():
    """(table, ml, info) for the screen. Recomputed only when the underlying files change, so every user's chat message
    does not re-read ~40 CSVs and re-score the model. The screen itself never mutates these objects."""
    key = _cache_key()
    if _INPUT_CACHE["key"] == key and _INPUT_CACHE["value"] is not None:
        return _INPUT_CACHE["value"]
    table = metrics_table()
    if table.empty:
        raise FileNotFoundError("No cached price data. Run once (needs internet): python -m src.phase3.stock_screen --refresh")
    ml, info = _ml_for_cache(table)
    _INPUT_CACHE.update(key=key, value=(table, ml, info))
    return table, ml, info


def screen_from_cache(band: str, n: int = 5, savings_rate_pct: Optional[float] = None) -> dict:
    table, ml, info = _cached_inputs()
    return screen(band, table, n=n, savings_rate_pct=savings_rate_pct, ml=ml, ml_info=info)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="download prices first (internet needed)")
    a = ap.parse_args()
    if a.refresh:
        refresh_prices()
    table = metrics_table()
    if table.empty:
        print("No cached prices. Run with --refresh on a machine with internet.")
        return
    for band in cfg.BAND_ORDER:
        r = screen(band, table)
        print(f"\n== {band}: {r['passing']} of {r['with_data']} pass (as of {r['data_as_of']})")
        for p in r["picks"]:
            print(f"  {p['rank']}. {p['symbol']:<12} score {p['score']:>5}  beta {p['beta']:.2f}  vol {p['vol_pct']}%  worst fall {p['drawdown_pct']}%")


if __name__ == "__main__":
    main()
