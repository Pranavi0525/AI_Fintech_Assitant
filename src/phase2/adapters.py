"""
Adapters that convert three sources into the shared internal transaction schema:
  txn_id, user_id, timestamp, amount (always > 0), direction (debit/credit), description, merchant,
  category, channel (UPI/card/netbanking/cash/other), balance_after (optional)

  (a) the categorization card dataset      -> from_categorization_dataset()
  (b) mock ReBIT-style DEPOSIT AA JSON     -> from_aa_statement()   (sample files: write_mock_aa_files())
  (c) plain JSON from an API request       -> from_api_json()

Run  python -m src.phase2.adapters  to write the MOCK AA files and parse them as a self-test.
"""
import json
import random
import re
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from src.phase2 import config
from src.phase2.merchant_rules import rules_predict
from src.phase2.text_clean import extract_merchant

_NA_STRINGS = {"", "nan", "none", "null", "na", "n/a", "-", "--"}


# ----------------------------------------------------------------------------- helpers
def parse_amount(value):
    """Return (absolute_amount, is_negative). Handles '1,200.50', 'Rs. 450', '₹1,000 Dr', '$-77.00', '(500)'."""
    if value is None:
        return np.nan, False
    if isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, bool):
        v = float(value)
        if np.isnan(v):
            return np.nan, False
        return abs(v), v < 0
    s = str(value).strip()
    if s.lower() in _NA_STRINGS:
        return np.nan, False
    negative = ("(" in s and ")" in s) or "-" in s or bool(re.search(r"(?i)\bdr\.?\s*$", s))
    cleaned = re.sub(r"(?i)rs\.?|inr|usd|dr\.?|cr\.?|[₹$,\s()\-]", "", s)
    try:
        return abs(float(cleaned)), negative
    except ValueError:
        return np.nan, False


def norm_direction(value):
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    v = str(value).strip().lower()
    if v in {"debit", "dr", "d", "debited", "withdrawal", "expense", "out"}:
        return "debit"
    if v in {"credit", "cr", "c", "credited", "deposit", "income", "in"}:
        return "credit"
    return None


def norm_channel(mode, narration=""):
    m = str(mode or "").strip().upper()
    if m == "UPI":
        return "UPI"
    if m in {"CARD", "POS", "ECOM", "DEBIT CARD", "CREDIT CARD"}:
        return "card"
    if m in {"ATM", "CASH"}:
        return "cash"
    if m in {"NEFT", "IMPS", "RTGS", "FT", "NETBANKING", "ACH", "ECS", "NACH", "INTERNET"}:
        return "netbanking"
    n = str(narration or "").lower()
    if "upi" in n:
        return "UPI"
    if re.search(r"\b(pos|ecom)\b|card", n):
        return "card"
    if "atm" in n or "cash" in n:
        return "cash"
    if re.search(r"neft|imps|rtgs|nach", n):
        return "netbanking"
    return "other"


def _parse_ts(series):
    """Parse timestamps. A timezone suffix is dropped so the bank's local (IST) wall-clock time is kept."""
    s = series.astype(str).str.strip()
    has_t = s.str.contains(r"\dT\d", regex=True)
    s = s.where(~has_t, s.str.replace(r"(?:Z|[+-]\d{2}:?\d{2})$", "", regex=True))
    ts = pd.to_datetime(s, errors="coerce", format="ISO8601")
    miss = ts.isna() & (~s.str.lower().isin(_NA_STRINGS))
    if miss.any():
        ts.loc[miss] = pd.to_datetime(s[miss], errors="coerce", dayfirst=True, format="mixed")
    return ts


def _derive_merchant(description, direction):
    hit = rules_predict(description, direction)
    if hit and hit["merchant"]:
        return hit["merchant"]
    return extract_merchant(description)


def _finalize(df, source):
    """Enforce the schema: types, missing values, invalid rows and duplicates."""
    n0 = len(df)
    out = df.copy()
    for col in config.SCHEMA_COLUMNS:
        if col not in out.columns:
            out[col] = np.nan
    out["amount"] = pd.to_numeric(out["amount"], errors="coerce")
    if not pd.api.types.is_datetime64_any_dtype(out["timestamp"]):
        out["timestamp"] = _parse_ts(out["timestamp"])
    bad = out["amount"].isna() | (out["amount"] <= 0) | out["timestamp"].isna()
    n_bad = int(bad.sum())
    out = out[~bad].copy()

    out["txn_id"] = out["txn_id"].astype("object")
    fallback_ids = pd.Series([f"{source}-{i:06d}" for i in range(len(out))], index=out.index)
    out["txn_id"] = out["txn_id"].where(out["txn_id"].notna(), fallback_ids).astype(str)
    out["user_id"] = out["user_id"].astype("object").where(out["user_id"].notna(), "user_1").astype(str)
    out["direction"] = out["direction"].where(out["direction"].isin(["debit", "credit"]), "debit")
    out["description"] = out["description"].astype("object").where(out["description"].notna(), "").astype(str)

    merchant = out["merchant"].astype("object").where(out["merchant"].notna(), "").astype(str).str.strip()
    out["merchant"] = merchant
    mask = out["merchant"] == ""
    if mask.any():
        out.loc[mask, "merchant"] = [_derive_merchant(d, dr) for d, dr in
                                     zip(out.loc[mask, "description"], out.loc[mask, "direction"])]

    cat = out["category"].astype("object").where(out["category"].notna(), "").astype(str)
    out["category"] = cat.where(cat.isin(config.CATEGORY_SET), "")
    out["channel"] = out["channel"].where(out["channel"].isin(config.CHANNELS), "other")
    out["balance_after"] = pd.to_numeric(out["balance_after"], errors="coerce")

    before = len(out)
    out = out.drop_duplicates(subset=["txn_id"])
    out = out.drop_duplicates(subset=["user_id", "timestamp", "amount", "direction", "description"])
    n_dup = before - len(out)
    out = out.sort_values(["user_id", "timestamp"]).reset_index(drop=True)
    print(f"[adapter:{source}] rows in={n0:,} | dropped invalid (bad amount/date)={n_bad:,} | "
          f"dropped duplicates={n_dup:,} | rows out={len(out):,}")
    return out[config.SCHEMA_COLUMNS]


# ----------------------------------------------------------------------------- (a) categorization dataset
def load_mcc_descriptions():
    path = config.find_file("mcc_codes.json")
    with open(path, "r", encoding="utf-8") as fh:
        return {str(k): str(v) for k, v in json.load(fh).items()}


def load_card_transactions_sample(sample_fraction=config.SAMPLE_FRACTION, seed=config.SEED):
    """Chunked read of the 1.2 GB transactions_data.csv, keeping a random fraction of every chunk."""
    path = config.find_file("transactions_data.csv")
    usecols = ["id", "date", "client_id", "amount", "use_chip", "merchant_id", "merchant_city",
               "merchant_state", "mcc", "errors"]
    parts, total, kept = [], 0, 0
    print(f"[loader] reading {path} in chunks, keeping {sample_fraction:.2%} of rows ...")
    for i, chunk in enumerate(pd.read_csv(path, usecols=usecols, chunksize=1_000_000,
                                          dtype={"amount": str})):
        total += len(chunk)
        part = chunk.sample(frac=sample_fraction, random_state=seed + i)
        parts.append(part)
        kept += len(part)
        print(f"[loader] chunk {i + 1}: {total:,} rows read, {kept:,} kept")
    return pd.concat(parts, ignore_index=True)


def from_categorization_dataset(raw, mcc_descriptions=None):
    """Card dataset -> schema. Category is the PROXY label derived from MCC."""
    mcc_descriptions = mcc_descriptions or {}
    df = raw.copy()
    if "errors" in df.columns:
        n_err = int(df["errors"].notna().sum())
        df = df[df["errors"].isna()]
        print(f"[adapter:cards] dropped {n_err:,} declined rows (non-empty 'errors')")
    parsed = df["amount"].map(parse_amount)
    amount = parsed.map(lambda t: t[0])
    negative = parsed.map(lambda t: t[1])

    city = (df["merchant_city"].fillna("unknown").astype(str).str.lower()
            .str.replace(r"[^a-z0-9]+", "_", regex=True).str.strip("_"))
    city = city.where(city != "", "unknown")
    state = (df["merchant_state"].fillna("unknown").astype(str).str.lower()
             .str.replace(r"[^a-z0-9]+", "_", regex=True).str.strip("_"))
    state = state.where(state != "", "unknown")
    chip = df["use_chip"].fillna("unknown").astype(str).str.split().str[0].str.lower()
    mid = df["merchant_id"].astype(str)

    cat_lookup = {c: config.map_mcc(c, mcc_descriptions.get(str(c)))[0] for c in df["mcc"].unique()}
    out = pd.DataFrame({
        "txn_id": df["id"].astype(str),
        "user_id": df["client_id"].astype(str),
        "timestamp": pd.to_datetime(df["date"], errors="coerce"),
        "amount": amount,
        "direction": np.where(negative, "credit", "debit"),
        "description": "mid_" + mid + " city_" + city + " st_" + state + " chip_" + chip,
        "merchant": "mid_" + mid,
        "category": df["mcc"].map(cat_lookup),
        "channel": "card",
        "balance_after": np.nan,
    })
    return _finalize(out, "cards")


# ----------------------------------------------------------------------------- (b) mock ReBIT-style AA JSON
def _find_key(obj, names):
    names = {n.lower() for n in names}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in names:
                return v
        for v in obj.values():
            found = _find_key(v, names)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_key(v, names)
            if found is not None:
                return found
    return None


def from_aa_statement(source, user_id=None):
    """Parse a ReBIT-style DEPOSIT statement (file path or dict). Account info + Transactions.Transaction[]."""
    if isinstance(source, (str, Path)):
        with open(source, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
    else:
        obj = source
    if isinstance(obj, dict) and obj.get("_MOCK_DATA"):
        print(f"[adapter:aa] NOTE: this file is flagged MOCK DATA: {obj.get('_NOTICE', '')}")
    account = _find_key(obj, ["Account"]) or obj
    masked = _find_key(account, ["maskedAccNumber"]) or "XXXX"
    summary = _find_key(account, ["Summary"]) or {}
    currency = (summary.get("currency") if isinstance(summary, dict) else None) or "INR"
    if str(currency).upper() != "INR":
        print(f"[adapter:aa] WARNING: currency is {currency}, amounts are used as-is")

    txs = _find_key(obj, ["Transaction"])
    if txs is None:
        block = _find_key(obj, ["Transactions"])
        txs = block if isinstance(block, list) else (_find_key(block, ["Transaction"]) if block else None)
    if isinstance(txs, dict):
        txs = [txs]
    txs = txs or []

    uid = user_id or f"aa_{masked}"
    rows = []
    for i, tx in enumerate(txs):
        if not isinstance(tx, dict):
            continue
        desc = str(tx.get("narration") or "")
        amt, _ = parse_amount(tx.get("amount"))
        bal, bal_neg = parse_amount(tx.get("currentBalance"))
        rows.append({
            "txn_id": tx.get("txnId") or f"aa-{masked}-{i:05d}",
            "user_id": uid,
            "timestamp": tx.get("transactionTimestamp") or tx.get("valueDate"),
            "amount": amt,
            "direction": norm_direction(tx.get("type")) or "debit",
            "description": desc,
            "merchant": None,
            "category": "",
            "channel": norm_channel(tx.get("mode"), desc),
            "balance_after": -bal if bal_neg else bal,
        })
    if not rows:
        print("[adapter:aa] no transactions found")
        return pd.DataFrame(columns=config.SCHEMA_COLUMNS)
    df = pd.DataFrame(rows)
    df["timestamp"] = _parse_ts(df["timestamp"])
    return _finalize(df, "aa")


def _mock_transactions(seed, salary, rent, months=3, start_year=2026, start_month=9):
    rng = random.Random(seed)
    items = []

    def ref():
        return str(rng.randint(10 ** 11, 10 ** 12 - 1))

    def add(y, m, day, mode, typ, amount, narration):
        ts = datetime(y, m, min(day, 24), rng.randint(7, 22), rng.randint(0, 59), rng.randint(0, 59))
        items.append((ts, typ, mode, round(float(amount), 2), narration))

    for k in range(months):
        y, m = start_year, start_month + k
        mon = datetime(y, m, 1).strftime("%b").upper()
        add(y, m, 1, "FT", "CREDIT", salary, f"NEFT-N{ref()[:9]}-MOCK TECHNOLOGIES PVT LTD-SALARY {mon}")
        add(y, m, 3, "FT", "DEBIT", rent, f"IMPS-{ref()}-MOCK LANDLORD-HOUSE RENT {mon}")
        add(y, m, 5, "OTHERS", "DEBIT", 5000, f"NACH-DR-ZERODHA COIN SIP-{ref()[:8]}")
        add(y, m, 8, "UPI", "DEBIT", rng.uniform(1400, 2600),
            f"UPI/{ref()}/bescom@icici/BESCOM BILL PAYMENT/Payment from PhonePe")
        add(y, m, 10, "UPI", "DEBIT", 349, f"UPI/{ref()}/jio@icici/JIO PREPAID RECHARGE/Payment from PhonePe")
        add(y, m, 12, "CARD", "DEBIT", 649, f"ECOM PUR/NETFLIX COM/{ref()}")
        add(y, m, 15, "UPI", "DEBIT", 119, f"UPI/{ref()}/spotify@icici/SPOTIFY INDIA/AutoPay mandate")
        for _ in range(4):
            add(y, m, rng.randint(1, 24), "UPI", "DEBIT", rng.randint(180, 650),
                f"UPI/{ref()}/Swiggy/swiggy@icici/Payment from PhonePe")
        for _ in range(2):
            add(y, m, rng.randint(1, 24), "UPI", "DEBIT", rng.randint(200, 700),
                f"UPI-ZOMATO-zomato@hdfcbank-HDFC0{rng.randint(0, 999999):06d}-{ref()}-UPI")
        for _ in range(2):
            add(y, m, rng.randint(1, 24), "UPI", "DEBIT", rng.randint(500, 2400),
                f"UPI/{ref()}/BigBasket/bigbasket@hdfcbank/Payment from PhonePe")
        for _ in range(2):
            add(y, m, rng.randint(1, 24), "UPI", "DEBIT", rng.randint(90, 480),
                f"UPI/{ref()}/Uber India/uber@axisbank/Payment from PhonePe")
        for _ in range(2):
            add(y, m, rng.randint(1, 24), "CARD", "DEBIT", rng.randint(300, 4500),
                f"ECOM PUR/AMAZON PAY INDIA/{ref()}")
        add(y, m, rng.randint(1, 24), "ATM", "DEBIT", rng.choice([2000, 3000, 5000]),
            f"ATM WDL {ref()[:6]} BENGALURU")
        phone = str(rng.choice([9, 8, 7])) + str(rng.randint(10 ** 8, 10 ** 9 - 1))
        add(y, m, rng.randint(1, 24), "UPI", "DEBIT", rng.randint(300, 1500),
            f"UPI/{ref()}/{phone}@ybl/Sent using Paytm")
    items.sort(key=lambda t: t[0])
    return items


def write_mock_aa_files():
    """Write two clearly labelled MOCK ReBIT-style deposit statements to data\\processed\\mock_aa\\."""
    config.ensure_dirs()
    specs = [(11, 62000, 18000, "XXXXXX4521", "MOCK HOLDER ONE"),
             (12, 48000, 14000, "XXXXXX7788", "MOCK HOLDER TWO")]
    paths = []
    for n, (seed, salary, rent, masked, holder) in enumerate(specs, start=1):
        items = _mock_transactions(seed, salary, rent)
        balance = 40000.0
        txns = []
        for i, (ts, typ, mode, amount, narration) in enumerate(items, start=1):
            balance = balance + amount if typ == "CREDIT" else balance - amount
            txns.append({
                "txnId": f"MOCK-{n}-{i:06d}",
                "type": typ,
                "mode": mode,
                "amount": f"{amount:.2f}",
                "currentBalance": f"{balance:.2f}",
                "transactionTimestamp": ts.strftime("%Y-%m-%dT%H:%M:%S") + "+05:30",
                "valueDate": ts.strftime("%Y-%m-%d"),
                "narration": narration,
                "reference": f"MOCKREF{i:06d}",
            })
        doc = {
            "_MOCK_DATA": True,
            "_NOTICE": "MOCK DATA generated for a student project. Not a real bank statement, not a real "
                       "Account Aggregator payload. Format is modelled on the ReBIT deposit schema.",
            "Account": {
                "type": "deposit",
                "maskedAccNumber": masked,
                "version": "1.1-mock",
                "linkedAccRef": f"MOCK-LINK-{n:04d}",
                "Profile": {"Holders": {"type": "SINGLE", "Holder": {"name": holder}}},
                "Summary": {"currentBalance": f"{balance:.2f}", "currency": "INR", "type": "SAVINGS",
                            "branch": "MOCK BRANCH", "ifscCode": "MOCK0000001", "status": "ACTIVE",
                            "balanceDateTime": txns[-1]["transactionTimestamp"]},
                "Transactions": {"startDate": txns[0]["valueDate"], "endDate": txns[-1]["valueDate"],
                                 "Transaction": txns},
            },
        }
        path = config.MOCK_AA_DIR / f"MOCK_aa_statement_{n}.json"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
        paths.append(path)
        print(f"[mock-aa] wrote {path} ({len(txns)} transactions) - MOCK DATA")
    return paths


# ----------------------------------------------------------------------------- (c) plain API JSON
def _pick(d, names):
    for n in names:
        if n in d and d[n] is not None and not (isinstance(d[n], float) and np.isnan(d[n])):
            return d[n]
    return None


def from_api_json(payload, default_user_id="api_user"):
    """List of dicts, or {'transactions': [...]}, or a JSON string -> schema.
    Direction comes from direction/type if present; otherwise a negative amount means debit and a
    positive amount defaults to debit (this is an expense tracker)."""
    if isinstance(payload, str):
        payload = json.loads(payload)
    if isinstance(payload, dict):
        records = payload.get("transactions") or payload.get("Transactions") or payload.get("data") or [payload]
    else:
        records = list(payload)
    rows = []
    for r in records:
        if not isinstance(r, dict):
            continue
        desc = str(_pick(r, ["description", "narration", "remarks", "details"]) or "")
        amt, neg = parse_amount(_pick(r, ["amount", "amt", "value"]))
        direction = norm_direction(_pick(r, ["direction", "type", "txn_type", "dr_cr", "cr_dr"]))
        if direction is None:
            direction = "debit"
        bal, bal_neg = parse_amount(_pick(r, ["balance_after", "balance", "currentBalance"]))
        category = _pick(r, ["category"])
        if category is not None:
            lookup = {c.lower(): c for c in config.CATEGORIES}
            category = lookup.get(str(category).strip().lower(), "")
        rows.append({
            "txn_id": _pick(r, ["txn_id", "id", "txnId"]),
            "user_id": _pick(r, ["user_id", "userId", "customer_id"]) or default_user_id,
            "timestamp": _pick(r, ["timestamp", "transactionTimestamp", "datetime", "date", "valueDate"]),
            "amount": amt,
            "direction": direction,
            "description": desc,
            "merchant": _pick(r, ["merchant"]),
            "category": category or "",
            "channel": norm_channel(_pick(r, ["channel", "mode"]), desc),
            "balance_after": -bal if bal_neg else bal,
        })
    if not rows:
        return pd.DataFrame(columns=config.SCHEMA_COLUMNS)
    df = pd.DataFrame(rows)
    df["timestamp"] = _parse_ts(df["timestamp"].astype(object).where(df["timestamp"].notna(), ""))
    return _finalize(df, "api")


if __name__ == "__main__":
    for p in write_mock_aa_files():
        parsed = from_aa_statement(p)
        print(f"\n{p.name}: parsed {len(parsed)} rows (MOCK DATA)")
        print(parsed.head(8).to_string(index=False))