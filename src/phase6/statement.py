"""Bank-statement CSV import (pure logic, no network, no database, no LLM).

Flow: the browser sends the CSV *text*; `preview()` validates it and reports what would be imported, what was
rejected (with a reason per row) and what is already stored. Nothing is saved here. The gateway re-runs
`preview()` on the confirm step and saves only the rows it returns as `accepted`, so the server never trusts
rows sent by the client.

Rules (also shown to the user):
* Dates are read day-first (India): 05/11/2026 is 5 November. ISO (2026-11-05) is also accepted.
* Debit/credit columns win. With one Amount column: a Dr/Cr marker or a Type column decides; otherwise
  negative = debit and positive = credit.
* A row is never silently dropped: it is either accepted, a duplicate of a stored entry, or rejected with a reason.
* Duplicates are count-based: if the file has 3 identical rows and 1 is already stored, 2 are new. So re-uploading
  the same statement imports nothing, and two real same-day purchases of the same amount are not lost.

Simulated demo only: no bank credentials are used or stored.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import personal

MAX_BYTES = 1_000_000
MAX_ROWS = 5000
MAX_DESC = 200
HEADER_SCAN_ROWS = 30

_SYNONYMS = {
    "date": ["date", "txn date", "transaction date", "value date", "posting date", "tran date", "trans date"],
    "description": ["description", "narration", "particulars", "details", "remarks", "transaction remarks",
                    "transaction details"],
    "debit": ["debit", "withdrawal", "withdrawals", "withdrawal amt", "withdrawal amount", "debit amount",
              "dr amount", "paid out", "dr"],
    "credit": ["credit", "deposit", "deposits", "deposit amt", "deposit amount", "credit amount", "cr amount",
               "paid in", "cr"],
    "amount": ["amount", "transaction amount", "txn amount"],
    "type": ["type", "dr/cr", "cr/dr", "transaction type", "txn type"],
}
_DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%d-%b-%Y", "%d %b %Y",
                 "%d-%b-%y", "%d %B %Y"]
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_DEBIT_WORDS = {"dr", "debit", "d", "withdrawal", "wdl"}
_CREDIT_WORDS = {"cr", "credit", "c", "deposit"}


class StatementError(ValueError):
    """The file as a whole cannot be used (empty, too large, no recognisable header...)."""


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/ ]", " ", (h or "").lower())).strip()


def _detect_columns(header: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    norm = [_norm_header(h) for h in header]
    for field, names in _SYNONYMS.items():
        for i, h in enumerate(norm):
            if h in names and i not in found.values():
                found[field] = i
                break
    return found


def _usable(cols: dict[str, int]) -> bool:
    return "date" in cols and "description" in cols and ("debit" in cols or "credit" in cols or "amount" in cols)


def _columns_from_mapping(header: list[str], mapping: dict[str, str]) -> dict[str, int] | None:
    norm = [_norm_header(h) for h in header]
    out: dict[str, int] = {}
    for field, name in mapping.items():
        if field not in _SYNONYMS:
            raise StatementError(f"unknown mapping field: {field}")
        want = _norm_header(name)
        if want not in norm:
            return None
        out[field] = norm.index(want)
    return out if _usable(out) else None


def parse_date(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        raise ValueError("missing date")
    if _ISO_RE.match(s):
        s = s[:10]
        try:
            return personal.check_date(datetime.strptime(s, "%Y-%m-%d").date().isoformat())
        except ValueError:
            raise ValueError("date is not a valid calendar date")
        except personal.PersonalError as exc:
            raise ValueError(str(exc))
    for fmt in _DATE_FORMATS:
        try:
            d = datetime.strptime(s, fmt).date()
        except ValueError:
            continue
        try:
            return personal.check_date(d.isoformat())
        except personal.PersonalError as exc:
            raise ValueError(str(exc))
    raise ValueError("date format not recognised (use DD/MM/YYYY or YYYY-MM-DD)")


def parse_amount(raw: str):
    """-> None for blank, else (abs Decimal, hint 'debit'/'credit'/None, negative bool). Raises ValueError."""
    s = (raw or "").strip()
    if s in ("", "-", "--"):
        return None
    low, neg, hint = s.lower(), False, None
    if low.startswith("(") and low.endswith(")"):
        neg, low = True, low[1:-1].strip()
    m = re.search(r"\s*(cr|dr)\.?$", low)
    if m:
        hint = "credit" if m.group(1) == "cr" else "debit"
        low = low[:m.start()].strip()
    if low.startswith("-"):
        neg, low = True, low[1:].strip()
    elif low.startswith("+"):
        low = low[1:].strip()
    low = re.sub(r"^(rs\.?|inr|₹)\s*", "", low).replace(",", "").replace(" ", "")
    try:
        d = Decimal(low)
    except InvalidOperation:
        raise ValueError("amount is not a number")
    if not d.is_finite():
        raise ValueError("amount is not a number")
    return abs(d), hint, neg


def _clean_description(raw: str) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip())[:MAX_DESC]


def _rs(paise: int) -> float:
    return float((Decimal(paise) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _row_to_entry(cells: list[str], cols: dict[str, int]) -> dict:
    """One CSV row -> {entry_date, kind, amount_paise, description}; raises ValueError with the reason."""
    def cell(field):
        i = cols.get(field)
        return cells[i] if i is not None and i < len(cells) else ""

    entry_date = parse_date(cell("date"))
    description = _clean_description(cell("description"))
    if not description:
        raise ValueError("missing description")

    kind, value = None, None
    if "debit" in cols or "credit" in cols:
        deb, cre = parse_amount(cell("debit")) if "debit" in cols else None, \
            parse_amount(cell("credit")) if "credit" in cols else None
        deb_v = deb[0] if deb else Decimal(0)
        cre_v = cre[0] if cre else Decimal(0)
        if deb_v and cre_v:
            raise ValueError("both debit and credit are filled")
        if not deb_v and not cre_v:
            raise ValueError("no amount (debit and credit are both empty or zero)")
        kind, value = ("debit", deb_v) if deb_v else ("credit", cre_v)
    else:
        parsed = parse_amount(cell("amount"))
        if parsed is None:
            raise ValueError("no amount")
        value, hint, neg = parsed
        kind = hint
        if "type" in cols:
            t = cell("type").strip().lower().rstrip(".")
            if t in _DEBIT_WORDS:
                kind = "debit"
            elif t in _CREDIT_WORDS:
                kind = "credit"
            elif t:
                raise ValueError("type must be Dr/Cr (or debit/credit)")
        if kind is None:
            kind = "debit" if neg else "credit"
    try:
        paise = personal.to_paise(format(value, "f"))
    except personal.PersonalError as exc:
        raise ValueError(str(exc))
    return {"entry_date": entry_date, "kind": kind, "amount_paise": paise, "description": description}


def _norm_desc(d: str) -> str:
    return re.sub(r"\s+", " ", d.lower()).strip()


def _key(entry_date, kind, paise, description):
    return (entry_date, kind, int(paise), _norm_desc(description))


def _existing_counter(existing_entries) -> Counter:
    c: Counter = Counter()
    for e in existing_entries or []:
        paise = int((Decimal(str(e["amount"])) * 100).to_integral_value(rounding=ROUND_HALF_UP))
        c[_key(e["entry_date"], e["kind"], paise, e["description"])] += 1
    return c


def summarise(rows: list[dict]) -> dict:
    """Income / spend / net per month and in total, from deterministic sums of the given rows."""
    months: dict[str, dict[str, int]] = {}
    for r in rows:
        m = months.setdefault(r["entry_date"][:7], {"income": 0, "spend": 0})
        m["income" if r["kind"] == "credit" else "spend"] += r["amount_paise"]
    ti = sum(v["income"] for v in months.values())
    ts = sum(v["spend"] for v in months.values())
    return {
        "months": [{"month": k, "income": _rs(v["income"]), "spend": _rs(v["spend"]),
                    "net_saved": _rs(v["income"] - v["spend"]),
                    "savings_rate_pct": round((v["income"] - v["spend"]) / v["income"] * 100, 1)
                    if v["income"] > 0 else None} for k, v in sorted(months.items())],
        "totals": {"income": _rs(ti), "spend": _rs(ts), "net_saved": _rs(ti - ts),
                   "savings_rate_pct": round((ti - ts) / ti * 100, 1) if ti > 0 else None},
        "rows": len(rows),
    }


def _public(r: dict) -> dict:
    return {"row": r["row"], "entry_date": r["entry_date"], "kind": r["kind"],
            "amount": f"{Decimal(r['amount_paise']) / 100:.2f}", "amount_paise": r["amount_paise"],
            "description": r["description"]}


def preview(text: str, existing_entries=None, mapping: dict | None = None, sample: int | None = None) -> dict:
    """Validate a CSV statement. Returns accepted (new), duplicates, rejected, summary and notes. Saves nothing."""
    if not isinstance(text, str):
        raise StatementError("CSV content must be text")
    if len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        raise StatementError(f"file is too large (limit {MAX_BYTES // 1000} KB)")
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise StatementError("the file is empty")
    candidates = []
    try:
        candidates.append(csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter)
    except csv.Error:
        pass
    candidates += [d for d in (",", ";", "\t", "|") if d not in candidates]

    grid, header_idx, cols = [], None, None
    for delim in candidates:
        try:
            g = [(i, row) for i, row in enumerate(csv.reader(io.StringIO(text), delimiter=delim), start=1)]
        except csv.Error as exc:
            raise StatementError(f"the file is not valid CSV: {exc}")
        for pos, (_, row) in enumerate(g[:HEADER_SCAN_ROWS]):
            found = _columns_from_mapping(row, mapping) if mapping else _detect_columns(row)
            if found and _usable(found):
                grid, header_idx, cols = g, pos, found
                break
        if cols is not None:
            break
    if cols is None:
        raise StatementError("could not find a header row with a date, a description and an amount "
                             "(debit/credit or amount) column; supply a column mapping")

    body = [(ln, row) for ln, row in grid[header_idx + 1:] if any(c.strip() for c in row)]
    if len(body) > MAX_ROWS:
        raise StatementError(f"too many rows ({len(body)}); the limit is {MAX_ROWS}")

    parsed, rejected = [], []
    for ln, row in body:
        try:
            e = _row_to_entry(row, cols)
        except ValueError as exc:
            rejected.append({"row": ln, "reason": str(exc), "raw": [c[:60] for c in row[:8]]})
            continue
        e["row"] = ln
        parsed.append(e)

    stored = _existing_counter(existing_entries)
    seen: Counter = Counter()
    accepted, duplicates = [], []
    for e in parsed:
        k = _key(e["entry_date"], e["kind"], e["amount_paise"], e["description"])
        if seen[k] < stored[k]:
            duplicates.append(e)
        else:
            accepted.append(e)
        seen[k] += 1

    header_row = grid[header_idx][1]
    notes = ["Dates are read day-first (05/11/2026 = 5 November).",
             "Duplicates are rows that match an entry you already stored (same date, type, amount, description)."]
    if "amount" in cols and "debit" not in cols and "credit" not in cols and "type" not in cols:
        notes.append("Amounts without a Dr/Cr marker are read as: negative = debit, positive = credit.")
    result = {
        "header_line": grid[header_idx][0],
        "columns": {f: header_row[i] for f, i in cols.items()},
        "total_rows": len(body),
        "counts": {"accepted": len(accepted), "duplicates": len(duplicates), "rejected": len(rejected)},
        "accepted": [_public(r) for r in accepted],
        "duplicates": [_public(r) for r in duplicates],
        "rejected": rejected,
        "summary": summarise(accepted),
        "notes": notes,
    }
    if sample is not None:
        for k in ("accepted", "duplicates", "rejected"):
            result[k] = result[k][:sample]
        result["truncated_to"] = sample
    return result
