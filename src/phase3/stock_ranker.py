"""
ML "resilience" ranker for the stock screen (LightGBM, walk-forward evaluated, per-stock explanations).

QUESTION THE MODEL ANSWERS (not "which stock will go up"):
    "Looking at this stock's recent behaviour, how likely is it that its worst peak-to-trough fall over the NEXT
     12 months stays shallower than 20%?"          -> a probability between 0 and 1 (the "resilience estimate")

WHY THIS TARGET: it is the honest version of "stocks that don't fall much". It does not predict prices.
THE RULES STAY IN CHARGE: hard risk limits per band (stock_screen.BAND_RULES) still filter first; this model only
re-orders the stocks that already passed. It can never let a too-risky stock through.

NO LOOK-AHEAD: features at date t use prices up to t only. A training row is used only if its 12-month label was
fully known before the test period began (purge gap = horizon). Folds move forward in time.
KNOWN LIMIT (written into the report): the universe is today's large caps, so delisted/fallen stocks are missing
(survivorship bias) and the numbers look better than a live run would.

Train + evaluate (needs the cached prices from `python -m src.phase3.stock_screen --refresh`):
    python -m src.phase3.stock_ranker --train            (add --mlflow to log the run)
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl

HORIZON = 252            # trading days ahead (about 12 months)
DD_LIMIT = 0.20          # label = 1 when the worst fall over the horizon is shallower than this
STEP = 21                # one sample per stock per month
WARMUP = 252             # need a year of history before the first sample
TEST_DAYS = 126          # each walk-forward test window is about 6 months
MIN_TRAIN_ROWS = 400
MIN_TRAIN_SPAN = 504     # at least ~2 years of labelled history before the first test window
MODEL_PATH = cfg.MODELS_DIR / "stock_ranker.joblib"
REPORT_PATH = cfg.REPORTS_DIR / "stock_ranker_eval.json"

FEATURES = ["mom_6m", "mom_12m_ex1m", "rel_mom_6m", "vol_3m", "vol_1y", "beta_1y", "dd_1y", "down_dev_1y", "dist_52w_high"]
LABELS = {
    "mom_6m": "6-month price trend", "mom_12m_ex1m": "12-month price trend", "rel_mom_6m": "6-month trend vs Nifty",
    "vol_3m": "3-month volatility", "vol_1y": "1-year volatility", "beta_1y": "sensitivity to the market (beta)",
    "dd_1y": "worst fall in the last year", "down_dev_1y": "size of down days", "dist_52w_high": "distance below its 1-year high",
}


# ---------------------------------------------------------------------------------------- features and labels
def _features_at(p: np.ndarray, m: np.ndarray, t: int) -> Optional[dict]:
    """Features for position t using prices[: t + 1] only. p and m are aligned arrays (same calendar)."""
    if t < WARMUP:
        return None
    w, wm = p[t - 252: t + 1], m[t - 252: t + 1]
    if np.any(~np.isfinite(w)) or np.any(w <= 0) or np.any(~np.isfinite(wm)):
        return None
    r, rm = w[1:] / w[:-1] - 1.0, wm[1:] / wm[:-1] - 1.0
    r3 = r[-63:]
    var_m = rm.var(ddof=1)
    return dict(
        mom_6m=p[t] / p[t - 126] - 1.0,
        mom_12m_ex1m=p[t - 21] / p[t - 252] - 1.0,
        rel_mom_6m=(p[t] / p[t - 126] - 1.0) - (m[t] / m[t - 126] - 1.0),
        vol_3m=float(r3.std(ddof=1) * np.sqrt(252)),
        vol_1y=float(r.std(ddof=1) * np.sqrt(252)),
        beta_1y=float(np.cov(r, rm, ddof=1)[0, 1] / var_m) if var_m > 0 else np.nan,
        dd_1y=float((w / np.maximum.accumulate(w) - 1.0).min()),
        down_dev_1y=float(np.sqrt(np.mean(np.minimum(r, 0.0) ** 2)) * np.sqrt(252)),
        dist_52w_high=float(p[t] / w.max() - 1.0),
    )


def _forward_drawdown(p: np.ndarray, t: int) -> Optional[float]:
    """Worst peak-to-trough fall over the next HORIZON days, peak measured from day t onward. None if not yet known."""
    if t + HORIZON >= len(p):
        return None
    seg = p[t: t + HORIZON + 1]
    if np.any(~np.isfinite(seg)) or np.any(seg <= 0):
        return None
    return float((seg / np.maximum.accumulate(seg) - 1.0).min())


def build_panel(prices: Dict[str, pd.Series], index: pd.Series, step: int = STEP) -> pd.DataFrame:
    """One row per (stock, month-end-ish date): features, forward drawdown (NaN when the future is not known yet), label."""
    cal = pd.DatetimeIndex(sorted(index.dropna().index.unique()))
    m_full = index[~index.index.duplicated(keep="last")].reindex(cal).ffill().to_numpy(float)
    rows = []
    for tkr, s in prices.items():
        s = s[~s.index.duplicated(keep="last")].reindex(cal).ffill()          # forward-fill holidays only; no look-ahead
        p = s.to_numpy(float)
        for t in range(WARMUP, len(cal), step):
            f = _features_at(p, m_full, t)
            if f is None:
                continue
            fdd = _forward_drawdown(p, t)
            rows.append(dict(ticker=tkr, pos=t, date=cal[t], fwd_dd=fdd,
                             label=(np.nan if fdd is None else float(fdd >= -DD_LIMIT)), **f))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------- model
def _make_model():
    try:
        from lightgbm import LGBMClassifier
        return LGBMClassifier(n_estimators=200, learning_rate=0.05, num_leaves=15, min_child_samples=40, subsample=0.8,
                              subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, random_state=7, verbose=-1), "lightgbm"
    except ImportError:
        from sklearn.ensemble import HistGradientBoostingClassifier
        return HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, random_state=7), "sklearn-hgb"


def _fit(df: pd.DataFrame):
    model, kind = _make_model()
    model.fit(df[FEATURES].astype(float), df["label"].astype(int))
    return model, kind


def _auc(y: np.ndarray, s: np.ndarray) -> Optional[float]:
    if len(set(y.tolist())) < 2:
        return None
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(y, s))


def walk_forward(panel: pd.DataFrame, top_k: int = 5) -> dict:
    """Expanding-window evaluation. Returns pooled metrics, per-fold rows and the purge check."""
    lab = panel.dropna(subset=["label"])
    if lab.empty:
        return dict(ok=False, reason="no labelled rows")
    positions = sorted(lab["pos"].unique())
    start = positions[0] + HORIZON + MIN_TRAIN_SPAN              # first test date: labelled training history must exist
    last = positions[-1]
    folds, preds = [], []
    t0 = start
    while t0 <= last:
        t1 = t0 + TEST_DAYS
        train = lab[lab["pos"] + HORIZON <= t0]                  # purge: label horizon must end before the test starts
        test = lab[(lab["pos"] >= t0) & (lab["pos"] < t1)]
        if len(train) >= MIN_TRAIN_ROWS and train["label"].nunique() == 2 and len(test):
            model, _ = _fit(train)
            sc = model.predict_proba(test[FEATURES].astype(float))[:, 1]
            part = test.assign(score=sc)
            preds.append(part)
            folds.append(dict(test_start=str(part["date"].min().date()), test_end=str(part["date"].max().date()),
                              n_train=int(len(train)), n_test=int(len(test)), max_train_label_end_pos=int(train["pos"].max() + HORIZON),
                              test_start_pos=int(t0), auc=_auc(part["label"].to_numpy(), sc)))
        t0 = t1
    if not preds:
        return dict(ok=False, reason="not enough history for a walk-forward test (need several years of prices)")
    al = pd.concat(preds)
    by_date = []
    for _, g in al.groupby("date"):
        if len(g) < top_k * 2:
            continue
        ml_top = g.nlargest(top_k, "score")
        lv_top = g.nsmallest(top_k, "vol_1y")                    # baseline: just pick the calmest stocks
        by_date.append(dict(base=g["label"].mean(), ml=ml_top["label"].mean(), lowvol=lv_top["label"].mean(),
                            fdd_all=g["fwd_dd"].mean(), fdd_ml=ml_top["fwd_dd"].mean(), fdd_lowvol=lv_top["fwd_dd"].mean()))
    bd = pd.DataFrame(by_date)
    out = dict(ok=True, n_folds=len(folds), n_test_rows=int(len(al)), folds=folds,
               auc=_auc(al["label"].to_numpy(), al["score"].to_numpy()),
               top_k=top_k, no_leakage_check=bool(all(f["max_train_label_end_pos"] <= f["test_start_pos"] for f in folds)))
    if len(bd):
        out.update(base_rate=float(bd["base"].mean()), ml_top_hit_rate=float(bd["ml"].mean()),
                   lowvol_top_hit_rate=float(bd["lowvol"].mean()), avg_worst_fall_all=float(bd["fdd_all"].mean()),
                   avg_worst_fall_ml_top=float(bd["fdd_ml"].mean()), avg_worst_fall_lowvol_top=float(bd["fdd_lowvol"].mean()),
                   n_dates=int(len(bd)))
    return out


# ---------------------------------------------------------------------------------------- train / load / predict
def load_prices_from_cache(universe: Optional[List[dict]] = None):
    from src.phase3.stock_screen import load_universe
    universe = universe or load_universe()
    prices = {u["ticker"]: dl.load_yf_cached(u["ticker"]) for u in universe}
    prices = {k: v for k, v in prices.items() if v is not None and len(v) > WARMUP + HORIZON}
    index = dl.load_yf_cached(cfg.INDEX_TICKER)
    return prices, index


def train(prices: Dict[str, pd.Series], index: pd.Series, save: bool = True, mlflow_log: bool = False) -> dict:
    panel = build_panel(prices, index)
    ev = walk_forward(panel)
    lab = panel.dropna(subset=["label"])
    if len(lab) < MIN_TRAIN_ROWS or lab["label"].nunique() < 2:
        raise ValueError("Not enough labelled history to train. Refresh prices (needs ~5+ years per stock).")
    model, kind = _fit(lab)
    bundle = dict(model=model, kind=kind, features=FEATURES, horizon=HORIZON, dd_limit=DD_LIMIT,
                  trained_through=str(lab["date"].max().date()), n_rows=int(len(lab)), n_stocks=int(lab["ticker"].nunique()),
                  walk_forward={k: v for k, v in ev.items() if k != "folds"},
                  limits=("Universe is today's large caps (survivorship bias). Past behaviour does not guarantee future "
                          "behaviour. This estimates a probability, not a price."))
    if save:
        import joblib
        cfg.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        cfg.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        joblib.dump(bundle, MODEL_PATH)
        REPORT_PATH.write_text(json.dumps(dict(summary=bundle["walk_forward"], folds=ev.get("folds", []), meta={
            k: bundle[k] for k in ("kind", "horizon", "dd_limit", "trained_through", "n_rows", "n_stocks", "limits")}),
            indent=2, default=str), encoding="utf-8")
    if mlflow_log:
        try:
            import mlflow
            with mlflow.start_run(run_name="stock_ranker"):
                mlflow.log_params(dict(kind=kind, horizon=HORIZON, dd_limit=DD_LIMIT, n_rows=bundle["n_rows"]))
                mlflow.log_metrics({k: v for k, v in bundle["walk_forward"].items() if isinstance(v, (int, float)) and v == v})
                if save:
                    mlflow.log_artifact(str(REPORT_PATH))
        except ImportError:
            print("mlflow is not installed; skipped logging (pip install mlflow).")
    return bundle


def load_bundle(path=None) -> Optional[dict]:
    p = path or MODEL_PATH
    if not p.exists():
        return None
    try:
        import joblib
        b = joblib.load(p)
        return b if isinstance(b, dict) and "model" in b else None
    except Exception:  # noqa: BLE001
        return None


def predict_latest(prices: Dict[str, pd.Series], index: pd.Series, bundle: dict, asof=None) -> pd.DataFrame:
    """Resilience estimate per stock as of the last date (or `asof`), using data up to that date only.
    Returns columns: prob (0..1), drivers (top feature effects), indexed by ticker."""
    cal = pd.DatetimeIndex(sorted(index.dropna().index.unique()))
    if asof is not None:
        cal = cal[cal <= pd.Timestamp(asof)]
    if len(cal) <= WARMUP:
        return pd.DataFrame(columns=["prob", "drivers"])
    m = index[~index.index.duplicated(keep="last")].reindex(cal).ffill().to_numpy(float)
    t = len(cal) - 1
    feats, tick = [], []
    for k, s in prices.items():
        p = s[~s.index.duplicated(keep="last")].reindex(cal).ffill().to_numpy(float)
        f = _features_at(p, m, t)
        if f is not None and all(np.isfinite(v) for v in f.values()):
            feats.append(f); tick.append(k)
    if not feats:
        return pd.DataFrame(columns=["prob", "drivers"])
    X = pd.DataFrame(feats)[bundle["features"]].astype(float)
    model = bundle["model"]
    prob = model.predict_proba(X)[:, 1]
    contrib = None
    try:                                                          # LightGBM gives exact per-feature contributions for free
        contrib = model.booster_.predict(X, pred_contrib=True)[:, :-1]
    except Exception:  # noqa: BLE001
        pass
    out = []
    for i, k in enumerate(tick):
        drivers = []
        if contrib is not None:
            order = np.argsort(-np.abs(contrib[i]))[:3]
            drivers = [dict(feature=bundle["features"][j], label=LABELS.get(bundle["features"][j], bundle["features"][j]),
                            effect="helps" if contrib[i][j] > 0 else "hurts") for j in order if abs(contrib[i][j]) > 1e-9]
        out.append(dict(ticker=k, prob=float(prob[i]), drivers=drivers))
    return pd.DataFrame(out).set_index("ticker")


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", action="store_true")
    ap.add_argument("--mlflow", action="store_true")
    a = ap.parse_args()
    prices, index = load_prices_from_cache()
    if index is None or not prices:
        print("No cached prices. Run first (needs internet): python -m src.phase3.stock_screen --refresh")
        return
    if a.train:
        b = train(prices, index, mlflow_log=a.mlflow)
        wf = b["walk_forward"]
        print(f"model: {b['kind']}   trained on {b['n_rows']} rows from {b['n_stocks']} stocks through {b['trained_through']}")
        if wf.get("ok"):
            print(f"walk-forward: {wf['n_folds']} folds, AUC {wf['auc']:.3f}, no-leakage check: {wf['no_leakage_check']}")
            if "base_rate" in wf:
                print(f"  stocks staying above -{DD_LIMIT:.0%} fall:  all {wf['base_rate']:.1%} | ML top-{wf['top_k']} {wf['ml_top_hit_rate']:.1%}"
                      f" | calmest top-{wf['top_k']} (baseline) {wf['lowvol_top_hit_rate']:.1%}")
                print(f"  average worst fall:  all {wf['avg_worst_fall_all']:.1%} | ML top {wf['avg_worst_fall_ml_top']:.1%}"
                      f" | calmest {wf['avg_worst_fall_lowvol_top']:.1%}")
        else:
            print("walk-forward could not run:", wf.get("reason"))
        print(f"saved: {MODEL_PATH}\nreport: {REPORT_PATH}")
    else:
        b = load_bundle()
        if not b:
            print("No trained model yet. Run: python -m src.phase3.stock_ranker --train")
            return
        df = predict_latest(prices, index, b).sort_values("prob", ascending=False)
        for k, r in df.head(10).iterrows():
            print(f"{k:<16} resilience {r['prob']:.1%}   " + "; ".join(f"{d['label']} {d['effect']}" for d in r["drivers"]))


if __name__ == "__main__":
    main()
