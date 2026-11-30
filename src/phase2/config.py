"""
Phase 2 configuration (Expense and Budget Management).

DATASET ASSUMPTIONS (from the inspection output; no columns are invented)
-------------------------------------------------------------------------
The categorization folder holds a US card-transaction dataset, NOT Indian bank narrations:
  transactions_data.csv : id, date, client_id, card_id, amount, use_chip, merchant_id,
                          merchant_city, merchant_state, zip, mcc, errors
  cards_data.csv, users_data.csv : not used in Phase 2 (card numbers, CVV, demographics)
  mcc_codes.json        : MCC code -> description lookup (109 entries)

1. Table used: transactions_data.csv.
2. Description text: the dataset has NO narration or merchant-name column. The adapter builds a token string
   from columns that do exist: "mid_<merchant_id> city_<merchant_city> st_<merchant_state> chip_<use_chip>".
3. Label: the dataset has NO category column. The label is a PROXY: mcc -> canonical category via map_mcc().
   The MCC itself is never given to the model as a feature.
4. Amount: strings like "$-77.00". Positive = purchase = debit, negative = refund = credit (card-dataset
   convention). Amounts are USD and are NOT used as ML features (demo/API data is INR).
5. Date: 'date' (YYYY-MM-DD HH:MM:SS) -> timestamp; used for the time-based split.
6. Debit/credit: no indicator column; derived from the sign of amount. Training uses debits only.
7. user_id = client_id. Rows with a non-empty 'errors' value (declined transactions) are dropped.
8. channel = "card" for every row (use_chip only distinguishes swipe vs online).
9. Only SAMPLE_FRACTION of the 1.2 GB file is read (chunked) so training fits on a laptop.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_RAW = ROOT / "data" / "raw"
CAT_DIR = DATA_RAW / "categorization"
PAYSIM_DIR = DATA_RAW / "paysim"          # optional, not used by Phase 2 code
PROCESSED_DIR = ROOT / "data" / "processed"
MOCK_AA_DIR = PROCESSED_DIR / "mock_aa"
DEMO_DIR = PROCESSED_DIR / "demo_users"
MODELS_DIR = ROOT / "models"
REPORTS_DIR = ROOT / "reports"

MODEL_PATH = MODELS_DIR / "category_model.joblib"
METRICS_PATH = REPORTS_DIR / "category_metrics.json"
CONFUSION_PATH = REPORTS_DIR / "category_confusion_matrix.png"
COMPARISON_PATH = REPORTS_DIR / "category_model_comparison.csv"
MCC_MAPPING_REPORT_PATH = REPORTS_DIR / "mcc_label_mapping.csv"

SEED = 42
SAMPLE_FRACTION = 0.01      # share of transactions_data.csv rows kept (about 130k rows)
TEST_FRACTION = 0.20        # latest 20% of time is the test set
MIN_CONFIDENCE = 0.55       # ML predictions below this fall back to "Other"
SVM_CONF_SCALE = 5.0        # pseudo-confidence = softmax(SVM_CONF_SCALE * decision score) for LinearSVC
LOW_CONF_F1 = 0.60          # classes below this F1 are flagged as weak
LOW_SUPPORT = 30            # classes with fewer test rows are flagged as low-support

DISCLAIMER = ("Educational insights only, not licensed financial advice. "
              "Figures come from the transactions you supplied.")


def ensure_dirs():
    for d in (MOCK_AA_DIR, DEMO_DIR, MODELS_DIR, REPORTS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def find_file(name, base=CAT_DIR):
    """Find a file by name anywhere under data\\raw\\categorization (the folder layout was not visible)."""
    matches = sorted(Path(base).rglob(name))
    if not matches:
        raise FileNotFoundError(
            f"Could not find {name} under {base}. Check with: dir /s /b {base}\\*{Path(name).suffix}")
    return matches[0]


CATEGORIES = [
    "Food & Dining", "Groceries", "Rent & Housing", "Utilities & Bills", "Transport & Travel",
    "Shopping", "Entertainment & Subscriptions", "Health", "Education", "EMI & Loans",
    "Investments", "Income & Salary", "Transfers", "Cash Withdrawal", "Other",
]
CATEGORY_SET = set(CATEGORIES)

SCHEMA_COLUMNS = ["txn_id", "user_id", "timestamp", "amount", "direction", "description",
                  "merchant", "category", "channel", "balance_after"]
CHANNELS = ["UPI", "card", "netbanking", "cash", "other"]

# ---------------------------------------------------------------------------------------------
# MCC -> canonical category. Original labels in this dataset = MCC codes (with descriptions in
# mcc_codes.json). Resolution order in map_mcc(): explicit code, code range, description keyword, "Other".
# Every one of the 109 codes is written, with how it was mapped, to reports\mcc_label_mapping.csv.
# ---------------------------------------------------------------------------------------------
_MCC_GROUPS = {
    "Food & Dining": [5811, 5812, 5813, 5814, 5921],
    "Groceries": [5297, 5298, 5411, 5422, 5441, 5451, 5462, 5499],
    "Utilities & Bills": [3780, 4814, 4816, 4821, 4899, 4900, 5983],
    "Transport & Travel": [4011, 4111, 4112, 4119, 4121, 4131, 4411, 4511, 4582, 4722, 4784, 4789,
                           5511, 5521, 5532, 5533, 5541, 5542, 7011, 7012, 7032, 7033, 7512, 7513,
                           7519, 7523, 7531, 7534, 7535, 7538, 7542, 7549],
    "Shopping": [5200, 5211, 5231, 5251, 5261, 5271, 5300, 5309, 5310, 5311, 5331, 5399, 5611, 5621,
                 5631, 5641, 5651, 5655, 5661, 5681, 5691, 5697, 5698, 5699, 5712, 5713, 5714, 5718,
                 5719, 5722, 5732, 5733, 5734, 5931, 5932, 5933, 5935, 5937, 5940, 5941, 5942, 5943,
                 5944, 5945, 5946, 5947, 5948, 5949, 5950, 5960, 5961, 5962, 5963, 5964, 5965, 5966,
                 5967, 5968, 5969, 5970, 5971, 5972, 5973, 5977, 5978, 5992, 5993, 5994, 5995, 5996,
                 5997, 5998, 5999],
    "Entertainment & Subscriptions": [5735, 5815, 5816, 5817, 5818, 7829, 7832, 7841, 7911, 7922,
                                      7929, 7932, 7933, 7941, 7991, 7992, 7993, 7994, 7995, 7996,
                                      7997, 7998, 7999],
    "Health": [4119, 5912, 5975, 5976, 7298, 8011, 8021, 8031, 8041, 8042, 8043, 8049, 8050, 8062,
               8071, 8099],
    "Education": [8211, 8220, 8241, 8244, 8249, 8299, 8351],
    "EMI & Loans": [6012],
    "Investments": [6211, 6300, 6381, 6399],
    "Transfers": [4829, 6051, 6538, 6540],
    "Cash Withdrawal": [6010, 6011],
    "Other": [4214, 4215, 5172, 7210, 7211, 7216, 7217, 7221, 7230, 7251, 7261, 7273, 7276, 7277,
              7278, 7295, 7296, 7297, 7299, 7311, 7321, 7333, 7338, 7339, 7342, 7349, 7361, 7372,
              7375, 7379, 7392, 7393, 7394, 7399, 7622, 7623, 7629, 7631, 7641, 7692, 7699, 8111,
              8398, 8641, 8651, 8661, 8675, 8699, 8734, 8911, 8931, 8999, 9211, 9222, 9223, 9311,
              9399, 9402],
}
MCC_CODE_TO_CATEGORY = {}
for _cat, _codes in _MCC_GROUPS.items():
    for _code in _codes:
        MCC_CODE_TO_CATEGORY[_code] = _cat

# Explicitly mapped but judgement calls; flagged in the mapping report.
LOW_CONFIDENCE_CODES = {3780, 5211, 5300, 5942, 5921, 5511, 5521, 6012, 6300, 6381, 6399, 7298, 8351,
                        5983, 4899}

MCC_RANGE_RULES = [
    (3000, 3299, "Transport & Travel", "airlines"),
    (3300, 3499, "Transport & Travel", "car rental"),
    (3500, 3999, "Transport & Travel", "lodging"),
    (5000, 5199, "Other", "wholesale / business purchases"),
]

MCC_KEYWORD_RULES = [
    ("Cash Withdrawal", r"\batm\b|manual cash|cash disbursement"),
    ("Food & Dining", r"restaurant|eating place|fast food|caterer|drinking place"),
    ("Groceries", r"grocery|supermarket|food store|dairy|meat|candy|freezer|bakeries"),
    ("Transport & Travel", r"airline|air carrier|taxi|limousine|bus line|railroad|railway|toll|parking|"
                           r"service station|car rental|auto rental|lodging|hotel|motel|travel agenc|"
                           r"cruise|transport|automotive"),
    ("Utilities & Bills", r"utilit|telecom|telephone|cable|satellite|network service|internet"),
    ("Entertainment & Subscriptions", r"amusement|movie|theat|recreation|sport|club|game|betting|"
                                      r"digital goods|video"),
    ("Health", r"doctor|dentist|hospital|medical|pharmac|drug store|optic|chiropract|health|nursing|"
               r"laborator"),
    ("Education", r"school|college|universit|educat|tuition|child care"),
    ("Investments", r"insurance|securit|broker"),
    ("Transfers", r"money transfer|financial institution"),
    ("Shopping", r"store|shop|retail|clothing|apparel|shoe|furniture|electronic|jewel|gift|book|"
                 r"department|discount|hardware|lumber"),
]


def map_mcc(code, description=None):
    """Return (canonical_category, how). 'how' says how confident the mapping is."""
    try:
        c = int(str(code).strip())
    except (TypeError, ValueError):
        c = None
    if c is not None:
        if c in MCC_CODE_TO_CATEGORY:
            how = "explicit-low-confidence" if c in LOW_CONFIDENCE_CODES else "explicit"
            return MCC_CODE_TO_CATEGORY[c], how
        for lo, hi, cat, _ in MCC_RANGE_RULES:
            if lo <= c <= hi:
                return cat, "range"
    text = (description or "").lower()
    if text:
        for cat, pattern in MCC_KEYWORD_RULES:
            if re.search(pattern, text):
                return cat, "keyword-low-confidence"
    return "Other", "default-low-confidence"