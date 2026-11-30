"""
Phase 3 - Investment Recommendations (educational): configuration.

DATASET ASSUMPTIONS (taken only from the columns/rows shown by scripts\\inspect_phase3.py)
------------------------------------------------------------------------------------------
 1. NIFTY-50 folder: the inspection found exactly ONE csv, NIFTY50_index.csv, with columns
    ['Date','Open','High','Low','Close'], 2000-01-03 -> 2025-05-26, 6315 rows. There are NO
    per-stock csv files and no 'Adj Close', 'Volume' or 'Symbol' column. The loader reads every
    csv in the folder that has Date+Close; a file whose name contains "index" is treated as the
    index, any other file as a stock. Close is used as-is (no adjustment is possible).
 2. The index Close is a PRICE index (no dividends). Fund NAVs (growth option) include reinvested
    dividends, so a fund-vs-NIFTY comparison slightly flatters funds. Treat it as indicative.
 3. The index file ends 2025-05-26 but AMFI NAVs are dated 23-Nov-2026. If a yfinance cache of
    ^NSEI exists, rows after the Kaggle end date are appended from it. Otherwise beta and the
    backtest benchmark stop at the last common date and the output says so.
 4. NAVAll.txt: semicolon file with header
    'Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;
     Net Asset Value;Date'. Category lines look like 'Open Ended Schemes(Debt Scheme - Banking and
    PSU Fund)'. AMC lines look like 'Axis Mutual Fund'. NAV may be 'N.A.'. Date is dd-Mon-yyyy.
    It is a ONE-DAY snapshot; history comes from mfapi.in (dates dd-mm-yyyy, newest first).
 5. "Direct" = Plan column contains 'Direct'. "Growth" = Option column contains 'Growth' and
    not IDCW/Dividend. Regular plans and IDCW/dividend options are excluded by rule and counted.
 6. Fund age proxy: AMFI scheme codes are issued sequentially, so a lower code is treated as an
    older fund (longer history). This is an ASSUMPTION used only to pick candidates deterministically
    (one fund per AMC first); the final universe must still pass a real history check.
 7. No expense-ratio (TER), AUM or fund-manager data exists in the files. "Expense-aware" is
    implemented only as the direct-plan rule (direct plans have lower costs). TER is never invented.
 8. Fund categories follow AMFI wording ('Equity Scheme - Large Cap Fund', ...). The rules below
    are regexes on that text. If your file words a category differently, fund_universe.py prints
    which buckets came out empty.
 9. Risk-free rate: DEFAULT_RF = 6.0% p.a. is an ASSUMPTION. If an RBI csv with columns
    ['effective_date','repo_rate_pct'] is found in data\\raw\\investments\\macro\\ (or the legacy
    data\\macro\\ folder) the repo rate in force on each date is used instead (a policy-rate proxy,
    not a T-bill yield).
10. Returns are computed on NAV observations (already net of expense ratio). Annualisation uses
    252 periods per year. Gaps (weekends, holidays) are not filled.
11. Hybrid (balanced advantage / dynamic asset allocation / aggressive hybrid) funds are counted
    inside the EQUITY asset class (they hold part debt/arbitrage). Gold = gold funds-of-funds
    identified by category + the word 'gold' in the name. Liquid = liquid + money-market funds.
12. Backtest: annual rebalance on the first trading day of each year, ranks use only data up to
    that date, no transaction costs, taxes or exit loads. Universe is built from funds that exist
    TODAY (survivorship bias) and categories are as of today.
13. yfinance (^NSEI, GOLDBEES.NS, a few stocks) and CoinGecko are optional. CoinGecko is OFF.
    Stocks are only an "equity sleeve example" for education, never advice.
14. Monte Carlo: monthly log-normal returns; median growth = historical CAGR of the recommended
    mix; volatility = historical annualised volatility; fixed seed. Nominal rupees, no tax/inflation.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

try:  # never crash the console on odd characters in scheme names
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except Exception:
    pass

# ----------------------------------------------------------------------------- paths
ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw" / "investments"
NIFTY_DIR = RAW_DIR / "nifty50"
AMFI_DIR = RAW_DIR / "amfi"
MFAPI_CACHE_DIR = RAW_DIR / "mfapi_cache"
MACRO_DIR = RAW_DIR / "macro"
LEGACY_MACRO_DIR = DATA_DIR / "macro"            # rbi_repo_rate.csv made earlier by convert_rbi.py
PROCESSED_DIR = DATA_DIR / "processed" / "investments"
REPORTS_DIR = ROOT / "reports"
MODELS_DIR = ROOT / "models"

SCHEME_TABLE_CSV = PROCESSED_DIR / "scheme_table.csv"
UNIVERSE_CSV = PROCESSED_DIR / "fund_universe.csv"
METRICS_CSV = PROCESSED_DIR / "asset_metrics.csv"
UNIVERSE_REPORT_JSON = REPORTS_DIR / "universe_report.json"
BACKTEST_SUMMARY_CSV = REPORTS_DIR / "backtest_summary.csv"
BACKTEST_HOLDINGS_CSV = REPORTS_DIR / "backtest_holdings.csv"
RECOMMENDATIONS_JSON = REPORTS_DIR / "phase3_recommendations.json"
RECOMMENDER_ARTIFACT = MODELS_DIR / "phase3_recommender.joblib"

# ----------------------------------------------------------------------------- general
SEED = 42
TRADING_DAYS = 252
DEFAULT_RF = 0.06                      # assumption #9
OFFLINE = os.environ.get("PHASE3_OFFLINE", "0") == "1"   # set PHASE3_OFFLINE=1 to never touch the network

DISCLAIMER = (
    "Educational insights only, not licensed investment advice. "
    "Past performance does not guarantee future returns. "
    "This is not SEBI-registered advice."
)

# ----------------------------------------------------------------------------- networking
MFAPI_BASE_URL = "https://api.mfapi.in/mf"
HTTP_TIMEOUT = 15
RETRIES = 3
BACKOFF_SECONDS = 1.5
REQUEST_PAUSE = 0.15
CACHE_MAX_AGE_DAYS = 7
NET_FAILURES_BEFORE_OFFLINE = 3        # consecutive connection failures before going offline for the run

YF_START = "2010-01-01"
INDEX_TICKER = "^NSEI"
GOLD_TICKER = "GOLDBEES.NS"
YF_STOCK_TICKERS = ["RELIANCE.NS", "TCS.NS", "INFY.NS", "HDFCBANK.NS", "ICICIBANK.NS"]
YF_TICKERS = [INDEX_TICKER, GOLD_TICKER] + YF_STOCK_TICKERS

ENABLE_COINGECKO = False               # OFF by default
COINGECKO_URL = "https://api.coingecko.com/api/v3/coins/{coin}/market_chart"

# ----------------------------------------------------------------------------- metrics
METRIC_WINDOW_YEARS = 3                # window for vol / Sharpe / Sortino / drawdown / beta
MIN_OBS_FOR_RISK = 250
MIN_OBS_BETA = 120
MAX_FFILL_DAYS = 5
STALE_NAV_DAYS = 45                    # last NAV older than this (vs as-of date) -> 'stale_series'
HISTORY_TOLERANCE_DAYS = 10

# ----------------------------------------------------------------------------- risk bands
RISK_BANDS = [                          # (name, min_score, max_score)
    ("Conservative", 0, 19),
    ("Moderately Conservative", 20, 39),
    ("Moderate", 40, 59),
    ("Moderately Aggressive", 60, 79),
    ("Aggressive", 80, 100),
]
BAND_ORDER = [b[0] for b in RISK_BANDS]

# Hard caps: if the answer matches, the band cannot exceed max_band whatever the score is.
RISK_CAPS = [
    dict(question="horizon", option="lt_3", max_band="Moderately Conservative",
         why="Investment horizon is under 3 years: equity can fall for longer than that, so the band is capped."),
    dict(question="emergency_fund", option="none", max_band="Moderate",
         why="No emergency fund: a forced withdrawal during a market fall is likely, so the band is capped."),
    dict(question="loss_tolerance", option="sell_all", max_band="Moderately Conservative",
         why="You would sell everything after a 20% fall: that behaviour locks in losses, so the band is capped."),
]

# ----------------------------------------------------------------------------- allocation tables
ASSET_CLASSES = ["equity", "debt", "gold", "liquid"]

# Target % (equity, debt, gold, liquid). Each row sums to 100.
ALLOCATION_TABLE = {
    "Conservative":            {"equity": 15, "debt": 60, "gold": 5, "liquid": 20},
    "Moderately Conservative": {"equity": 30, "debt": 50, "gold": 7, "liquid": 13},
    "Moderate":                {"equity": 50, "debt": 35, "gold": 8, "liquid": 7},
    "Moderately Aggressive":   {"equity": 70, "debt": 20, "gold": 7, "liquid": 3},
    "Aggressive":              {"equity": 85, "debt": 5,  "gold": 8, "liquid": 2},
}
ALLOCATION_RATIONALE = {
    "Conservative": "Capital preservation first: mostly debt and liquid funds, a small equity slice for inflation protection.",
    "Moderately Conservative": "Debt-led with a meaningful equity slice; liquid funds keep near-term needs safe.",
    "Moderate": "Balanced growth and stability: roughly half in equity, a third in debt, gold as a diversifier.",
    "Moderately Aggressive": "Growth-oriented: equity dominates, debt and gold cushion drawdowns.",
    "Aggressive": "Maximum long-term growth: mostly equity with gold as the only meaningful diversifier.",
}

# Share of the equity sleeve by fund bucket (each row sums to 1.0). Small caps only for higher bands.
EQUITY_BUCKET_MIX = {
    "Conservative":            {"index": 0.40, "large_cap": 0.30, "hybrid": 0.30},
    "Moderately Conservative": {"index": 0.35, "large_cap": 0.35, "hybrid": 0.30},
    "Moderate":                {"large_cap": 0.35, "index": 0.25, "mid_cap": 0.25, "hybrid": 0.15},
    "Moderately Aggressive":   {"large_cap": 0.35, "index": 0.20, "mid_cap": 0.30, "small_cap": 0.15},
    "Aggressive":              {"large_cap": 0.30, "index": 0.20, "mid_cap": 0.25, "small_cap": 0.25},
}

BUCKET_TO_ASSET_CLASS = {
    "large_cap": "equity", "mid_cap": "equity", "small_cap": "equity", "index": "equity", "hybrid": "equity",
    "debt_banking_psu": "debt", "debt_corporate_bond": "debt",
    "debt_short_duration": "debt", "debt_low_duration": "debt",
    "liquid": "liquid", "gold": "gold",
}

# Composite rank score: percentile rank of each metric inside the asset class, weights sum to 1.
RANK_WEIGHTS = {"sharpe": 0.35, "cagr_3y": 0.30, "max_drawdown": 0.25, "sortino": 0.10}
FUNDS_PER_CLASS = {"equity": 5, "debt": 4, "gold": 3, "liquid": 3}
MIN_FUNDS_PER_CLASS = 3
MV_MAX_WEIGHT = 0.35                    # per-fund cap in the mean-variance comparison

# ----------------------------------------------------------------------------- universe rules
GLOBAL_NAME_EXCLUDE = (r"segregated|\bfmp\b|fixed (?:term|maturity)|interval|capital protection|"
                       r"\betf\b|bonus|wholesale|institutional")
CANDIDATE_OVERSAMPLE = 4                # candidates checked per quota slot
UNIVERSE_MIN_HISTORY_YEARS = 3.1
UNIVERSE_MAX_NAV_AGE_DAYS = 10          # vs AMFI snapshot date

UNIVERSE_RULES = [
    dict(bucket="large_cap", category_regex=r"equity scheme\s*-\s*large cap", name_regex=None, name_exclude=None, quota=4),
    dict(bucket="mid_cap", category_regex=r"equity scheme\s*-\s*mid cap", name_regex=None, name_exclude=None, quota=4),
    dict(bucket="small_cap", category_regex=r"equity scheme\s*-\s*small cap", name_regex=None, name_exclude=None, quota=4),
    dict(bucket="index", category_regex=r"index fund", name_regex=r"nifty\s*50\b|sensex",
         name_exclude=r"next|equal|arbitrage|alpha|momentum|quality|value|low vol|volatility|dividend", quota=3),
    dict(bucket="hybrid", category_regex=r"hybrid scheme\s*-\s*(?:balanced advantage|dynamic asset allocation|aggressive hybrid)",
         name_regex=None, name_exclude=None, quota=4),
    dict(bucket="debt_banking_psu", category_regex=r"debt scheme\s*-\s*banking and psu", name_regex=None, name_exclude=None, quota=2),
    dict(bucket="debt_corporate_bond", category_regex=r"debt scheme\s*-\s*corporate bond", name_regex=None, name_exclude=None, quota=2),
    dict(bucket="debt_short_duration", category_regex=r"debt scheme\s*-\s*short duration", name_regex=None, name_exclude=None, quota=2),
    dict(bucket="debt_low_duration", category_regex=r"debt scheme\s*-\s*low duration", name_regex=None, name_exclude=None, quota=2),
    dict(bucket="liquid", category_regex=r"debt scheme\s*-\s*(?:liquid|money market) fund", name_regex=None, name_exclude=None, quota=4),
    dict(bucket="gold", category_regex=r"gold|fof|fund of funds", name_regex=r"\bgold\b",
         name_exclude=r"silver|international|overseas|global|mining|equity", quota=3),
]

# ----------------------------------------------------------------------------- backtest / goal planner
BACKTEST_FIRST_YEAR = 2012
BACKTEST_MIN_ELIGIBLE = {"equity": 3, "debt": 2, "liquid": 1, "gold": 1}
INITIAL_INVESTMENT = 100000
MC_SIMS = 10000
MC_SEED = SEED


# ----------------------------------------------------------------------------- helpers
def ensure_dirs() -> None:
    for p in (RAW_DIR, NIFTY_DIR, AMFI_DIR, MFAPI_CACHE_DIR, MACRO_DIR, PROCESSED_DIR, REPORTS_DIR, MODELS_DIR):
        p.mkdir(parents=True, exist_ok=True)


def band_slug(band: str) -> str:
    return band.lower().replace(" ", "_")


def fmt_inr(x: float) -> str:
    """Indian digit grouping, e.g. 100000 -> 'Rs 1,00,000'."""
    x = float(x)
    neg = x < 0
    s = str(int(round(abs(x))))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if neg else "") + "Rs " + s


def to_jsonable(obj):
    """Recursively convert numpy / pandas objects (NaN -> None) so FastAPI and json can serialise."""
    import math
    import numpy as np
    import pandas as pd

    if obj is None or obj is pd.NaT:
        return None
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, pd.Timestamp):
        return None if pd.isna(obj) else str(obj.date())
    if isinstance(obj, pd.DataFrame):
        return to_jsonable(obj.to_dict(orient="records"))
    if isinstance(obj, pd.Series):
        return to_jsonable(obj.to_dict())
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if (math.isnan(f) or math.isinf(f)) else f
    return obj