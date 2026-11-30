"""One-off patch: make each manual entry's timestamp unique (run from the project root: python patch_entry_timestamps.py).

Why: Phase 2 drops rows identical in user, timestamp, amount, direction and description. Every manual entry was sent
with the same time of day, so two identical same-day purchases collapsed into one in the analysis. The time of day is
now derived from the entry id (12:00:00 + id seconds, wrapped inside the 12:xx hour); the date is unchanged.
"""
import pathlib
import sys

p = pathlib.Path("src/phase6/personal.py")
if not p.exists():
    sys.exit("Run this from the project root (src\\phase6\\personal.py not found).")
s = p.read_bytes().decode("utf-8")
nl = "\r\n" if "\r\n" in s else "\n"
if "_clock(" in s:
    sys.exit("Already patched: nothing changed.")

old_ts = """"timestamp": f"{e['entry_date']}T12:00:00","""
new_ts = """"timestamp": f"{e['entry_date']}T{_clock(e['id'])}","""
old_def = "def entry_to_budget_txn(e: dict) -> dict:"
helper = nl.join([
    "def _clock(entry_id) -> str:",
    '    """Unique time of day per entry (inside 12:00-12:59) so Phase 2 does not merge identical same-day entries."""',
    "    s = int(entry_id) % 3600",
    '    return f"12:{s // 60:02d}:{s % 60:02d}"',
    "", "", ""])
for needle in (old_ts, old_def):
    if s.count(needle) != 1:
        sys.exit(f"Expected exactly one match for: {needle!r}. File not changed; send me the function.")
s = s.replace(old_ts, new_ts).replace(old_def, helper + old_def)
p.write_bytes(s.encode("utf-8"))
print("patched src/phase6/personal.py")
