import json
from pathlib import Path

root = Path("data/raw/categorization/bank_txn")
codes = json.load(open(root / "mcc_codes.json"))
print("mcc_codes entries:", len(codes))
print(list(codes.items())[:15])