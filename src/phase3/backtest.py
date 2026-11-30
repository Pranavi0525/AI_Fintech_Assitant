"""
Walk-forward backtest. At each annual rebalance date d (first trading day of the year):
  - metrics are computed from NAV/index data with date <= d ONLY,
  - the band's portfolio is built from those metrics (same code as the live recommender),
  - units are bought at d and held until the next rebalance (drifting weights).
Benchmarks: NIFTY 50 buy-and-hold (price index) and equal-weight of all eligible universe funds.

Run:  python -m src.phase3.backtest
"""
from __future__ import annotations

from typing import Dict, List

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl
from src.phase3 import metrics as M
from src.phase3.allocation import build_portfolio, eligible_mask, load_context

NOTES = [
    "Survivorship bias: the universe is built from funds that exist TODAY; funds that were merged or closed are absent, "
    "and each fund is bucketed by today's category. Results are therefore optimistic.",
    "No look-ahead in ranking: at each rebalance only NAV/index data dated on or before that date is used. "
    "The universe membership itself, however, is chosen with today's knowledge (see above).",
    "No transaction costs, exit loads, taxes or slippage. Fund NAVs are net of expense ratio; the NIFTY 50 series is a "
    "price index (no dividends), which understates the benchmark.",
    "One historical path only; results depend heavily on the start year and say nothing certain about the future.",
]


def perf_stats(v: pd.Series) -> Dict:
        v = v[v.index.dayofweek < 5]
    days = (v.index[-1] - v.index[0]).days
    r = v.pct_change().dropna()
    sd = r.std(ddof=1)
    rf = dl.rf_series(r.index).values / cfg.TRADING_DAYS
    return dict(
        start=v.index[0].date(), end=v.index[-1].date(), years=round(days / 365.25, 2),
        cagr_pct=round(((v.iloc[-1] / v.iloc[0]) ** (365.25 / days) - 1) * 100, 2),
        vol_pct=round(sd * np.sqrt(cfg.TRADING_DAYS) * 100, 2),
        sharpe=round(float((r.values - rf).mean() / sd * np.sqrt(cfg.TRADING_DAYS)), 2) if sd > 0 else np.nan,
        max_drawdown_pct=round(float((v / v.cummax() - 1).min()) * 100, 2),
        final_value_inr=round(float(v.iloc[-1]) / v.iloc[0] * cfg.INITIAL_INVESTMENT))


def _simulate(weights_by_date: Dict[pd.Timestamp, Dict[str, float]], dates: List[pd.Timestamp],
              pxf: pd.DataFrame, end_date: pd.Timestamp) -> pd.Series:
    value = float(cfg.INITIAL_INVESTMENT)
    idx, vals = [dates[0]], [value]
    for k, d in enumerate(dates):
        nxt = dates[k + 1] if k + 1 < len(dates) else end_date
        w = {c: x for c, x in weights_by_date[d].items() if c in pxf.columns and pd.notna(pxf.at[d, c])}
        if not w:
            continue
        tot = sum(w.values())
        codes = list(w)
        units = pd.Series({c: value * w[c] / tot / pxf.at[d, c] for c in codes})
        seg = pxf.loc[(pxf.index > d) & (pxf.index <= nxt), codes]
        path = (seg * units).sum(axis=1)
        idx += list(path.index)
        vals += list(path.values)
        if len(path):
            value = float(path.iloc[-1])
    return pd.Series(vals, index=pd.DatetimeIndex(idx)).sort_index()


def run_all(save: bool = True, verbose: bool = True) -> pd.DataFrame:
    cfg.ensure_dirs()
    if verbose:
        print("=" * 78)
        print("PHASE 3 - WALK-FORWARD BACKTEST")
        print("=" * 78)
    ctx = load_context(prefer_cache=True)
    prices, index, meta = ctx.prices.sort_index(), ctx.index, ctx.universe.set_index("scheme_code")
    pxf = prices.ffill()
    end_date = prices.index.max()
    if len(index):
        if (end_date - index.index.max()).days > 30 and verbose:
            print(f"  WARNING: index data ends {index.index.max().date()}, NAVs end {end_date.date()}. "
                  f"Backtest is cut at the index end. Run: python -m src.phase3.data_loader --refresh-yf")
        end_date = min(end_date, index.index.max())
    else:
        print("  No NIFTY index data: benchmark unavailable, aborting.")
        return pd.DataFrame()
        cal = prices.index[prices.index.dayofweek < 5]
    cand = []
    for y in range(cfg.BACKTEST_FIRST_YEAR, end_date.year + 1):
        d = cal[cal >= pd.Timestamp(year=y, month=1, day=1)]
        if len(d) and d[0].year == y and d[0] < end_date - pd.Timedelta(days=30):
            cand.append(d[0])
    metrics_by_date, dates = {}, []
    for d in cand:
        m = M.compute_all_metrics(prices, meta, index, d)
        assert (m["last_date"].dropna() <= d).all(), "look-ahead detected in metrics"
        ok = eligible_mask(m.assign(flags=m["flags"].fillna("")))
        counts = m[ok]["asset_class"].value_counts().to_dict()
        enough = all(counts.get(ac, 0) >= n for ac, n in cfg.BACKTEST_MIN_ELIGIBLE.items())
        if not dates and not enough:
            if verbose:
                print(f"  {d.date()}: not enough eligible funds yet {counts} - skipping")
            continue
        metrics_by_date[d] = m
        dates.append(d)
        if verbose:
            print(f"  rebalance {d.date()}: eligible funds by class {counts}")
    if not dates:
        print("  Not enough fund history to backtest (need >=3y history across classes).")
        return pd.DataFrame()
    if verbose:
        print(f"Backtest window: {dates[0].date()} -> {end_date.date()} | {len(dates)} annual rebalances | "
              f"risk-free: {dl.rf_description()}")

    # benchmarks
    eq_w = {}
    for d in dates:
        m = metrics_by_date[d]
        codes = m.loc[eligible_mask(m.assign(flags=m["flags"].fillna(""))), "scheme_code"].tolist()
        eq_w[d] = {c: 1.0 / len(codes) for c in codes}
    equal_v = _simulate(eq_w, dates, pxf, end_date)
    ix = index.reindex(equal_v.index, method="ffill")
    nifty_v = cfg.INITIAL_INVESTMENT * ix / index.asof(dates[0])

    rows, holdings = [], []
    for band in cfg.BAND_ORDER:
        w_by_date = {}
        for d in dates:
            pf = build_portfolio(band, metrics_by_date[d])
            w_by_date[d] = {p["scheme_code"]: p["weight_pct"] / 100.0 for p in pf["picks"]}
            for p in pf["picks"]:
                holdings.append(dict(band=band, rebalance_date=d.date(), rank_data_through=d.date(),
                                     scheme_code=p["scheme_code"], scheme_name=p["scheme_name"],
                                     asset_class=p["asset_class"], bucket=p["bucket"], weight_pct=p["weight_pct"]))
        v = _simulate(w_by_date, dates, pxf, end_date)
        for name, series in ((f"{band} portfolio", v), ("NIFTY 50 buy-and-hold (price index)", nifty_v),
                             ("Equal-weight all eligible funds", equal_v)):
            rows.append(dict(band=band, strategy=name, **perf_stats(series), rebalances=len(dates)))
        if save:
            fig, ax = plt.subplots(figsize=(10, 5.2))
            ax.plot(v.index, v.values, label=f"{band} portfolio", linewidth=2)
            ax.plot(nifty_v.index, nifty_v.values, label="NIFTY 50 buy-and-hold", linewidth=1.3)
            ax.plot(equal_v.index, equal_v.values, label="Equal-weight funds", linewidth=1.3)
            ax.set_title(f"Backtest - {band} (annual rebalance, start {cfg.fmt_inr(cfg.INITIAL_INVESTMENT)})")
            ax.set_ylabel("Portfolio value (Rs)")
            ax.grid(alpha=0.3)
            ax.legend()
            fig.text(0.01, 0.01, "Survivorship bias: universe = funds that exist today. No costs/taxes. " + cfg.DISCLAIMER,
                     fontsize=6, wrap=True)
            fig.tight_layout(rect=(0, 0.04, 1, 1))
            fig.savefig(cfg.REPORTS_DIR / f"backtest_{cfg.band_slug(band)}.png", dpi=150)
            plt.close(fig)
        if verbose:
            s = perf_stats(v)
            print(f"  {band:<24} CAGR {s['cagr_pct']:>6.2f}% | vol {s['vol_pct']:>5.2f}% | Sharpe {s['sharpe']:>5.2f} | "
                  f"maxDD {s['max_drawdown_pct']:>7.2f}% | final {cfg.fmt_inr(s['final_value_inr'])}")
    summary = pd.DataFrame(rows)
    if save:
        summary.to_csv(cfg.BACKTEST_SUMMARY_CSV, index=False)
        pd.DataFrame(holdings).to_csv(cfg.BACKTEST_HOLDINGS_CSV, index=False)
        (cfg.REPORTS_DIR / "backtest_notes.txt").write_text("\n".join(NOTES) + "\n" + cfg.DISCLAIMER + "\n", encoding="utf-8")
    if verbose:
        
        print("\nBenchmarks over the same window:")
        for r in summary[summary["band"] == cfg.BAND_ORDER[0]].itertuples():
            if "portfolio" not in r.strategy:
                print(f"  {r.strategy:<40} CAGR {r.cagr_pct:>6.2f}% | vol {r.vol_pct:>5.2f}% | Sharpe {r.sharpe:>5.2f} | "
                      f"maxDD {r.max_drawdown_pct:>7.2f}% | final {cfg.fmt_inr(r.final_value_inr)}")
        print("\nNOTES:")
        for n in NOTES:
            print(" -", n)
        if save:
            print(f"Saved: {cfg.BACKTEST_SUMMARY_CSV}, {cfg.BACKTEST_HOLDINGS_CSV}, reports\\backtest_<band>.png")
        print(cfg.DISCLAIMER)
    return summary


def load_or_run() -> pd.DataFrame:
    if cfg.BACKTEST_SUMMARY_CSV.exists():
        return pd.read_csv(cfg.BACKTEST_SUMMARY_CSV)
    return run_all(save=True, verbose=False)


if __name__ == "__main__":
    run_all()