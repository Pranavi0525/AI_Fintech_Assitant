"""Memory-efficient loaders, time-based split and the fitted Preprocessor.

Preprocessor lives here (a module that is only ever imported) so that joblib can
unpickle it from the training scripts, explain.py and the API alike.
"""
import numpy as np
import pandas as pd

import config

PAYSIM_MONEY = ["amount", "oldbalanceOrg", "newbalanceOrig", "oldbalanceDest", "newbalanceDest"]
PAYSIM_BALANCES = PAYSIM_MONEY[1:]
ULB_V = [f"V{i}" for i in range(1, 29)]

# Standard IEEE-CIS text columns. Everything else in the two files is numeric.
IEEE_TEXT = (
    ["ProductCD", "card4", "card6", "P_emaildomain", "R_emaildomain", "DeviceType", "DeviceInfo"]
    + [f"M{i}" for i in range(1, 10)]
    + [f"id_{i}" for i in (12, 15, 16, 23, 27, 28, 29, 30, 31, 33, 34, 35, 36, 37, 38)]
)


def _require(path):
    if not path.exists():
        raise FileNotFoundError(f"Data file not found: {path}")
    return path


def _mb(df: pd.DataFrame) -> float:
    return df.memory_usage(deep=True).sum() / 1024 ** 2


def load_ulb() -> pd.DataFrame:
    path = _require(config.ULB_FILE)
    header = pd.read_csv(path, nrows=0).columns
    dtypes = {c: "float32" for c in header if c != "Class"}
    dtypes["Class"] = "int8"
    # Some copies of this file store Class as quoted text; the C parser handles that.
    df = pd.read_csv(path, dtype=dtypes)
    print(f"[load] ULB {df.shape}, {_mb(df):.0f} MB")
    return df


def load_paysim() -> pd.DataFrame:
    matches = sorted(config.PAYSIM_DIR.glob(config.PAYSIM_PATTERN))
    if not matches:
        raise FileNotFoundError(f"No {config.PAYSIM_PATTERN} file in {config.PAYSIM_DIR}")
    # Money stays float64: balances reach tens of millions, where float32 rounds by
    # several units and would corrupt the balance-error features.
    dtypes = {c: "float64" for c in PAYSIM_MONEY}
    dtypes.update({"step": "int16", "type": "category", "isFraud": "int8"})
    # nameOrig, nameDest (identifiers) and isFlaggedFraud (a rule-based flag) are never loaded.
    df = pd.read_csv(matches[0], usecols=list(dtypes), dtype=dtypes)
    print(f"[load] PaySim {df.shape}, {_mb(df):.0f} MB")
    return df


def _read_ieee(path) -> pd.DataFrame:
    header = pd.read_csv(_require(path), nrows=0).columns
    ints = {"TransactionID": "int32", "TransactionDT": "int32", "isFraud": "int8"}
    dtypes = {c: ints.get(c, "category" if c in IEEE_TEXT else "float32") for c in header}
    return pd.read_csv(path, dtype=dtypes)


def load_ieee(use_cache: bool = True) -> pd.DataFrame:
    """Left join of transactions with identity. Delete data\\cache if the CSVs change."""
    cache = config.CACHE_DIR / "ieee_merged.parquet"
    if use_cache and cache.exists():
        df = pd.read_parquet(cache)
        print(f"[load] IEEE from cache {df.shape}, {_mb(df):.0f} MB")
        return df
    print("[load] Reading IEEE CSVs (this takes a few minutes) ...")
    transactions = _read_ieee(config.IEEE_TRANSACTION_FILE)
    identity = _read_ieee(config.IEEE_IDENTITY_FILE)
    df = transactions.merge(identity, on="TransactionID", how="left", validate="one_to_one")
    del transactions, identity
    print(f"[load] IEEE merged {df.shape}, {_mb(df):.0f} MB")
    if use_cache:
        try:
            config.ensure_dirs()
            df.to_parquet(cache, index=False)
        except ImportError:
            print("[load] pyarrow not installed, skipping the parquet cache")
    return df


LOADERS = {"ulb": load_ulb, "paysim": load_paysim, "ieee": load_ieee}


def time_split(df: pd.DataFrame, time_col: str):
    """Return (train_idx, val_idx, test_idx) as positional indices, ordered by time.

    Boundaries are time VALUES, so rows sharing a timestamp never straddle two splits.
    """
    times = df[time_col].to_numpy()
    order = np.argsort(times, kind="stable")
    ordered = times[order]
    n = len(ordered)
    t_val = ordered[int(n * config.TRAIN_FRAC)]
    t_test = ordered[int(n * (config.TRAIN_FRAC + config.VAL_FRAC))]
    a = np.searchsorted(ordered, t_val, side="left")
    b = np.searchsorted(ordered, t_test, side="left")
    return order[:a], order[a:b], order[b:]


class Preprocessor:
    """Turns raw transactions into a float32 feature table. fit() sees TRAINING rows only.

    NaN is deliberately kept: XGBoost and LightGBM handle it natively. Median
    imputation and scaling for Logistic Regression / Random Forest are steps of
    those models' sklearn Pipelines, which are also fitted on training rows only.
    """

    def __init__(self, dataset: str, use_balances: bool = True):
        if dataset not in config.DATASETS:
            raise ValueError(f"Unknown dataset: {dataset}")
        self.dataset = dataset
        self.use_balances = use_balances

    def fit(self, df: pd.DataFrame):
        if self.dataset == "ulb":
            self.input_columns = ["Time", *ULB_V, "Amount"]
            self.required_columns = list(self.input_columns)
        elif self.dataset == "paysim":
            money = PAYSIM_MONEY if self.use_balances else ["amount"]
            self.input_columns = ["step", "type", *money]
            self.required_columns = list(self.input_columns)
            self.type_categories = sorted(df["type"].dropna().astype(str).unique())
        else:
            self._fit_ieee(df)
        self.feature_names = list(self._build(df.head(5)).columns)
        return self

    def _fit_ieee(self, df):
        excluded = {"TransactionID", "isFraud", "TransactionDT"}
        candidates = [c for c in df.columns if c not in excluded]
        missing = df[candidates].isna().mean()
        kept = [c for c in candidates if missing[c] <= config.IEEE_MAX_MISSING
                and df[c].nunique(dropna=True) > 1]
        self.dropped_columns = sorted(set(candidates) - set(kept))
        self.categorical = [c for c in kept if c in IEEE_TEXT]
        self.numeric = [c for c in kept if c not in IEEE_TEXT]
        self.label_maps, self.freq_maps = {}, {}
        for col in self.categorical:
            values = df[col].dropna().astype(str)
            if values.nunique() <= config.IEEE_LABEL_ENCODE_MAX:
                self.label_maps[col] = {v: i for i, v in enumerate(sorted(values.unique()))}
            else:
                self.freq_maps[col] = (values.value_counts() / len(df)).to_dict()
        self.extra_freq = {}
        for col in config.IEEE_EXTRA_FREQ:
            if col in self.numeric:
                freq = df[col].value_counts() / len(df)
                self.extra_freq[col] = {float(k): float(v) for k, v in freq.items()}
        self.input_columns = ["TransactionDT", *kept]
        self.required_columns = ["TransactionDT", "TransactionAmt", "ProductCD"]

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        return self._build(df)[self.feature_names]

    def _build(self, df):
        out = {}
        if self.dataset == "ulb":
            for col in [*ULB_V, "Amount"]:
                out[col] = df[col].to_numpy(dtype="float32")
            # Assumption: Time is seconds since the first row, so this is a relative
            # hour. Raw Time is excluded because later splits lie outside its train range.
            out["relative_hour"] = (df["Time"].to_numpy(dtype="float64") // 3600) % 24
        elif self.dataset == "paysim":
            money = {c: df[c].to_numpy(dtype="float64")
                     for c in (PAYSIM_MONEY if self.use_balances else ["amount"])}
            out.update(money)
            # One simulator step is one hour. Raw step is excluded (it only extrapolates).
            out["hour_of_day"] = df["step"].to_numpy(dtype="int64") % 24
            # WARNING, partial leakage: PaySim's balance columns reflect how the simulator
            # books fraud (e.g. cancelled or drained accounts), and post-transaction
            # balances would not be known BEFORE authorising a real payment. Scores that
            # use them are optimistic. Compare with: train_paysim.py --no-balance
            if self.use_balances:
                out["errorBalanceOrig"] = (money["oldbalanceOrg"] - money["amount"]
                                           - money["newbalanceOrig"])
                out["errorBalanceDest"] = (money["oldbalanceDest"] + money["amount"]
                                           - money["newbalanceDest"])
            kind = df["type"].astype(str).to_numpy()
            for category in self.type_categories:
                out[f"type_{category}"] = kind == category
        else:
            for col in self.numeric:
                out[col] = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype="float32")
            for col in self.categorical:
                values = df[col].astype(object)
                present = values.notna()
                text = values.where(~present, values.astype(str))
                is_label = col in self.label_maps
                mapping = self.label_maps[col] if is_label else self.freq_maps[col]
                encoded = pd.to_numeric(text.map(mapping), errors="coerce")
                # Unseen category: -1 (label) or 0 frequency. Missing stays NaN.
                encoded = encoded.mask(present & encoded.isna(), -1 if is_label else 0)
                out[col] = encoded.to_numpy(dtype="float32")
            for col, mapping in self.extra_freq.items():
                raw = pd.Series(out[col].astype("float64"))
                encoded = raw.map(mapping).mask(raw.notna() & ~raw.isin(list(mapping)), 0)
                out[f"{col}_freq"] = encoded.to_numpy(dtype="float32")
            seconds = df["TransactionDT"].to_numpy(dtype="int64")
            out["relative_hour"] = (seconds // 3600) % 24  # clock origin is undisclosed
        names = list(out)
        matrix = np.empty((len(df), len(names)), dtype="float32")
        for i, name in enumerate(names):
            matrix[:, i] = out.pop(name)
        return pd.DataFrame(matrix, columns=names, index=df.index)
