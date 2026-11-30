"""
Data loading for Phase 3: NIFTY-50 files, AMFI NAVAll.txt, mfapi.in history (cached),
optional yfinance and CoinGecko, RBI repo rate.  Never crashes when offline.

Run:  python -m src.phase3.data_loader                (parse files only, no network)
      python -m src.phase3.data_loader --refresh-yf   (also download ^NSEI, GOLDBEES.NS, stocks)
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

from src.phase3 import config as cfg

SKIPPED: List[str] = []                                  # human-readable list of what was skipped
_NET = {"fails": 0, "offline": cfg.OFFLINE}
_REPO_CACHE: Dict[str, Optional[pd.DataFrame]] = {}

DEFAULT_HEADER = ["scheme code", "isin div payout/ isin growth", "isin div reinvestment", "scheme name",
                  "plan", "option", "net asset value", "date"]
_CAT_RE = re.compile(r"^(?:open|close|closed|interval)[\w\s-]*?schemes?\s*\((.*)\)\s*$", re.I)


# ============================================================================ network state
def network_allowed() -> bool:
    return not _NET["offline"]


def _net_failure(reason: str) -> None:
    _NET["fails"] += 1
    if _NET["fails"] >= cfg.NET_FAILURES_BEFORE_OFFLINE and not _NET["offline"]:
        _NET["offline"] = True
        print(f"  [offline] {reason} - {cfg.NET_FAILURES_BEFORE_OFFLINE} connection failures in a row; "
              f"switching to cached files only for the rest of this run.")


def _net_success() -> None:
    _NET["fails"] = 0


# ============================================================================ NIFTY-50
def load_nifty_prices(verbose: bool = True):
    """Return (index_df, stocks_close_wide, info). Uses only columns Date/Open/High/Low/Close."""
    info = {"files": [], "index_file": None, "stock_files": [], "notes": []}
    index_df = None
    stocks: Dict[str, pd.Series] = {}
    files = sorted(cfg.NIFTY_DIR.glob("*.csv")) if cfg.NIFTY_DIR.exists() else []
    if not files:
        info["notes"].append(f"No csv found in {cfg.NIFTY_DIR}")
    for f in files:
        try:
            df = pd.read_csv(f)
        except Exception as exc:
            info["notes"].append(f"{f.name}: unreadable ({exc})")
            continue
        if "Date" not in df.columns or "Close" not in df.columns:
            info["notes"].append(f"{f.name}: skipped (needs Date and Close columns, found {list(df.columns)})")
            continue
        df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
        for c in ("Open", "High", "Low", "Close"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["Date", "Close"]).drop_duplicates("Date").sort_values("Date").set_index("Date")
        info["files"].append(f.name)
        if "index" in f.stem.lower():
            index_df = df
            info["index_file"] = f.name
        else:
            stocks[f.stem] = df["Close"]
            info["stock_files"].append(f.name)
    if not stocks:
        info["notes"].append("No per-stock NIFTY-50 files present (only index-level data was found).")
    wide = pd.DataFrame(stocks) if stocks else pd.DataFrame()
    if verbose:
        print(f"[nifty] files: {info['files']}")
        if index_df is not None:
            print(f"[nifty] index rows={len(index_df)} range={index_df.index.min().date()} -> {index_df.index.max().date()}")
        for n in info["notes"]:
            print(f"[nifty] note: {n}")
    return index_df, wide, info


# ============================================================================ AMFI NAVAll.txt
def find_navall() -> Optional[Path]:
    if not cfg.AMFI_DIR.exists():
        return None
    for p in cfg.AMFI_DIR.iterdir():
        if p.name.lower() == "navall.txt":                # file may be named navall.txt or NAVAll.txt
            return p
    txts = sorted(cfg.AMFI_DIR.glob("*.txt"))
    return txts[0] if txts else None


def _decode(path: Path) -> Tuple[str, str]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1"), "latin-1"


def _col(header: List[str], *needles: str, default: Optional[int] = None) -> Optional[int]:
    for i, h in enumerate(header):
        if all(n in h for n in needles):
            return i
    return default


def parse_navall(path: Optional[Path] = None) -> Tuple[pd.DataFrame, dict]:
    path = Path(path) if path else find_navall()
    if path is None or not path.exists():
        raise FileNotFoundError(f"NAVAll.txt not found in {cfg.AMFI_DIR}")
    text, enc = _decode(path)
    header = list(DEFAULT_HEADER)
    category = amc = ""
    rows = []
    st = dict(file=path.name, encoding=enc, lines=0, blank=0, category_lines=0, amc_lines=0,
              scheme_rows=0, malformed=0, nav_missing=0, duplicate_codes=0)
    for raw_line in text.splitlines():
        st["lines"] += 1
        line = raw_line.strip()
        if not line:
            st["blank"] += 1
            continue
        if ";" not in line:
            m = _CAT_RE.match(line)
            if m:
                category = m.group(1).strip()
                st["category_lines"] += 1
            elif "scheme" in line.lower() and "(" in line and line.endswith(")"):
                category = line[line.index("(") + 1:-1].strip()
                st["category_lines"] += 1
            else:
                amc = line
                st["amc_lines"] += 1
            continue
        parts = [p.strip() for p in line.split(";")]
        if parts[0].lower().startswith("scheme code"):
            header = [h.lower() for h in parts]
            continue
        if len(parts) == len(header) + 1 and parts[-1] == "":
            parts = parts[:-1]
        if len(parts) != len(header) or not parts[0].isdigit():
            st["malformed"] += 1
            continue
        i_isin1 = _col(header, "isin", default=1)
        i_isin2 = _col(header, "reinvest", default=2)
        i_name = _col(header, "scheme name", default=3)
        i_plan = _col(header, "plan")
        i_opt = _col(header, "option")
        i_nav = _col(header, "net asset", default=len(header) - 2)
        i_date = _col(header, "date", default=len(header) - 1)
        isin1 = parts[i_isin1] if i_isin1 is not None else ""
        isin2 = parts[i_isin2] if i_isin2 is not None else ""
        rows.append(dict(
            scheme_code=parts[0], scheme_name=parts[i_name],
            isin=isin1 if isin1 not in ("", "-") else (isin2 if isin2 not in ("", "-") else ""),
            isin_reinvest=isin2 if isin2 != "-" else "",
            category=category, amc=amc,
            plan=parts[i_plan] if i_plan is not None else "",
            option=parts[i_opt] if i_opt is not None else "",
            nav_raw=parts[i_nav], date_raw=parts[i_date]))
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError("NAVAll.txt parsed to zero scheme rows - check the file format.")
    df["nav"] = pd.to_numeric(df["nav_raw"], errors="coerce")          # 'N.A.' -> NaN
    df["date"] = pd.to_datetime(df["date_raw"], format="%d-%b-%Y", errors="coerce")
    st["nav_missing"] = int(df["nav"].isna().sum())
    n_before = len(df)
    df = df.drop_duplicates("scheme_code", keep="first")
    st["duplicate_codes"] = n_before - len(df)
    st["scheme_rows"] = len(df)
    grp = df["category"].str.split(" - ", n=1, expand=True)
    df["category_group"] = grp[0]
    df["subcategory"] = grp[1] if grp.shape[1] > 1 else ""
    cols = ["scheme_code", "scheme_name", "isin", "category", "amc", "nav", "date",
            "plan", "option", "isin_reinvest", "category_group", "subcategory"]
    return df[cols].reset_index(drop=True), st


def load_scheme_table(refresh: bool = False, verbose: bool = True) -> pd.DataFrame:
    cfg.ensure_dirs()
    src = find_navall()
    if (not refresh and cfg.SCHEME_TABLE_CSV.exists() and src is not None
            and cfg.SCHEME_TABLE_CSV.stat().st_mtime >= src.stat().st_mtime):
        df = pd.read_csv(cfg.SCHEME_TABLE_CSV, dtype={"scheme_code": str}, parse_dates=["date"]).fillna({"plan": "", "option": ""})
        if verbose:
            print(f"[amfi] loaded cached scheme table: {len(df)} schemes (AMFI NAV date {df['date'].max().date()})")
        return df
    df, st = parse_navall(src)
    df.to_csv(cfg.SCHEME_TABLE_CSV, index=False)
    if verbose:
        print(f"[amfi] parsed {st['file']} (encoding {st['encoding']}): {st['scheme_rows']} schemes, "
              f"{st['category_lines']} category lines, {st['amc_lines']} AMC lines, {st['blank']} blank lines")
        print(f"[amfi] N.A./missing NAV rows: {st['nav_missing']} | malformed rows skipped: {st['malformed']} | "
              f"duplicate codes dropped: {st['duplicate_codes']}")
        print(f"[amfi] AMFI NAV snapshot date: {df['date'].max().date()} | saved {cfg.SCHEME_TABLE_CSV}")
    return df


# ============================================================================ mfapi.in
def _cache_file(code: str) -> Path:
    return cfg.MFAPI_CACHE_DIR / f"{code}.json"


def _parse_mfapi(payload: dict, code: str = "") -> pd.Series:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not data:
        return pd.Series(dtype=float, name=code)
    df = pd.DataFrame(data)
    if not {"date", "nav"}.issubset(df.columns):
        return pd.Series(dtype=float, name=code)
    df["date"] = pd.to_datetime(df["date"], format="%d-%m-%Y", errors="coerce")
    df["nav"] = pd.to_numeric(df["nav"], errors="coerce")
    df = df.dropna().drop_duplicates("date").sort_values("date")
    df = df[df["nav"] > 0]
    return pd.Series(df["nav"].values, index=pd.DatetimeIndex(df["date"]), name=str(code))


def fetch_mfapi(code, max_age_days: Optional[float] = None) -> Tuple[Optional[pd.Series], str, Optional[dict]]:
    """Return (nav_series, source, meta). source: cache | live | stale-cache | missing."""
    code = str(code)
    cfg.MFAPI_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_file(code)
    max_age = cfg.CACHE_MAX_AGE_DAYS if max_age_days is None else max_age_days
    cached, age = None, None
    if path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            age = (time.time() - path.stat().st_mtime) / 86400.0
        except Exception:
            cached = None
    if cached is not None and age is not None and age <= max_age:
        s = _parse_mfapi(cached, code)
        if len(s):
            return s, "cache", cached.get("meta")
    conn_failed = False
    if network_allowed():
        url = f"{cfg.MFAPI_BASE_URL}/{code}"
        for attempt in range(1, cfg.RETRIES + 1):
            try:
                r = requests.get(url, timeout=cfg.HTTP_TIMEOUT, headers={"User-Agent": "Mozilla/5.0 (educational project)"})
                if r.status_code == 200:
                    payload = r.json()
                    s = _parse_mfapi(payload, code)
                    if len(s):
                        path.write_text(json.dumps(payload), encoding="utf-8")
                        _net_success()
                        time.sleep(cfg.REQUEST_PAUSE)
                        return s, "live", payload.get("meta")
                    SKIPPED.append(f"{code}: mfapi.in returned no NAV rows")
                    break
                if r.status_code in (429, 500, 502, 503, 504):
                    time.sleep(cfg.BACKOFF_SECONDS * attempt * (3 if r.status_code == 429 else 1))
                    continue
                SKIPPED.append(f"{code}: mfapi.in HTTP {r.status_code}")
                break
            except (requests.ConnectionError, requests.Timeout):
                conn_failed = True
                time.sleep(cfg.BACKOFF_SECONDS * attempt)
            except ValueError:
                SKIPPED.append(f"{code}: mfapi.in returned invalid JSON")
                break
        if conn_failed:
            _net_failure("mfapi.in unreachable")
    if cached is not None:
        s = _parse_mfapi(cached, code)
        if len(s):
            return s, "stale-cache", cached.get("meta")
    SKIPPED.append(f"{code}: no live data and no cache (offline or API error)")
    return None, "missing", None


def load_fund_prices(codes, prefer_cache: bool = False, verbose: bool = True) -> Tuple[pd.DataFrame, Dict[str, str]]:
    """Wide DataFrame (date x scheme_code) of NAVs plus a {code: source} status map."""
    codes = [str(c) for c in codes]
    series, status = [], {}
    for i, code in enumerate(codes, 1):
        s, src, _ = fetch_mfapi(code, max_age_days=(1e9 if prefer_cache else None))
        status[code] = src
        if s is not None and len(s):
            series.append(s.rename(code))
            if verbose:
                print(f"  [{i}/{len(codes)}] {code}: {src:<11} {len(s)} NAVs {s.index.min().date()} -> {s.index.max().date()}")
        elif verbose:
            print(f"  [{i}/{len(codes)}] {code}: SKIPPED ({src})")
    if not series:
        return pd.DataFrame(), status
    return pd.concat(series, axis=1).sort_index(), status


# ============================================================================ yfinance (optional)
def _yf_path(ticker: str) -> Path:
    return cfg.PROCESSED_DIR / f"yf_{re.sub(r'[^A-Za-z0-9]+', '_', ticker).strip('_')}.csv"


def load_yf_cached(ticker: str) -> Optional[pd.Series]:
    p = _yf_path(ticker)
    if not p.exists():
        return None
    try:
        df = pd.read_csv(p, index_col=0, parse_dates=True)
        s = pd.to_numeric(df["Close"], errors="coerce").dropna()
        s.name = ticker
        return s.sort_index() if len(s) else None
    except Exception:
        return None


def download_yf(ticker: str, refresh: bool = True) -> Tuple[Optional[pd.Series], str]:
    cfg.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    if refresh and network_allowed():
        try:
            import yfinance as yf
        except ImportError:
            SKIPPED.append(f"{ticker}: yfinance not installed")
            yf = None
        if yf is not None:
            for attempt in range(1, cfg.RETRIES + 1):
                try:
                    df = yf.Ticker(ticker).history(start=cfg.YF_START, auto_adjust=True, actions=False, timeout=cfg.HTTP_TIMEOUT)
                    if df is None or df.empty:
                        raise ValueError("empty response")
                    idx = pd.to_datetime(df.index)
                    if getattr(idx, "tz", None) is not None:
                        idx = idx.tz_localize(None)
                    keep = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in df.columns]
                    out = df[keep].copy()
                    out.index = idx.normalize()
                    out.index.name = "Date"
                    out.to_csv(_yf_path(ticker))
                    return out["Close"], "live"
                except Exception as exc:
                    msg = f"{type(exc).__name__}: {exc}"
                    rate = "RateLimit" in type(exc).__name__ or "Too Many" in str(exc) or "429" in str(exc)
                    print(f"  [yfinance] {ticker} attempt {attempt}/{cfg.RETRIES} failed: {msg[:90]}")
                    time.sleep(cfg.BACKOFF_SECONDS * attempt * (4 if rate else 1))
    s = load_yf_cached(ticker)
    if s is not None:
        return s, "cache"
    SKIPPED.append(f"{ticker}: yfinance unavailable and no cache")
    return None, "missing"


def download_market_assets(refresh: bool = True) -> Dict[str, str]:
    status = {}
    for t in cfg.YF_TICKERS:
        s, src = download_yf(t, refresh=refresh)
        status[t] = src
        print(f"  [yfinance] {t}: {src}" + (f" ({len(s)} rows, last {s.index.max().date()})" if s is not None else ""))
        if src == "live":
            time.sleep(1.0)
    return status


def load_index_series(verbose: bool = False) -> Tuple[pd.Series, dict]:
    """NIFTY 50 index Close: Kaggle csv, extended with yfinance cache rows after the csv ends."""
    info = {"kaggle_end": None, "yf_end": None, "source": "none", "last_date": None}
    idx_df, _, _ = load_nifty_prices(verbose=False)
    kaggle = idx_df["Close"] if idx_df is not None else None
    yf_s = load_yf_cached(cfg.INDEX_TICKER)
    if kaggle is not None:
        info["kaggle_end"] = str(kaggle.index.max().date())
    if yf_s is not None:
        info["yf_end"] = str(yf_s.index.max().date())
    if kaggle is not None and yf_s is not None:
        combined = pd.concat([kaggle, yf_s[yf_s.index > kaggle.index.max()]]).sort_index()
        info["source"] = "kaggle csv + yfinance rows after csv end"
    elif kaggle is not None:
        combined, info["source"] = kaggle, "kaggle csv only"
    elif yf_s is not None:
        combined, info["source"] = yf_s, "yfinance cache only"
    else:
        combined = pd.Series(dtype=float)
    combined = combined[~combined.index.duplicated(keep="last")].sort_index()
    if len(combined):
        info["last_date"] = str(combined.index.max().date())
    if verbose:
        print(f"[index] source={info['source']} last_date={info['last_date']}")
    return combined, info


def market_snapshot() -> dict:
    idx, info = load_index_series()
    out = {"index": None, "gold_etf": None, "notes": []}
    if len(idx):
        out["index"] = {"name": "NIFTY 50", "level": float(idx.iloc[-1]), "date": str(idx.index[-1].date()), "source": info["source"]}
    else:
        out["notes"].append("No NIFTY 50 data cached.")
    g = load_yf_cached(cfg.GOLD_TICKER)
    if g is not None:
        out["gold_etf"] = {"name": cfg.GOLD_TICKER, "level": float(g.iloc[-1]), "date": str(g.index[-1].date()), "source": "yfinance cache"}
    else:
        out["notes"].append("GOLDBEES.NS not cached. Run: python -m src.phase3.data_loader --refresh-yf")
    return out


# ============================================================================ CoinGecko (OFF by default)
def load_coingecko(coin_id: str = "bitcoin", days: int = 365) -> Optional[pd.Series]:
    if not cfg.ENABLE_COINGECKO:
        print("[coingecko] loader is OFF (config.ENABLE_COINGECKO = False).")
        return None
    path = cfg.PROCESSED_DIR / f"coingecko_{coin_id}.csv"
    if network_allowed():
        try:
            r = requests.get(cfg.COINGECKO_URL.format(coin=coin_id), params={"vs_currency": "inr", "days": days},
                             timeout=cfg.HTTP_TIMEOUT)
            r.raise_for_status()
            df = pd.DataFrame(r.json()["prices"], columns=["ms", "price"])
            df["Date"] = pd.to_datetime(df["ms"], unit="ms").dt.normalize()
            s = df.drop_duplicates("Date", keep="last").set_index("Date")["price"]
            s.to_frame("Close").to_csv(path)
            return s
        except Exception as exc:
            print(f"[coingecko] live fetch failed ({type(exc).__name__}); trying cache")
    if path.exists():
        return pd.read_csv(path, index_col=0, parse_dates=True)["Close"]
    SKIPPED.append(f"coingecko {coin_id}: unavailable and no cache")
    return None


# ============================================================================ risk-free rate
def load_repo_rate() -> Optional[pd.DataFrame]:
    if "repo" in _REPO_CACHE:
        return _REPO_CACHE["repo"]
    cands = sorted(cfg.MACRO_DIR.glob("*.csv")) if cfg.MACRO_DIR.exists() else []
    cands.append(cfg.LEGACY_MACRO_DIR / "rbi_repo_rate.csv")
    repo = None
    for p in cands:
        if not p.exists():
            continue
        try:
            df = pd.read_csv(p)
        except Exception:
            continue
        if {"effective_date", "repo_rate_pct"}.issubset(df.columns):
            df["effective_date"] = pd.to_datetime(df["effective_date"], errors="coerce").astype("datetime64[ns]")
            df["repo_rate_pct"] = pd.to_numeric(df["repo_rate_pct"], errors="coerce")
            repo = df.dropna(subset=["effective_date", "repo_rate_pct"]).sort_values("effective_date")[["effective_date", "repo_rate_pct"]]
            repo = repo.reset_index(drop=True)
            break
    _REPO_CACHE["repo"] = repo
    return repo


def rf_series(dates) -> pd.Series:
    """Annual risk-free rate in force on each date (uses only rates effective on/before the date)."""
    dates = pd.DatetimeIndex(dates).sort_values()
    repo = load_repo_rate()
    if repo is None or repo.empty or len(dates) == 0:
        return pd.Series(cfg.DEFAULT_RF, index=dates)
    left = pd.DataFrame({"date": dates.astype("datetime64[ns]")})
    m = pd.merge_asof(left, repo, left_on="date", right_on="effective_date")
    return pd.Series((m["repo_rate_pct"] / 100.0).fillna(cfg.DEFAULT_RF).values, index=dates)


def rf_asof(date) -> float:
    return float(rf_series([pd.Timestamp(date)]).iloc[0])


def rf_description() -> str:
    repo = load_repo_rate()
    if repo is None or repo.empty:
        return f"default assumption {cfg.DEFAULT_RF:.2%} (no RBI repo file found)"
    last = repo.iloc[-1]
    return f"RBI repo rate as risk-free proxy (latest {last['repo_rate_pct']:.2f}% effective {last['effective_date'].date()})"


# ============================================================================ CLI
def main() -> None:
    ap = argparse.ArgumentParser(description="Phase 3 data loader")
    ap.add_argument("--refresh-yf", action="store_true", help="download ^NSEI, GOLDBEES.NS and sample stocks via yfinance")
    ap.add_argument("--refresh-amfi", action="store_true", help="re-parse NAVAll.txt")
    args = ap.parse_args()
    cfg.ensure_dirs()
    print("=" * 78)
    print("PHASE 3 - DATA LOADER")
    print("=" * 78)
    load_nifty_prices()
    sch = load_scheme_table(refresh=args.refresh_amfi)
    print(f"[amfi] category lines found: {sch['category'].nunique()} distinct categories")
    if args.refresh_yf:
        print("[yfinance] downloading (falls back to cache if unreachable)...")
        download_market_assets(refresh=True)
    else:
        print("[yfinance] skipped (use --refresh-yf to download). Cached files are used if present.")
    idx, info = load_index_series(verbose=True)
    if info["kaggle_end"] and info["last_date"] == info["kaggle_end"]:
        print(f"  WARNING: index data ends {info['kaggle_end']} while AMFI NAVs are dated {sch['date'].max().date()}. "
              f"Run with --refresh-yf so beta and the backtest benchmark cover recent months.")
    print(f"[risk-free] {rf_description()}")
    if SKIPPED:
        print("Skipped items:")
        for s in SKIPPED:
            print("  -", s)
    print(cfg.DISCLAIMER)


if __name__ == "__main__":
    main()