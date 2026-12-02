"""The demo-user seed script builds exactly the history it promises (pure function; no server needed)."""
import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.phase6 import personal, savings_plan  # noqa: E402

spec = importlib.util.spec_from_file_location("seed_demo_user", ROOT / "scripts" / "seed_demo_user.py")
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)

TODAY = date(2026, 12, 2)


def as_txns(entries):
    return [{"date": e["entry_date"], "kind": e["kind"], "amount_paise": personal.to_paise(e["amount"])} for e in entries]


def test_months_are_the_six_finished_months_and_wrap_over_new_year():
    assert seed.last_complete_months(TODAY, 6) == [(2026, m) for m in range(6, 12)]
    assert seed.last_complete_months(date(2026, 2, 10), 3) == [(2025, 11), (2025, 12), (2026, 1)]


@pytest.mark.parametrize("profile", sorted(seed.PROFILES))
def test_every_entry_is_accepted_by_the_gateways_own_validators(profile):
    for e in seed.build_entries(profile, TODAY):
        assert personal.check_date(e["entry_date"]) < "2026-12-01"          # nothing in the unfinished month
        assert personal.to_paise(e["amount"]) > 0
        assert personal.check_category(e["category"]) == e["category"]
        assert e["description"].endswith(seed.TAG) and len(e["description"]) <= 100


def test_balanced_profile_averages_match_the_documented_numbers():
    b = savings_plan.baseline(as_txns(seed.build_entries("balanced", TODAY)), TODAY)
    assert (b["months_used"], b["avg_income"], b["avg_spend"], b["avg_surplus"]) == (3, 60000.0, 41700.0, 18300.0)
    assert seed.expected_averages("balanced") == {"avg_income": 60000.0, "avg_spend": 41700.0, "avg_surplus": 18300.0}
    all_months = as_txns(seed.build_entries("balanced", TODAY))
    spend = sum(t["amount_paise"] for t in all_months if t["kind"] == "debit") / 100 / 6
    assert spend == 41700.0                                                   # exact over the full 6 months


def test_balanced_profile_gets_a_recommended_plan_and_the_edge_profiles_behave():
    plan = savings_plan.build_plan(savings_plan.baseline(as_txns(seed.build_entries("balanced", TODAY)), TODAY))
    assert plan["status"] == "ok" and plan["monthly_saving"]["amount"] == 14600.0 and plan["monthly_saving"]["source"] == "recommended"
    over = savings_plan.baseline(as_txns(seed.build_entries("overspender", TODAY)), TODAY)
    assert over["avg_surplus"] < 0 and savings_plan.build_plan(over)["status"] == "no_surplus"
    none = savings_plan.baseline(as_txns(seed.build_entries("no_income", TODAY)), TODAY)
    assert none["income_known"] is False and savings_plan.build_plan(none)["status"] == "no_surplus"
    hs = savings_plan.build_plan(savings_plan.baseline(as_txns(seed.build_entries("high_saver", TODAY)), TODAY))
    assert hs["status"] == "ok" and hs["monthly_saving"]["amount"] > 14600


def test_budget_limits_use_valid_categories():
    for profile in seed.PROFILES:
        assert personal.check_limits(seed.budget_limits(profile))
