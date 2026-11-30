"""Cleaning of Indian bank / UPI narrations. Keeps the merchant name, drops everything else."""
import re

# Tokens created by the card-dataset adapter (mid_123 city_vista st_ca chip_swipe) must survive cleaning.
_PROTECTED = re.compile(r"\b(?:mid|city|st|chip)_[a-z0-9_]+")
_PROTECTED_TOKEN = re.compile(r"^(?:mid|city|st|chip)_")
_VPA = re.compile(r"[a-z0-9][a-z0-9._\-]*@[a-z][a-z0-9.\-]*")
_APP_NOISE = re.compile(r"\b(?:payment|paid|sent|pay)\s+(?:from|via|using|by|on)\s+[a-z]+\b")
_MONTHS = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
           r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATE_PATTERNS = [
    re.compile(r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b"),
    re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b"),
    re.compile(r"\b\d{1,2}[-\s]?" + _MONTHS + r"\b[-\s,]?\d{0,4}"),
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\s?(?:am|pm)?\b"),
]
_MASKED = re.compile(r"\b\d*[x*]{3,}\d*\b")
_IFSC = re.compile(r"\b[a-z]{4}0[a-z0-9]{6}\b")
_SEPARATORS = re.compile(r"[/\\|*:;,._\-()\[\]{}#+=~^<>!?\"'`]")

NOISE_WORDS = {
    "upi", "imps", "neft", "rtgs", "ach", "nach", "ecs", "pos", "ecom", "pur", "ref", "refno", "rrn",
    "utr", "txn", "trf", "tpt", "payment", "paid", "pay", "to", "from", "via", "by", "for", "the",
    "dr", "cr", "debit", "credit", "bank", "ltd", "pvt", "limited", "private", "india",
    "ybl", "okaxis", "oksbi", "okhdfcbank", "okicici", "axl", "ibl", "apl",
}


def _vpa_to_name(match):
    local = match.group(0).split("@")[0]
    letters = re.sub(r"[^a-z]+", " ", local).strip()
    return f" {letters} " if len(letters.replace(" ", "")) >= 3 else " "


def clean_narration(text):
    """Lowercase, strip UPI/IMPS/NEFT prefixes, VPA handles, dates, reference and long digit strings."""
    if not isinstance(text, str):
        return ""
    s = text.lower().strip()
    if not s:
        return ""
    protected = _PROTECTED.findall(s)
    s = _PROTECTED.sub(" ", s)
    s = _VPA.sub(_vpa_to_name, s)          # swiggy@icici -> swiggy ; 9876543210@ybl -> removed
    s = _APP_NOISE.sub(" ", s)             # "payment from phonepe"
    for pattern in _DATE_PATTERNS:
        s = pattern.sub(" ", s)
    s = _MASKED.sub(" ", s)                # masked card / account numbers
    s = _IFSC.sub(" ", s)
    s = _SEPARATORS.sub(" ", s)
    tokens = []
    for tok in s.split():
        if tok in NOISE_WORDS or tok.isdigit():
            continue
        if re.search(r"\d", tok) and re.search(r"[a-z]", tok) and len(tok) >= 6:
            continue                       # reference ids like n123456789 or hdfc0001234
        tokens.append(tok)
    deduped = [t for i, t in enumerate(tokens) if i == 0 or t != tokens[i - 1]]
    return " ".join(deduped + protected).strip()


def extract_merchant(text, max_tokens=3):
    """Merchant guess = first few meaningful tokens of the cleaned narration."""
    cleaned = clean_narration(text)
    tokens = [t for t in cleaned.split() if not _PROTECTED_TOKEN.match(t)]
    return " ".join(tokens[:max_tokens]) if tokens else "unknown"


def ml_text(description, channel=""):
    """The exact string fed to the ML model, at training time and at prediction time."""
    base = clean_narration(description)
    ch = (channel or "other").strip().lower()
    return f"{base} chan_{ch}".strip()