"""ML resilience ranker on made-up prices: no look-ahead, walk-forward, save/load, and the rules-stay-in-charge guarantee."""
import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")
from src.phase3 import stock_ranker as sr  # noqa: E402
from src.phase3 import stock_screen as ss  # noqa: E402

DATES = pd.bdate_range("2012-01-02", "2026-11-27")


def _world(n_calm=7, n_wild=7, seed=11):
    rng = np.random.default_rng(seed)
    mkt = 0.10 / 252 + 0.14 / np.sqrt(252) * rng.normal(0, 1, len(DATES))
    index = pd.Series(10000 * np.exp(np.cumsum(mkt)), index=DATES)
    prices = {}
    for i in range(n_calm + n_wild):
        wild = i >= n_calm
        vol = rng.uniform(0.28, 0.40) if wild else rng.uniform(0.10, 0.16)
        beta = 1.5 if wild else 0.5
        r = 0.09 / 252 + vol / np.sqrt(252) * rng.normal(0, 1, len(DATES)) + beta * (mkt - mkt.mean())
        prices[f"{'W' if wild else 'C'}{i}.NS"] = pd.Series(100 * np.exp(np.cumsum(r)), index=DATES)
    return prices, index


@pytest.fixture(scope="module")
def world():
    return _world()


@pytest.fixture(scope="module")
def panel(world):
    return sr.build_panel(*world)


def test_features_use_only_the_past():
    p = np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, 600)))
    m = np.exp(np.cumsum(np.random.default_rng(2).normal(0, 0.01, 600)))
    t = 400
    a = sr._features_at(p, m, t)
    p2 = p.copy(); p2[t + 1:] *= 5.0                       # change only the FUTURE
    b = sr._features_at(p2, m, t)
    assert a == b


def test_forward_drawdown_and_label_threshold():
    p = np.concatenate([np.full(10, 100.0), np.linspace(100, 70, 200), np.full(400, 70.0)])
    assert sr._forward_drawdown(p, 10) == pytest.approx(-0.30, abs=0.01)         # a 30% fall inside the next year
    assert sr._forward_drawdown(p, len(p) - 5) is None                           # future not known yet


def test_panel_has_labels_and_unlabelled_recent_rows(panel):
    assert panel["label"].notna().sum() > 1000 and panel["label"].isna().sum() > 0
    assert set(panel["label"].dropna().unique()) == {0.0, 1.0}


def test_walk_forward_has_no_leakage_and_beats_chance(panel):
    ev = sr.walk_forward(panel)
    assert ev["ok"] and ev["n_folds"] >= 3
    assert ev["no_leakage_check"] is True
    for f in ev["folds"]:
        assert f["max_train_label_end_pos"] <= f["test_start_pos"]                # training labels all known before the test
    assert ev["auc"] > 0.65
    assert ev["ml_top_hit_rate"] >= ev["base_rate"]


def test_train_save_load_predict(world, tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "MODEL_PATH", tmp_path / "m.joblib")
    monkeypatch.setattr(sr, "REPORT_PATH", tmp_path / "r.json")
    prices, index = world
    b = sr.train(prices, index, save=True)
    assert (tmp_path / "m.joblib").exists() and (tmp_path / "r.json").exists()
    b2 = sr.load_bundle(tmp_path / "m.joblib")
    assert b2["horizon"] == sr.HORIZON and b2["walk_forward"]["ok"]
    df = sr.predict_latest(prices, index, b2)
    assert len(df) == len(prices) and df["prob"].between(0, 1).all()
    calm = df.loc[[k for k in df.index if k.startswith("C")], "prob"].mean()
    wild = df.loc[[k for k in df.index if k.startswith("W")], "prob"].mean()
    assert calm > wild
    assert all(len(d) <= 3 for d in df["drivers"]) and any(len(d) for d in df["drivers"])
    assert {"label", "effect"} <= set(df["drivers"].iloc[0][0])


def test_predict_ignores_the_future(world, tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "MODEL_PATH", tmp_path / "m.joblib"); monkeypatch.setattr(sr, "REPORT_PATH", tmp_path / "r.json")
    prices, index = world
    b = sr.train(prices, index)
    asof = DATES[-300]
    a = sr.predict_latest(prices, index, b, asof=asof)
    cut = {k: v[v.index <= asof] for k, v in prices.items()}
    c = sr.predict_latest(cut, index[index.index <= asof], b)
    assert np.allclose(a["prob"].sort_index(), c["prob"].sort_index())


def test_train_refuses_tiny_history():
    short = {"X.NS": pd.Series(np.linspace(100, 110, 300), index=DATES[:300])}
    with pytest.raises(ValueError):
        sr.train(short, pd.Series(np.linspace(100, 110, 300), index=DATES[:300]), save=False)


def test_ml_only_reorders_and_never_lets_a_risky_stock_through(world, tmp_path, monkeypatch):
    prices, index = world
    uni = [dict(ticker=k, name=k, sector=f"S{i % 5}") for i, k in enumerate(prices)]
    table = ss.metrics_table(uni, price_loader=prices.get, index=index, rf_annual=0.06)
    wild = [k for k in prices if k.startswith("W")][0]
    fake_ml = pd.DataFrame({"prob": {k: 0.5 for k in prices}, "drivers": {k: [] for k in prices}})
    fake_ml.loc[wild, "prob"] = 0.99                                            # ML loves the risky stock
    r = ss.screen("Conservative", table, n=5, ml=fake_ml, ml_info={"model": "test"})
    assert wild not in [p["symbol"] + ".NS" for p in r["picks"]]                 # ...but the rules still exclude it
    assert r["ml"]["used"] and all(p["resilience_pct"] is not None for p in r["picks"])
    base = ss.screen("Moderate", table, n=5)
    assert base["ml"]["used"] is False and all(p["resilience_pct"] is None for p in base["picks"])


def test_missing_ml_for_some_stock_falls_back_to_rules(world):
    prices, index = world
    uni = [dict(ticker=k, name=k, sector=f"S{i % 5}") for i, k in enumerate(prices)]
    table = ss.metrics_table(uni, price_loader=prices.get, index=index, rf_annual=0.06)
    partial = pd.DataFrame({"prob": {"C0.NS": 0.9}, "drivers": {"C0.NS": []}})
    r = ss.screen("Moderate", table, ml=partial)
    assert r["ml"]["used"] is False
