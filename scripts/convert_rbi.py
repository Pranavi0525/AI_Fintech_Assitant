
from pathlib import Path
import pandas as pd

folder = Path("data/macro")

filename = (
    "Major Monetary Policy Rates and Reserve Requirements - "
    "Bank Rate, LAF (Repo, Reverse Repo, SDF and MSF) Rates, "
    "CRR & SLR.xlsx"
)

source = folder / filename

if not source.exists():
    raise FileNotFoundError(f"Excel file not found: {source}")

# Read the RBI report without assuming a simple header row
raw = pd.read_excel(source, header=None)

# RBI data starts at Excel row 9 (Python index 8)
data = raw.iloc[8:268, 1:9].copy()

data.columns = [
    "effective_date",
    "bank_rate_pct",
    "repo_rate_pct",
    "reverse_repo_rate_pct",
    "sdf_rate_pct",
    "msf_rate_pct",
    "crr_pct",
    "slr_pct"
]

# Clean dates
data["effective_date"] = pd.to_datetime(
    data["effective_date"], errors="coerce"
)

data = data.dropna(subset=["effective_date"])

# Convert rate columns to numbers.
# RBI uses '-' to indicate no change, not zero.
rate_columns = [
    "bank_rate_pct",
    "repo_rate_pct",
    "reverse_repo_rate_pct",
    "sdf_rate_pct",
    "msf_rate_pct",
    "crr_pct",
    "slr_pct"
]

for column in rate_columns:
    data[column] = pd.to_numeric(
        data[column].replace("-", pd.NA),
        errors="coerce"
    )

# Sort oldest to newest
data = data.sort_values("effective_date")

# Save complete policy rate dataset
data.to_csv(
    folder / "rbi_policy_rates.csv",
    index=False
)

# Extract repo rate observations
repo = data[
    ["effective_date", "repo_rate_pct"]
].dropna(subset=["repo_rate_pct"])

repo.to_csv(
    folder / "rbi_repo_rate.csv",
    index=False
)

print("RBI conversion completed!")
print("Total policy observations:", len(data))
print("Repo rate observations:", len(repo))
print("\nLatest repo rate observations:")
print(repo.tail(10).to_string(index=False))
