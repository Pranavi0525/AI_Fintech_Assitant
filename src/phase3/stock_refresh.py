"""Validated refresh of the stock price cache, plus a guarded weekly retrain of the resilience ranker.

Why this exists
---------------
`python -m src.phase3.stock_screen --refresh` downloads prices straight over the cached files and reports "cache" when
a download fails, so a bad day at the data source can quietly leave stale or damaged files behind. This job is the
production version of that step:

  1. download every ticker (real Yahoo Finance data, the same source and file format as before)
  2. VALIDATE each series before it is allowed to replace the cached file
       - enough history, no zero/negative/missing prices
       - last date is recent, and not older than the file already cached
       - history did not shrink, no implausible one-day moves or long gaps (those two are warnings)
  3. replace a cached file only if its new series passed; otherwise keep the old file (atomic swap, so the
     investments API never reads a half-written CSV)
  4. write reports/stock_data_health.json and exit 1 when the run is bad enough to need a human
  5. retrain the ranker when its model is older than N days, and put the old model back if the new one is worse
     than chance or fails the no-leakage check

Run it
------
  python -m src.phase3.stock_refresh                 one run now
  python -m src.phase3.stock_refresh --daemon        stay running, refresh every weekday at 16:30 India time
  python -m src.phase3.stock_refresh --daemon --catch-up   same, but also refresh at start-up if the last run is old
  python -m src.phase3.stock_refresh --no-retrain    prices only

Real data only: nothing here generates or fills in prices. Educational use; not investment advice.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

import pandas as pd

from . import config as cfg
from . import data_loader as dl

IST = timezone(timedelta(hours=5, minutes=30))      # India has no daylight saving, so a fixed offset is exact

MIN_ROWS = 756               # ~3 years of trading days: the screen needs a 3-year window
MAX_STALE_DAYS = 6           # last candle older than this many calendar days => "stale" (long holiday weekends are < 6)
MAX_DAILY_MOVE = 0.40        # a >40% one-day move in a large cap is almost surely bad data (splits are already adjusted)
MAX_GAP_DAYS = 10            # calendar days with no candle inside the last 3 years => warning
SHRINK_TOLERANCE = 0.01      # new history may be at most 1% shorter than the cached one
MAX_BAD_PCT = 10.0           # more than this share of tickers rejected/stale => the whole run is "failed"
MIN_AUC = 0.50               # a retrained model worse than chance is not allowed to replace the old one
DEFAULT_AT = "16:30"         # NSE closes 15:30 IST; Yahoo needs a little time to publish the day's candle


def health_path() -> Path:
    return cfg.REPORTS_DIR / "stock_data_health.json"


def _now() -> datetime:
    return datetime.now(IST)


def _log(msg: str) -> None:
    print(f"[{_now():%Y-%m-%d %H:%M:%S} IST] {msg}", flush=True)


# ---------------------------------------------------------------- download
def fetch_yf(ticker: str) -> pd.DataFrame:
    """One ticker from Yahoo Finance in the cache's own format (Date index; Open High Low Close Volume)."""
    import yfinance as yf     # imported here so tests and the API never need it
    last: Exception | None = None
    for attempt in range(1, cfg.RETRIES + 1):
        try:
            df = yf.Ticker(ticker).history(start=cfg.YF_START, auto_adjust=True, actions=False, timeout=cfg.HTTP_TIMEOUT)
            if df is None or df.empty:
                raise ValueError("empty response")
            idx = pd.to_datetime(df.index)
            if getattr(idx, "tz", None) is not None:
                idx = idx.tz_localize(None)
            out = df[[c for c in ("Open", "High", "Low", "Close", "Volume") if c in df.columns]].copy()
            out.index = idx.normalize()
            out.index.name = "Date"
            return out
        except Exception as exc:  # noqa: BLE001
            last = exc
            rate = "RateLimit" in type(exc).__name__ or "Too Many" in str(exc) or "429" in str(exc)
            time.sleep(cfg.BACKOFF_SECONDS * attempt * (4 if rate else 1))
    raise RuntimeError(f"download failed after {cfg.RETRIES} attempts: {type(last).__name__}: {str(last)[:120]}")


# ---------------------------------------------------------------- validation
def validate_frame(df: pd.DataFrame, today: datetime, old_close: Optional[pd.Series] = None) -> dict:
    """Return {status: ok|warn|rejected, errors, warnings, rows, last_date}. 'rejected' means: do not use this download."""
    errors: List[str] = []
    warnings: List[str] = []
    notes: List[str] = []
    if df is None or "Close" not in df.columns:
        return dict(status="rejected", errors=["no Close column"], warnings=[], notes=[], rows=0, last_date=None)
    close = pd.to_numeric(df["Close"], errors="coerce")
    if close.isna().any():
        errors.append(f"{int(close.isna().sum())} missing Close values")
    close = close.dropna()
    if (close <= 0).any():
        errors.append(f"{int((close <= 0).sum())} zero or negative prices")
    if close.index.has_duplicates:
        errors.append("duplicate dates")
    if not close.index.is_monotonic_increasing:
        errors.append("dates out of order")
    rows = int(len(close))
    last_date = close.index.max() if rows else None
    if rows < MIN_ROWS:
        errors.append(f"only {rows} rows (need {MIN_ROWS})")
    if last_date is not None:
        age = (today.date() - pd.Timestamp(last_date).date()).days
        if age > MAX_STALE_DAYS:
            warnings.append(f"stale: last candle {pd.Timestamp(last_date).date()} is {age} days old")
        if old_close is not None and len(old_close):
            if len(close) < len(old_close) * (1 - SHRINK_TOLERANCE):
                errors.append(f"history shrank: {len(close)} rows vs {len(old_close)} in the cache")
            if last_date < old_close.index.max():
                errors.append(f"newer cache exists: new last date {pd.Timestamp(last_date).date()} < cached "
                              f"{pd.Timestamp(old_close.index.max()).date()}")
    if rows > 2 and not errors:
        move = close.pct_change().abs()
        big = move[move > MAX_DAILY_MOVE]
        cutoff = close.index.max() - pd.Timedelta(days=3 * 365)
        big_recent, big_old = big[big.index >= cutoff], big[big.index < cutoff]
        if len(big_recent):
            warnings.append("one-day moves over 40% on " + ", ".join(str(d.date()) for d in big_recent.index[:3]))
        if len(big_old):     # outside the 3-year screening window (usually an unadjusted split): recorded, not a warning
            notes.append("old one-day moves over 40% on " + ", ".join(str(d.date()) for d in big_old.index[:3]))
        recent = close[close.index >= cutoff]
        gaps = recent.index.to_series().diff().dt.days
        if len(gaps) and gaps.max() > MAX_GAP_DAYS:
            warnings.append(f"gap of {int(gaps.max())} days with no candle")
    status = "rejected" if errors else ("warn" if warnings else "ok")
    return dict(status=status, errors=errors, warnings=warnings, notes=notes, rows=rows,
                last_date=str(pd.Timestamp(last_date).date()) if last_date is not None else None)


def _atomic_write_csv(df: pd.DataFrame, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=dest.stem + "_", suffix=".tmp", dir=str(dest.parent))
    os.close(fd)
    try:
        df.to_csv(tmp)
        os.replace(tmp, dest)           # atomic on Windows and Linux: readers see the old file or the new one, never half
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _atomic_write_text(text: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=dest.stem + "_", suffix=".tmp", dir=str(dest.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, dest)


# ---------------------------------------------------------------- refresh
def refresh(tickers: Optional[List[str]] = None, fetcher: Optional[Callable[[str], pd.DataFrame]] = None,
            today: Optional[datetime] = None, pause: float = 1.0, max_bad_pct: float = MAX_BAD_PCT) -> dict:
    """Download, validate, promote. Returns the health report (also written to reports/stock_data_health.json)."""
    from . import stock_screen as ss
    fetcher = fetcher or fetch_yf
    today = today or _now()
    names = [cfg.INDEX_TICKER] + (tickers or [u["ticker"] for u in ss.load_universe()])
    per: Dict[str, dict] = {}
    for t in names:
        entry: dict = dict(status="rejected", action="kept_cache", rows=0, last_date=None, errors=[], warnings=[], notes=[])
        old = dl.load_yf_cached(t)
        try:
            df = fetcher(t)
            v = validate_frame(df, today, old)
            entry.update(v)
            if v["status"] != "rejected":
                _atomic_write_csv(df, dl._yf_path(t))
                entry["action"] = "updated"
        except Exception as exc:  # noqa: BLE001
            entry["errors"] = [f"{type(exc).__name__}: {str(exc)[:160]}"]
        if entry["action"] != "updated":
            if old is not None and len(old):
                entry.update(rows=int(len(old)), last_date=str(old.index.max().date()))
            else:
                entry["action"] = "missing"
        per[t] = entry
        _log(f"{t:<14} {entry['status']:<8} {entry['action']:<11} rows {entry['rows']:<5} last {entry['last_date']}"
             + (f"  ! {'; '.join(entry['errors'])}" if entry["errors"] else "")
             + (f"  ~ {'; '.join(entry['warnings'])}" if entry["warnings"] else "")
             + (f"  (note: {'; '.join(entry['notes'])})" if entry["notes"] else ""))
        if fetcher is fetch_yf:
            time.sleep(pause)
    stocks = {k: v for k, v in per.items() if k != cfg.INDEX_TICKER}
    stale = [k for k, v in stocks.items() if any(w.startswith("stale") for w in v["warnings"])]
    rejected = [k for k, v in stocks.items() if v["status"] == "rejected"]
    missing = [k for k, v in stocks.items() if v["action"] == "missing"]
    bad = sorted(set(rejected) | set(stale) | set(missing))
    bad_pct = 100.0 * len(bad) / max(len(stocks), 1)
    idx = per[cfg.INDEX_TICKER]
    index_bad = idx["status"] == "rejected" or idx["action"] == "missing"
    if index_bad or bad_pct > max_bad_pct:
        overall = "failed"
    elif bad or any(v["status"] == "warn" for v in per.values()):
        overall = "degraded"
    else:
        overall = "ok"
    dates = [v["last_date"] for v in per.values() if v["last_date"]]
    report = dict(run_at=today.isoformat(timespec="seconds"), status=overall,
                  newest_candle=max(dates) if dates else None, oldest_candle=min(dates) if dates else None,
                  tickers=len(stocks), updated=sum(1 for v in per.values() if v["action"] == "updated"),
                  problem_tickers=bad, bad_pct=round(bad_pct, 1), index_ok=not index_bad, per_ticker=per)
    _atomic_write_text(json.dumps(report, indent=2), health_path())
    return report


# ---------------------------------------------------------------- guarded retrain
def retrain_if_due(max_age_days: int = 7, force: bool = False) -> dict:
    """Retrain the ranker when the model file is missing or older than max_age_days. The old model is restored when the
    new one fails its own honesty checks (walk-forward AUC below MIN_AUC, or the no-leakage check failed)."""
    from . import stock_ranker as sr
    path = Path(sr.MODEL_PATH)
    if path.exists() and not force:
        age_days = (time.time() - path.stat().st_mtime) / 86400
        if age_days < max_age_days:
            return dict(ran=False, reason=f"model is {age_days:.1f} days old (limit {max_age_days})")
    prices, index = sr.load_prices_from_cache()
    if index is None or not prices:
        return dict(ran=False, reason="no cached prices to train on")
    backup = path.with_suffix(".bak")
    had_old = path.exists()
    if had_old:
        shutil.copy2(path, backup)
    try:
        bundle = sr.train(prices, index, save=True)
    except Exception as exc:  # noqa: BLE001
        if had_old:
            shutil.copy2(backup, path)
        return dict(ran=True, accepted=False, reason=f"training failed: {type(exc).__name__}: {str(exc)[:120]}")
    wf = bundle.get("walk_forward") or {}
    auc, leak_ok = wf.get("auc"), wf.get("no_leakage_check")
    ok = bool(wf.get("ok")) and auc is not None and auc >= MIN_AUC and leak_ok is not False
    if ok:
        return dict(ran=True, accepted=True, auc=round(float(auc), 3), trained_through=bundle.get("trained_through"))
    if had_old:
        shutil.copy2(backup, path)
    else:
        path.unlink(missing_ok=True)
    return dict(ran=True, accepted=False, auc=(round(float(auc), 3) if auc is not None else None),
                reason="new model failed its checks (AUC below 0.50, leakage check failed, or walk-forward did not run); "
                       + ("previous model restored" if had_old else "no model kept"))


# ---------------------------------------------------------------- scheduling
def next_run(after: datetime, at: str = DEFAULT_AT) -> datetime:
    """Next weekday (Mon-Fri) at HH:MM India time strictly after `after`."""
    hh, mm = (int(x) for x in at.split(":"))
    t = after.astimezone(IST).replace(hour=hh, minute=mm, second=0, microsecond=0)
    if t <= after:
        t += timedelta(days=1)
    while t.weekday() >= 5:
        t += timedelta(days=1)
    return t


def run_once(retrain: bool = True, retrain_days: int = 7, max_bad_pct: float = MAX_BAD_PCT) -> dict:
    report = refresh(max_bad_pct=max_bad_pct)
    _log(f"refresh {report['status']}: {report['updated']} files updated, newest candle {report['newest_candle']}, "
         f"problem tickers: {', '.join(report['problem_tickers']) or 'none'}")
    if retrain and report["status"] != "failed":
        rt = retrain_if_due(retrain_days)
        report["retrain"] = rt
        _log(f"retrain: {rt}")
        _atomic_write_text(json.dumps(report, indent=2), health_path())
    return report


def needs_catch_up(now: Optional[datetime] = None, max_age_hours: float = 20.0) -> bool:
    """True when no health report exists or the last run is older than max_age_hours (so a fresh container, or one that
    was off over the last market close, refreshes immediately instead of waiting for tomorrow 16:30)."""
    now = now or _now()
    try:
        ran = datetime.fromisoformat(json.loads(health_path().read_text())["run_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return True
    if ran.tzinfo is None:
        ran = ran.replace(tzinfo=IST)
    return (now - ran) > timedelta(hours=max_age_hours)


def daemon(at: str, retrain: bool, retrain_days: int, max_bad_pct: float, catch_up: bool = False) -> None:
    _log(f"daemon started: refresh every weekday at {at} India time")
    if catch_up and needs_catch_up():
        _log("no recent refresh found: running one now")
        try:
            run_once(retrain, retrain_days, max_bad_pct)
        except Exception as exc:  # noqa: BLE001
            _log(f"run crashed: {type(exc).__name__}: {exc}")
    while True:
        due = next_run(_now(), at)
        _log(f"next run {due:%Y-%m-%d %H:%M} IST")
        while _now() < due:
            time.sleep(min(60.0, max((due - _now()).total_seconds(), 1.0)))
        try:
            run_once(retrain, retrain_days, max_bad_pct)
        except Exception as exc:  # noqa: BLE001   (one bad day must not stop the schedule)
            _log(f"run crashed: {type(exc).__name__}: {exc}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Validated refresh of the NSE stock price cache (real Yahoo Finance data).")
    ap.add_argument("--daemon", action="store_true", help="keep running; refresh every weekday at --at (India time)")
    ap.add_argument("--at", default=DEFAULT_AT, help="HH:MM India time for --daemon (default 16:30)")
    ap.add_argument("--catch-up", action="store_true",
                    help="with --daemon: refresh immediately if the last run is missing or older than 20 hours")
    ap.add_argument("--no-retrain", action="store_true", help="prices only; do not retrain the ranker")
    ap.add_argument("--retrain-days", type=int, default=7, help="retrain when the model is older than this (default 7)")
    ap.add_argument("--force-retrain", action="store_true")
    ap.add_argument("--max-bad-pct", type=float, default=MAX_BAD_PCT)
    a = ap.parse_args(argv)
    if a.daemon:
        daemon(a.at, not a.no_retrain, a.retrain_days, a.max_bad_pct, a.catch_up)
        return 0
    report = refresh(max_bad_pct=a.max_bad_pct)
    _log(f"refresh {report['status']}: {report['updated']} files updated, newest candle {report['newest_candle']}, "
         f"problem tickers: {', '.join(report['problem_tickers']) or 'none'}")
    if not a.no_retrain and report["status"] != "failed":
        report["retrain"] = retrain_if_due(a.retrain_days, force=a.force_retrain)
        _log(f"retrain: {report['retrain']}")
        _atomic_write_text(json.dumps(report, indent=2), health_path())
    print(f"health report: {health_path()}")
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
