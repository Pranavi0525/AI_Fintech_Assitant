import pandas as pd
from pathlib import Path

root = Path("data/raw/categorization")
files = sorted(list(root.rglob("*.csv")) + list(root.rglob("*.xlsx")))
if not files:
    print("No CSV/XLSX files found in", root)

for f in files:
    print("=" * 80)
    print(f, f"{f.stat().st_size / 1e6:.1f} MB")
    df = pd.read_csv(f, nrows=20000) if f.suffix == ".csv" else pd.read_excel(f, nrows=20000)
    print("columns:", list(df.columns))
    print("dtypes:", df.dtypes.astype(str).to_dict())
    print(df.head(5).to_string(max_colwidth=50))
    for col in df.select_dtypes(include=["object", "string"]).columns:
        n = df[col].nunique()
        if n <= 40:
            print(f"\n[{col}] {n} unique values (looks like a label or category column):")
            print(df[col].value_counts().head(20).to_string())
        else:
            print(f"\n[{col}] {n} unique values, samples: {df[col].dropna().sample(min(5, len(df))).tolist()}")