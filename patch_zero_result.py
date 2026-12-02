"""Zero-result money answers keep a card with their figures (fixes tests/test_my_money_zero_result.py).
Edits moneyq.py and orchestrator.py IN PLACE; safe to re-run. Run from the project root: python patch_zero_result.py"""
import pathlib, sys
bad = []
def patch(f, marker, old, new):
    p = pathlib.Path("src/phase6") / f
    s = p.read_text(encoding="utf-8")
    if marker in s:
        print("  already applied:", f); return
    if s.count(old) != 1:
        bad.append(f"{f}: anchor not found exactly once"); return
    p.write_text(s.replace(old, new, 1), encoding="utf-8"); print("  patched:", f)

patch("moneyq.py", '"data_covers"',
      '''        return {**out, "title": "No data for that period", "rows": [],\n                "reply_text"''',
      '''        return {**out, "title": "No data for that period", "rows": [], "data_covers": {"from": have[0], "to": have[-1]},\n                "reply_text"''')
patch("orchestrator.py", "has_figures",
      '''    if not res.get("ok") or not res.get("rows"):''',
      '''    # a card whenever the reply quotes figures (even a zero result), so the number validator can check them
    has_figures = bool(res.get("rows")) or any(k in res for k in ("total", "current", "data_covers", "period_total_spend"))
    if not res.get("ok") or not has_figures:''')
if bad:
    print("COULD NOT APPLY:", *bad, sep="\n  - "); sys.exit(1)
print("Done. Now run: python -m pytest -q")
