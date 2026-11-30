"""One-off patch (run from the project root: python patch_zero_result_card.py). Safe to re-run.

Problem: money questions with a zero result ("how much did I spend on food in October" when nothing is tagged Food, or a
month with no data) returned no card, so the agent's number validator had nothing to check the reply's numbers against and
showed "unsupported_numbers (5 figures)" next to a correct answer.
Fix 1 (orchestrator.py): attach the card whenever the engine produced a titled answer, not only when it found rows.
Fix 2 (moneyq.py): the "no data for that period" answer now also carries the months it quotes ("Your data covers 2026-11 ...").
"""
import pathlib
import sys

PATCHES = [
    ("src/phase6/orchestrator.py",
     '    if not res.get("ok") or not res.get("rows"):',
     '    if not res.get("ok") or not (res.get("rows") or res.get("title")):'),
    ("src/phase6/moneyq.py",
     '        return {**out, "title": "No data for that period", "rows": [],',
     '        return {**out, "title": "No data for that period", "rows": [], "data_covers": {"from": have[0], "to": have[-1]},'),
]
changed = 0
for path, old, new in PATCHES:
    p = pathlib.Path(path)
    if not p.exists():
        sys.exit(f"Run this from the project root ({path} not found).")
    s = p.read_bytes().decode("utf-8")
    if new in s:
        print(f"already patched: {path}")
        continue
    if s.count(old) != 1:
        sys.exit(f"Expected exactly one match in {path}. Nothing written for this file; send me the lines around it.")
    p.write_bytes(s.replace(old, new).encode("utf-8"))
    print(f"patched {path}")
    changed += 1
print("done" if changed else "nothing to do")
