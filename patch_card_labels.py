"""Idempotent patch for frontend\\components\\ChatCards.tsx (stock screen card):
 1. column header  Resilience  ->  Resilience (experimental)
 2. footer         'Resilience = model estimate'  ->  'Resilience (experimental) = model estimate'
 3. footer         adds ' Band is taken from your saved risk profile.' after the optional note.
Run from the project root:  python patch_card_labels.py      Then:  docker compose build frontend ; docker compose up -d
Each step skips and reports if its expected text is not found. Safe to run twice."""
import os, re

ROOT = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(ROOT, "frontend", "components", "ChatCards.tsx")
if not os.path.exists(PATH):
    raise SystemExit("SKIPPED everything: frontend\\components\\ChatCards.tsx not found")

with open(PATH, encoding="utf-8", newline="") as f:
    raw = f.read()
nl = "\r\n" if "\r\n" in raw else "\n"
t = raw.replace("\r\n", "\n")

def report(name, status):
    print({"applied": "APPLIED ", "done": "ALREADY DONE ", "missing": "SKIPPED (text not found) "}[status] + name)

# 1. header
if 'className="text-right">Resilience (experimental)</th>' in t:
    report("column header", "done")
elif 'className="text-right">Resilience</th>' in t:
    t = t.replace('className="text-right">Resilience</th>', 'className="text-right">Resilience (experimental)</th>', 1)
    report("column header", "applied")
else:
    report("column header", "missing")

# 2. footer explanation
if "Resilience (experimental) = model estimate" in t:
    report("footer explanation", "done")
elif " Resilience = model estimate" in t:
    t = t.replace(" Resilience = model estimate", " Resilience (experimental) = model estimate", 1)
    report("footer explanation", "applied")
else:
    report("footer explanation", "missing")

# 3. saved-band note, appended right after the optional {d.note ...} expression
NOTE = " Band is taken from your saved risk profile."
pat = re.compile(r'(\{d\.note\s*\?\s*`\s*\$\{d\.note\}`\s*:\s*""\})')
if NOTE in t:
    report("saved-band note", "done")
elif pat.search(t):
    t = pat.sub(lambda m: m.group(1) + NOTE, t, count=1)
    report("saved-band note", "applied")
else:
    report("saved-band note", "missing")

new = t.replace("\n", nl)
if new != raw:
    with open(PATH, "w", encoding="utf-8", newline="") as f:
        f.write(new)
