"""
Phase 4 configuration: financial Q&A assistant (RAG) over Indian regulator and
investor-education documents.

ASSUMPTIONS (read before changing anything)
 1. Python 3.14 on Windows, CPU only, 16 GB RAM. No PyTorch, no faiss, no
    sentence-transformers. Embeddings come from `fastembed` (ONNX, CPU) with
    BAAI/bge-small-en-v1.5; vectors are stored in a NumPy .npy file and searched
    with a NumPy dot product (the corpus is only a few thousand chunks).
 2. If fastembed or its model cannot be loaded (no wheel for 3.14, no internet,
    proxy), index.py falls back to a pure-NumPy TF-IDF + SVD (LSA) embedder and
    records that in index_meta.json. It is much weaker than bge-small, so the
    refusal thresholds below have a separate LSA pair.
 3. BM25 uses `rank-bm25` if importable, otherwise a pure-Python BM25 in index.py.
 4. Token counts are approximated as words * 1.3. CHUNK_TARGET_WORDS = 290 is
    about 380 tokens; the Q&A hard cap of 345 words is about 450 tokens.
 5. Source label = the sub-folder of data/raw/kb/ (amfi, npci, rbi, sebi, ...).
 6. Document date priority: "updated/information as on <date>" in the text, then
    a ddmmyyyy date in the file name, then a generic "as on <date>" in the first
    two pages, then the first date on page 1, then a copyright year, else
    "unknown". The rule used is saved per document (date_source) so you can check
    it. Optional overrides: data/raw/kb/metadata_overrides.json
    {"file.pdf": {"title": "...", "date": "...", "url": "..."}}.
 7. Retrieval thresholds are STARTING VALUES for bge-small cosine similarity.
    They are not calibrated on your data: evaluate.py prints the best-score
    distributions for answerable vs out-of-scope questions so you can tune them.
 8. The refusal gate refuses when the best cosine score is below
    MIN_DENSE_SCORE, or is below STRONG_DENSE_SCORE and the query words have
    little lexical support in the retrieved passages (MIN_QUERY_COVERAGE).
 9. Known knowledge-base gaps (KB_GAP_RULES) are enforced by rules. "Hard" rules
    always refuse (UPI fraud reporting/chargebacks, complaint procedures).
    "Soft" rules (tax, insurance, loans, stocks) refuse unless the exact term the
    user used appears in the retrieved passages. Set KB_GAP_GATE = False to
    disable all of them once the corpus grows.
10. Generated answers are validated: they must cite [n] passages, and every
    number in the answer must appear in the retrieved passages. Otherwise the
    system falls back to retrieval-only mode.
11. LLM settings come from .env (never from code). LLM_PROVIDER = api | ollama |
    none. Any missing key, server or failure means retrieval-only mode.
12. FiQA (data/raw/hf/fiqa_baseline.jsonl) is a US-centric smoke test only.
    finance_alpaca_train.jsonl is never read.
13. Phases 1 to 3 are not imported or modified.
"""
from __future__ import annotations

import os
import random
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv missing: .env is simply not read
    load_dotenv = None

ROOT = Path(__file__).resolve().parents[2]
if load_dotenv is not None:
    load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


# ---------------------------------------------------------------- paths
KB_DIR = ROOT / "data" / "raw" / "kb"
URLS_FILE = KB_DIR / "urls.txt"
URL_MAP_FILE = KB_DIR / "url_map.json"
OVERRIDES_FILE = KB_DIR / "metadata_overrides.json"
HF_DIR = ROOT / "data" / "raw" / "hf"
FIQA_FILE = HF_DIR / "fiqa_baseline.jsonl"

PROCESSED_DIR = ROOT / "data" / "processed" / "rag"
CHUNKS_FILE = PROCESSED_DIR / "chunks.jsonl"
EMB_FILE = PROCESSED_DIR / "embeddings.npy"
BM25_FILE = PROCESSED_DIR / "bm25.pkl"
INDEX_META_FILE = PROCESSED_DIR / "index_meta.json"
LSA_FILE = PROCESSED_DIR / "lsa_embedder.pkl"
MODEL_CACHE_DIR = PROCESSED_DIR / "model_cache"  # fastembed default is the temp dir, which gets purged

REPORTS_DIR = ROOT / "reports"
INGEST_SKIPPED_CSV = REPORTS_DIR / "ingest_skipped.csv"
FETCH_LOG_CSV = REPORTS_DIR / "fetch_log.csv"
EVAL_DIR = ROOT / "eval"
EVAL_FILE = EVAL_DIR / "indian_finance_qa.jsonl"
EVAL_JSON = REPORTS_DIR / "rag_eval.json"
EVAL_TABLE_CSV = REPORTS_DIR / "rag_eval_table.csv"
EVAL_PNG = REPORTS_DIR / "rag_eval.png"

# ---------------------------------------------------------------- reproducibility
SEED = 42

# ---------------------------------------------------------------- ingest / chunking
TOKENS_PER_WORD = 1.3
CHUNK_TARGET_WORDS = 290       # about 380 tokens
CHUNK_MAX_WORDS_QA = 345       # about 450 tokens: a Q&A pair up to this size stays in one chunk
OVERLAP_WORDS = 45             # about 60 tokens
MIN_SECTION_WORDS = 60         # a new heading closes the current chunk only if it has this many words
MIN_KEEP_WORDS = 12            # drop smaller chunks (stray headings)
MIN_KEEP_WORDS_QA = 6
MIN_DOC_WORDS = 40             # fewer words than this in a whole file = skipped (scanned / challenge page)
DEDUP_JACCARD = 0.90
DEDUP_SHINGLE = 5
SAMPLES_PER_SOURCE = 3

# ---------------------------------------------------------------- embeddings / index
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_BACKEND = _env("EMBED_BACKEND", "fastembed").lower()   # fastembed | lsa
EMBED_BATCH = 32
LSA_DIM = 256
LSA_MAX_VOCAB = 12000

# ---------------------------------------------------------------- retrieval
TOP_K = 5
CANDIDATES = 30
RRF_K = 60
MIN_DENSE_SCORE = 0.50         # bge-small cosine, starting value
STRONG_DENSE_SCORE = 0.62
MIN_QUERY_COVERAGE = 0.25
MIN_DENSE_SCORE_LSA = 0.20     # LSA fallback has a different score scale
STRONG_DENSE_SCORE_LSA = 0.35


def thresholds(backend: str) -> tuple[float, float]:
    if backend == "lsa":
        return MIN_DENSE_SCORE_LSA, STRONG_DENSE_SCORE_LSA
    return MIN_DENSE_SCORE, STRONG_DENSE_SCORE


# ---------------------------------------------------------------- knowledge-base gap rules
KB_GAP_GATE = True
KB_GAP_RULES = [
    {
        "name": "fraud reporting / chargeback steps",
        "hard": True,
        "pattern": (
            r"\b(report|reporting|lodge|lodging|register|raise)\b.{0,40}\b(fraud\w*|scam\w*|phishing|cheat\w*|unauthori[sz]ed)\b"
            r"|\b(fraud\w*|scam\w*|unauthori[sz]ed)\b.{0,40}\b(report|complaint|dispute|refund|reversal|recover\w*)\b"
            r"|\bchargebacks?\b|\b(scammed|cheated|defrauded)\b|\bget (my )?money back\b"
        ),
    },
    {
        "name": "complaint / ombudsman procedure",
        "hard": True,
        "pattern": (
            r"\b(file|lodge|raise|make|register|submit)\b.{0,25}\b(complaint|grievance)\b"
            r"|\bhow (to|do i|can i) (complain|escalate)\b"
            r"|\bombudsman\b.{0,40}\b(complaint|procedure|process|steps|how to|approach|file)\b"
            r"|\b(complaint|grievance)\b.{0,40}\b(procedure|process|steps|ombudsman)\b"
        ),
    },
    {
        "name": "taxes",
        "hard": False,
        "pattern": r"\b(income tax(?: return)?|tax return|capital gains?(?: tax)?|tds|itr|gst|80c|taxes|tax)\b",
    },
    {
        "name": "insurance",
        "hard": False,
        "pattern": r"\b((?:health|life|motor|car|term|home) insurance|insurance|insurer|mediclaim)\b",
    },
    {
        "name": "loans",
        "hard": False,
        "pattern": r"\b((?:home|personal|car|education|gold|business) loans?|loans?|mortgage|emi|credit score|cibil)\b",
    },
    {
        "name": "stock investing",
        "hard": False,
        "pattern": r"\b(stock market|share market|stocks?|equity shares?|intraday|demat|ipo|nifty|sensex)\b",
    },
]

# ---------------------------------------------------------------- LLM (from .env)
LLM_PROVIDER = _env("LLM_PROVIDER", "none").lower()
if LLM_PROVIDER not in {"api", "ollama", "none"}:
    print(f"[config] Unknown LLM_PROVIDER={LLM_PROVIDER!r}; using 'none' (retrieval-only mode).")
    LLM_PROVIDER = "none"
LLM_BASE_URL = _env("LLM_BASE_URL") or ("http://localhost:11434/v1" if LLM_PROVIDER == "ollama" else "")
LLM_MODEL = _env("LLM_MODEL") or ("llama3.2" if LLM_PROVIDER == "ollama" else "")
LLM_API_KEY = _env("LLM_API_KEY")   # never printed or logged
LLM_DELAY_SECONDS = _env_float("LLM_DELAY_SECONDS", 1.0)
LLM_TIMEOUT = _env_float("LLM_TIMEOUT", 90.0)
LLM_MAX_RETRIES = int(_env_float("LLM_MAX_RETRIES", 3))
LLM_MAX_TOKENS = 400
LLM_TEMPERATURE = 0.0

# ---------------------------------------------------------------- fetcher
FETCH_DELAY_SECONDS = 2.0
FETCH_TIMEOUT = 20
FETCH_USER_AGENT = _env("FETCH_USER_AGENT") or "Phase4-RAG-StudentProject/1.0 (educational; polite fetcher)"
MIN_HTML_WORDS = 80

# ---------------------------------------------------------------- texts
DISCLAIMER = (
    "Educational information from public documents, not financial, tax or legal advice. "
    "Rules change; check the official source."
)
NOT_FOUND_TEXT = "I could not find this in my knowledge base."


def setup_console() -> None:
    """Force UTF-8 console output so characters print correctly on Windows."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def set_seed(seed: int = SEED) -> None:
    random.seed(seed)
    try:
        import numpy as np
        np.random.seed(seed)
    except ImportError:
        pass


def ensure_dirs() -> None:
    for d in (PROCESSED_DIR, REPORTS_DIR, EVAL_DIR, KB_DIR):
        d.mkdir(parents=True, exist_ok=True)