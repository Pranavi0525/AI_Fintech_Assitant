"""Self-contained number validator (no project imports) so it can also run inside the Colab notebook.

It must behave exactly like src.phase6.agent.validate_numbers; tests/test_phase7.py enforces that.
"""
from __future__ import annotations

import re

_DATE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b")
_CITE = re.compile(r"\[\d+\]")
_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> list[tuple[float, int]]:
    out = []
    for m in _NUM.finditer(text):
        raw = m.group(0).rstrip(",")
        try:
            val = float(raw.replace(",", ""))
        except ValueError:
            continue
        out.append((val, len(raw.split(".")[1]) if "." in raw else 0))
    return out


def collect_allowed(obj, sink: list[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        sink.append(float(obj))
    elif isinstance(obj, str):
        sink.extend(v for v, _ in _numbers(_DATE.sub(lambda m: " ".join(re.findall(r"\d+", m.group(0))), obj)))
    elif isinstance(obj, dict):
        for v in obj.values():
            collect_allowed(v, sink)
    elif isinstance(obj, (list, tuple)):
        sink.append(float(len(obj)))
        for v in obj:
            collect_allowed(v, sink)


def validate_numbers(text: str, data, extra_text: str = "") -> dict:
    allowed: list[float] = []
    collect_allowed(data, allowed)
    allowed.extend(v for v, _ in _numbers(extra_text))
    dates_ok = " ".join(re.findall(r"\d{4}-\d{2}(?:-\d{2})?", str(data) + extra_text))
    clean = _CITE.sub(" ", text)
    bad: list[str] = []
    for d in _DATE.findall(clean):
        if d not in dates_ok:
            bad.append(d)
    clean = _DATE.sub(" ", clean)
    checked = 0
    for val, decimals in _numbers(clean):
        checked += 1
        tol = 0.5 * 10 ** (-decimals) + 1e-9
        if not any(abs(a - val) <= tol or abs(round(a, decimals) - val) < 1e-9 for a in allowed):
            bad.append(f"{val:g}")
    return {"checked": checked, "unsupported": bad, "status": "ok" if not bad else "unsupported_numbers"}
