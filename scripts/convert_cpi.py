
from pathlib import Path
import pandas as pd

# Project data folder
folder = Path("data/macro")

filename = "CPI - Rural, Urban, Combined.xlsx"
source = folder / filename

if not source.exists():
    raise FileNotFoundError(
        f"Cannot find {source}. Check the file location."
    )

print("Reading RBI CPI Excel file...")

# Read the original RBI workbook
raw = pd.read_excel(source, header=None)

# Extract General Index rows only
data = raw[
    raw[2].astype(str).str.strip() == "A) General Index"
].copy()

# Select and rename the relevant columns
data = data.iloc[:, [1, 2, 3, 4, 5, 6, 7, 8, 9]]

data.columns = [
    "month",
    "category",
    "status",
    "rural_cpi_index",
    "rural_inflation_pct",
    "urban_cpi_index",
    "urban_inflation_pct",
    "combined_cpi_index",
    "combined_inflation_pct"
]

# Convert month to date
data["month"] = pd.to_datetime(
    data["month"],
    format="%b-%Y",
    errors="coerce"
)

data = data.dropna(subset=["month"])

# Convert numeric columns
numeric_columns = [
    "rural_cpi_index",
    "rural_inflation_pct",
    "urban_cpi_index",
    "urban_inflation_pct",
    "combined_cpi_index",
    "combined_inflation_pct"
]

for column in numeric_columns:
    data[column] = pd.to_numeric(
        data[column], errors="coerce"
    )

# Prefer Final observations when both Final and
# Provisional records exist for the same month.
data["status_priority"] = (
    data["status"].astype(str).str.strip().str.lower()
    .map({"final": 0, "provisional": 1})
    .fillna(2)
)

data = data.sort_values(
    ["month", "status_priority"]
)

data = data.drop_duplicates(
    subset=["month"], keep="first"
)

data = data.drop(columns=["status_priority", "category"])

# Sort chronologically
data = data.sort_values("month").reset_index(drop=True)

# Save all three CPI categories
all_file = folder / "rbi_cpi_inflation.csv"
data.to_csv(all_file, index=False)

# Save a separate Combined CPI dataset
combined = data[
    ["month", "status", "combined_cpi_index",
     "combined_inflation_pct"]
].copy()

combined.to_csv(
    folder / "rbi_cpi_combined.csv",
    index=False
)

print("\nCPI conversion successful!")
print("Total monthly observations:", len(data))

print("\nLatest Combined CPI observations:")
print(combined.tail(10).to_string(index=False))

print("\nFiles created:")
print(all_file)
print(folder / "rbi_cpi_combined.csv")
