import pandas as pd
from pathlib import Path

for f in sorted(Path("data/raw").rglob("*.csv")):
    print("=" * 80)
    print(f, f"{f.stat().st_size / 1e6:.1f} MB")
    df = pd.read_csv(f, nrows=5)
    print("n_columns:", len(df.columns))
    print("columns:", list(df.columns))
    print(df.iloc[:3, :10].to_string())
    for lab in ("Class", "isFraud"):
        if lab in df.columns:
            s = pd.read_csv(f, usecols=[lab])[lab]
            print("rows:", len(s))
            print(s.value_counts().to_string())