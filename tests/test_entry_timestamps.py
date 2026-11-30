"""Regression: identical same-day manual entries must both reach the Phase 2 analysis (not be merged as duplicates)."""
from src.phase2 import adapters
from src.phase6 import personal


def entry(i, **kw):
    e = {"id": i, "user_id": 7, "entry_date": "2026-11-05", "kind": "debit", "amount": "620.00",
         "description": "UPI-ZOMATO-DINNER", "category": None}
    e.update(kw)
    return e


def test_identical_entries_get_different_timestamps_on_the_same_date():
    a, b = personal.entry_to_budget_txn(entry(1)), personal.entry_to_budget_txn(entry(2))
    assert a["timestamp"] != b["timestamp"]
    assert a["timestamp"][:10] == b["timestamp"][:10] == "2026-11-05"


def test_timestamp_stays_a_valid_time_inside_the_day():
    for i in (1, 59, 60, 3599, 3600, 3601, 987654):
        ts = personal.entry_to_budget_txn(entry(i))["timestamp"]
        assert ts[:11] == "2026-11-05T" and ts[11:13] == "12"
        assert 0 <= int(ts[14:16]) < 60 and 0 <= int(ts[17:19]) < 60


def test_phase2_keeps_both_identical_entries():
    rows = [personal.entry_to_budget_txn(entry(i)) for i in (1, 2)]
    df = adapters.from_api_json(rows)
    assert len(df) == 2 and float(df["amount"].sum()) == 1240.0
