import json
from pathlib import Path
import pandas as pd

root = Path("data/raw/investments")

for f in sorted(root.rglob("*.csv")):
    print("=" * 80)
    print(f, f"{f.stat().st_size / 1e6:.1f} MB")
    df = pd.read_csv(f, nrows=5)
    print("columns:", list(df.columns))
    print(df.head(3).to_string(max_colwidth=40))
    if "Date" in df.columns:
        full = pd.read_csv(f, usecols=["Date"])
        print("date range:", full["Date"].min(), "->", full["Date"].max(), "| rows:", len(full))

# per-stock files: just count them
per_stock = [p for p in (root / "nifty50").rglob("*.csv") if p.name not in ("NIFTY50_all.csv", "stock_metadata.csv")]
print("\nper-stock csv files:", len(per_stock), [p.name for p in per_stock[:5]])

for f in sorted((root / "amfi").glob("*.txt")):
    print("=" * 80)
    print(f, f"{f.stat().st_size / 1e6:.1f} MB")
    with open(f, "r", encoding="utf-8", errors="ignore") as fh:
        lines = [next(fh).rstrip() for _ in range(25)]
    print("\n".join(lines))

for f in sorted(root.rglob("*.json")):
    print("=" * 80)
    print(f)
    print(json.dumps(json.load(open(f, encoding="utf-8")), indent=1)[:600])