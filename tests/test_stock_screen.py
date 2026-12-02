"""Stock screen: made-up price series with controlled risk, no internet."""
import numpy as np
import pandas as pd
import pytest

from src.phase3 import stock_screen as ss

DATES = pd.bdate_range("2022-06-01", "2026-11-27")


def _series(seed, drift, vol, market=None, beta=0.0):
    rng = np.random.default_rng(seed)
    base = rng.normal(0, 1, len(DATES))
    r = drift / 252 + vol / np.sqrt(252) * base
    if market is not None and beta:
        r = r + beta * market
    return pd.Series(100 * np.exp(np.cumsum(r)), index=DATES)


def _world():
    rng = np.random.default_rng(1)
    mkt_r = 0.10 / 252 + 0.14 / np.sqrt(252) * rng.normal(0, 1, len(DATES))
    index = pd.Series(10000 * np.exp(np.cumsum(mkt_r)), index=DATES)
    prices = {
        "CALM.NS": _series(2, 0.10, 0.05, mkt_r, 0.45),      # low beta, low vol
        "CALM2.NS": _series(3, 0.09, 0.05, mkt_r, 0.50),
        "CALM3.NS": _series(4, 0.08, 0.05, mkt_r, 0.55),
        "WILD.NS": _series(5, 0.25, 0.30, mkt_r, 1.60),      # high beta, high vol
        "MID.NS": _series(6, 0.12, 0.12, mkt_r, 0.95),
    }
    uni = [dict(ticker="CALM.NS", name="Calm Co", sector="FMCG"), dict(ticker="CALM2.NS", name="Calm Two", sector="FMCG"),
           dict(ticker="CALM3.NS", name="Calm Three", sector="FMCG"), dict(ticker="WILD.NS", name="Wild Co", sector="Metals"),
           dict(ticker="MID.NS", name="Mid Co", sector="IT"), dict(ticker="GONE.NS", name="No Data Co", sector="Auto")]
    return ss.metrics_table(uni, price_loader=prices.get, index=index, rf_annual=0.06)


@pytest.fixture(scope="module")
def table():
    return _world()


def test_metrics_have_sensible_values(table):
    wild = table[table.ticker == "WILD.NS"].iloc[0]
    calm = table[table.ticker == "CALM.NS"].iloc[0]
    assert wild.beta > 1.2 > calm.beta and wild.vol_ann > calm.vol_ann
    assert wild.max_drawdown < calm.max_drawdown < 0


def test_conservative_excludes_the_wild_stock_and_counts_missing_data(table):
    r = ss.screen("Conservative", table)
    syms = [p["symbol"] for p in r["picks"]]
    assert "WILD" not in syms and "CALM" in syms
    assert r["excluded"].get("no_data") == 1
    assert r["universe_size"] == 6 and r["with_data"] == 5


def test_aggressive_allows_the_wild_stock(table):
    r = ss.screen("Aggressive", table)
    assert "WILD" in [p["symbol"] for p in r["picks"]]
    assert r["criteria"]["max_beta"] is None


def test_sector_cap_limits_each_sector(table):
    r = ss.screen("Moderate", table, n=5)
    sectors = [p["sector"] for p in r["picks"]]
    assert sectors.count("FMCG") <= ss.SECTOR_CAP


def test_picks_carry_numbers_and_reasons(table):
    p = ss.screen("Moderate", table)["picks"][0]
    for k in ("symbol", "name", "sector", "score", "beta", "vol_pct", "drawdown_pct", "cagr3y_pct", "sharpe", "reasons"):
        assert k in p
    assert p["drawdown_pct"] >= 0 and p["reasons"]


def test_low_savings_rate_lowers_the_band_but_never_raises_it():
    assert ss.effective_band("Aggressive", 4.0)[0] == "Moderately Conservative"
    assert ss.effective_band("Aggressive", 15.0)[0] == "Moderate"
    assert ss.effective_band("Aggressive", 35.0)[0] == "Aggressive"
    assert ss.effective_band("Conservative", 4.0)[0] == "Conservative"
    band, why = ss.effective_band("Moderate", None)
    assert band == "Moderate" and "could not check" in why[0]


def test_capped_band_changes_the_result(table):
    free = ss.screen("Aggressive", table, savings_rate_pct=40)
    capped = ss.screen("Aggressive", table, savings_rate_pct=3)
    assert capped["band_used"] == "Moderately Conservative" and capped["cap_reasons"]
    assert "WILD" in [p["symbol"] for p in free["picks"]] and "WILD" not in [p["symbol"] for p in capped["picks"]]


def test_empty_table_gives_an_empty_screen_not_an_error():
    r = ss.screen("Moderate", pd.DataFrame())
    assert r["picks"] == [] and r["passing"] == 0


def test_unknown_band_is_rejected(table):
    with pytest.raises(ValueError):
        ss.screen("Reckless", table)


def test_band_weights_sum_to_one():
    for b, rules in ss.BAND_RULES.items():
        assert abs(sum(rules["weights"].values()) - 1.0) < 1e-9, b
