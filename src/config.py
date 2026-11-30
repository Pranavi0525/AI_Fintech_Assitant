"""Central configuration: paths, seed, split sizes and per-dataset column names."""
from pathlib import Path

# Resolved from this file, so paths work no matter which folder you run from.
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "raw"
CACHE_DIR = ROOT / "data" / "cache"
MODELS_DIR = ROOT / "models"
REPORTS_DIR = ROOT / "reports"

SEED = 42
TRAIN_FRAC = 0.70
VAL_FRAC = 0.15  # the remaining 0.15 (latest in time) is the test set

DATASETS = {
    "ulb": {"label": "Class", "time": "Time", "amount": "Amount"},
    "paysim": {"label": "isFraud", "time": "step", "amount": "amount"},
    "ieee": {"label": "isFraud", "time": "TransactionDT", "amount": "TransactionAmt"},
}

ULB_FILE = DATA_DIR / "ulb" / "creditcard.csv"
PAYSIM_DIR = DATA_DIR / "paysim"
PAYSIM_PATTERN = "PS_*_log.csv"
IEEE_TRANSACTION_FILE = DATA_DIR / "ieee" / "train_transaction.csv"
IEEE_IDENTITY_FILE = DATA_DIR / "ieee" / "train_identity.csv"

# IEEE: drop columns whose share of missing values in the TRAINING split exceeds this.
IEEE_MAX_MISSING = 0.90
# IEEE: categoricals with at most this many training categories are label encoded,
# larger ones are frequency encoded.
IEEE_LABEL_ENCODE_MAX = 10
# IEEE: numeric ID-like columns that also get a frequency feature.
IEEE_EXTRA_FREQ = ["card1", "card2", "addr1"]


def ensure_dirs() -> None:
    for folder in (CACHE_DIR, MODELS_DIR, REPORTS_DIR):
        folder.mkdir(parents=True, exist_ok=True)
