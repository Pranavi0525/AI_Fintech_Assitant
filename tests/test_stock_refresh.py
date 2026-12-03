"""Stock data refresh: validation, safe promotion, health report, schedule, guarded retrain. No internet.

The fetcher is replaced by a function that returns made-up candles; the real downloader (yfinance) is never called.
"""
import json
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl
from src.phase3 import stock_refresh as sr
from src.phase3 import stock_screen as ss

TODAY = datetime(2026, 12, 2, 17, 0, tzinfo=sr.IST)
TICKERS = [f"T{i}.NS" for i in range(12)]


def frame(rows=900, end="2026-12-01", seed=0):
    idx = pd.bdate_range(end=end, periods=rows)
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, rows)))
    df = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1000}, index=idx)
    df.index.name = "Date"
    return df


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "PROCESSED_DIR", tmp_path / "proc")
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(cfg, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(ss, "load_universe", lambda: [dict(ticker=t, name=t, sector="X") for t in TICKERS])
    return tmp_path


def good_fetcher(overrides=None):
    overrides = overrides or {}

    def f(ticker):
        v = overrides.get(ticker)
        if isinstance(v, Exception):
            raise v
        return v if v is not None else frame(seed=sum(map(ord, ticker)) % 1000)
    return f


def test_clean_run_updates_everything_and_writes_health(env):
    rep = sr.refresh(fetcher=good_fetcher(), today=TODAY)
    assert rep["status"] == "ok" and rep["updated"] == 13 and rep["problem_tickers"] == []
    assert dl.load_yf_cached("T3.NS") is not None and dl.load_yf_cached(cfg.INDEX_TICKER) is not None
    saved = json.loads(sr.health_path().read_text())
    assert saved["status"] == "ok" and saved["newest_candle"] == "2026-12-01"
    assert not list(cfg.PROCESSED_DIR.glob("*.tmp"))            # atomic swap leaves no temp files behind


def test_bad_download_never_replaces_good_cache(env):
    old = frame(seed=7)
    old.to_csv(dl._yf_path("T0.NS"))
    bad = frame(seed=8)
    bad.iloc[100, bad.columns.get_loc("Close")] = -5.0         # a negative price
    rep = sr.refresh(fetcher=good_fetcher({"T0.NS": bad}), today=TODAY)
    assert rep["per_ticker"]["T0.NS"]["status"] == "rejected"
    assert rep["per_ticker"]["T0.NS"]["action"] == "kept_cache"
    kept = dl.load_yf_cached("T0.NS")
    assert len(kept) == len(old) and float(kept.min()) > 0     # old, valid data still in place
    assert rep["status"] == "degraded" and rep["problem_tickers"] == ["T0.NS"]


def test_download_error_keeps_cache_or_marks_missing(env):
    frame(seed=1).to_csv(dl._yf_path("T1.NS"))
    rep = sr.refresh(fetcher=good_fetcher({"T1.NS": RuntimeError("rate limited"), "T2.NS": RuntimeError("boom")}), today=TODAY,
                     max_bad_pct=50)
    assert rep["per_ticker"]["T1.NS"]["action"] == "kept_cache" and rep["per_ticker"]["T1.NS"]["rows"] == 900
    assert rep["per_ticker"]["T2.NS"]["action"] == "missing"
    assert "rate limited" in rep["per_ticker"]["T1.NS"]["errors"][0]


def test_shrunk_history_and_older_data_are_rejected(env):
    frame(rows=900, seed=2).to_csv(dl._yf_path("T4.NS"))
    short = frame(rows=800, seed=2)
    assert sr.validate_frame(short, TODAY, dl.load_yf_cached("T4.NS"))["status"] == "rejected"
    older = frame(rows=900, end="2026-11-20", seed=2)
    v = sr.validate_frame(older, TODAY, dl.load_yf_cached("T4.NS"))
    assert v["status"] == "rejected" and any("newer cache" in e for e in v["errors"])


def test_stale_data_is_used_but_flagged(env):
    stale = frame(end="2026-11-20")
    rep = sr.refresh(fetcher=good_fetcher({"T5.NS": stale}), today=TODAY)
    assert rep["per_ticker"]["T5.NS"]["action"] == "updated"
    assert any(w.startswith("stale") for w in rep["per_ticker"]["T5.NS"]["warnings"])
    assert rep["status"] == "degraded" and "T5.NS" in rep["problem_tickers"]


def test_gap_and_jump_are_warnings_not_rejections(env):
    df = frame(seed=3)
    df.iloc[-300, df.columns.get_loc("Close")] *= 2.0            # a one-day doubling then back
    v = sr.validate_frame(df, TODAY)
    assert v["status"] == "warn" and any("40%" in w for w in v["warnings"])
    gap = frame(seed=4)
    gap = pd.concat([gap.iloc[:-200], gap.iloc[-170:]])          # ~6-week hole in the last 3 years
    assert any("gap" in w for w in sr.validate_frame(gap, TODAY)["warnings"])


def test_too_many_bad_tickers_or_bad_index_fails_the_run(env):
    errs = {t: RuntimeError("down") for t in TICKERS[:4]}
    assert sr.refresh(fetcher=good_fetcher(errs), today=TODAY)["status"] == "failed"      # 4 of 12 = 33% > 10%
    env2 = {cfg.INDEX_TICKER: frame(rows=100)}                                           # index too short
    rep = sr.refresh(fetcher=good_fetcher(env2), today=TODAY)
    assert rep["status"] == "failed" and rep["index_ok"] is False


def test_next_run_skips_weekends_and_past_times():
    fri_evening = datetime(2026, 12, 4, 17, 0, tzinfo=sr.IST)     # Friday after 16:30
    assert sr.next_run(fri_evening) == datetime(2026, 12, 7, 16, 30, tzinfo=sr.IST)          # Monday
    tue_morning = datetime(2026, 12, 1, 10, 0, tzinfo=sr.IST)
    assert sr.next_run(tue_morning) == datetime(2026, 12, 1, 16, 30, tzinfo=sr.IST)
    sat = datetime(2026, 12, 5, 9, 0, tzinfo=sr.IST)
    assert sr.next_run(sat, "09:00").weekday() == 0


# ---------------------------------------------------------------- guarded retrain
@pytest.fixture()
def ranker(env, monkeypatch):
    from src.phase3 import stock_ranker as rk
    model = env / "stock_ranker.joblib"
    monkeypatch.setattr(rk, "MODEL_PATH", model)
    monkeypatch.setattr(rk, "load_prices_from_cache",
                        lambda universe=None: ({"A.NS": pd.Series([1.0, 2.0])}, pd.Series([1.0, 2.0])))
    return rk, model


def _train_stub(rk, model, auc, leak=True, ok=True):
    def stub(prices, index, save=True, mlflow_log=False):
        model.write_text("NEW-MODEL")
        return dict(trained_through="2026-12-01", walk_forward=dict(ok=ok, auc=auc, no_leakage_check=leak))
    return stub


def test_retrain_skipped_when_model_is_fresh(ranker):
    rk, model = ranker
    model.write_text("OLD-MODEL")
    assert sr.retrain_if_due(7)["ran"] is False and model.read_text() == "OLD-MODEL"


def test_retrain_keeps_new_model_only_when_it_passes_checks(ranker, monkeypatch):
    rk, model = ranker
    model.write_text("OLD-MODEL")
    monkeypatch.setattr(rk, "train", _train_stub(rk, model, auc=0.41))
    r = sr.retrain_if_due(7, force=True)
    assert r["accepted"] is False and model.read_text() == "OLD-MODEL" and "restored" in r["reason"]
    monkeypatch.setattr(rk, "train", _train_stub(rk, model, auc=0.56, leak=False))
    assert sr.retrain_if_due(7, force=True)["accepted"] is False and model.read_text() == "OLD-MODEL"
    monkeypatch.setattr(rk, "train", _train_stub(rk, model, auc=0.56))
    r = sr.retrain_if_due(7, force=True)
    assert r["accepted"] is True and r["auc"] == 0.56 and model.read_text() == "NEW-MODEL"


def test_retrain_with_no_old_model_removes_a_bad_new_one(ranker, monkeypatch):
    rk, model = ranker
    monkeypatch.setattr(rk, "train", _train_stub(rk, model, auc=0.3))
    r = sr.retrain_if_due(7)
    assert r["accepted"] is False and not model.exists()


def test_main_exit_code_reflects_failure(env, monkeypatch):
    monkeypatch.setattr(sr, "refresh", lambda **kw: dict(status="failed", updated=0, newest_candle=None, problem_tickers=["X"]))
    assert sr.main(["--no-retrain"]) == 1
    monkeypatch.setattr(sr, "refresh", lambda **kw: dict(status="degraded", updated=12, newest_candle="2026-12-01", problem_tickers=[]))
    assert sr.main(["--no-retrain"]) == 0


def test_catch_up_logic(env):
    assert sr.needs_catch_up(TODAY) is True                                   # no report yet
    sr.refresh(fetcher=good_fetcher(), today=TODAY)
    assert sr.needs_catch_up(datetime(2026, 12, 2, 18, 0, tzinfo=sr.IST)) is False       # one hour later
    assert sr.needs_catch_up(datetime(2026, 12, 3, 17, 0, tzinfo=sr.IST)) is True        # 24 hours later
    sr.health_path().write_text("not json")
    assert sr.needs_catch_up(TODAY) is True


def test_old_big_move_is_a_note_not_a_warning(env):
    df = frame(rows=1500, seed=5)
    df.iloc[100, df.columns.get_loc("Close")] *= 0.1            # e.g. an unadjusted split years ago
    df.iloc[101:, df.columns.get_loc("Close")] = df["Close"].iloc[101:]                # rest unchanged
    v = sr.validate_frame(df, TODAY)
    assert v["status"] == "ok" and v["warnings"] == [] and any("old one-day moves" in n for n in v["notes"])
