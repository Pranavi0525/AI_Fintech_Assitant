"""Planning maths and its gateway routes (pure code, no services needed)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.phase6 import planning as pl  # noqa: E402


def test_sip_matches_the_closed_form_annuity_due():
    r = pl.sip_projection(10000, 12, 10)
    i, n = 0.01, 120
    assert r["total_invested"] == 1_200_000
    assert r["future_value"] == pytest.approx(10000 * ((1 + i) ** n - 1) / i * (1 + i), abs=1)
    assert r["estimated_gain"] == pytest.approx(r["future_value"] - r["total_invested"], abs=0.01)
    assert r["yearly"][-1]["value"] == r["future_value"] and len(r["yearly"]) == 10


def test_sip_zero_return_and_step_up():
    z = pl.sip_projection(5000, 0, 5)
    assert z["future_value"] == z["total_invested"] == 300_000
    s = pl.sip_projection(5000, 0, 3, step_up_pct=10)
    assert s["total_invested"] == pytest.approx(5000 * 12 * (1 + 1.1 + 1.21), abs=0.01)


def test_sip_compare_orders_by_amount_and_checks_count():
    c = pl.sip_compare([5000, 10000, 15000], 12, 10)
    fv = [o["future_value"] for o in c["options"]]
    assert fv == sorted(fv) and c["options"][1]["future_value"] == pytest.approx(2 * c["options"][0]["future_value"], abs=0.02)
    with pytest.raises(pl.PlanningError):
        pl.sip_compare([5000], 12, 10)


@pytest.mark.parametrize("args", [(50, 12, 10), (10000, -1, 10), (10000, 12, 0), (10000, 12, 61), (10000, 31, 10),
                                  (10000, "x", 10), (10000, 12, 2.5)])
def test_sip_rejects_bad_input(args):
    with pytest.raises(pl.PlanningError):
        pl.sip_projection(*args)


def test_retirement_expense_grows_and_gap_is_closed_by_the_suggested_sip():
    r = pl.retirement(30, 60, 85, 50000, 6, 12, 8, current_corpus=0, monthly_sip=0)
    assert r["monthly_expense_at_retirement"] == pytest.approx(50000 * 1.06 ** 30, abs=0.01)
    assert not r["on_track"] and r["gap"] == r["corpus_needed"] and r["extra_monthly_sip_needed"] > 0
    ok = pl.retirement(30, 60, 85, 50000, 6, 12, 8, monthly_sip=r["extra_monthly_sip_needed"])
    assert ok["on_track"] or ok["gap"] < 50  # the SIP is rounded to paise, and 0.005 x ~3,500 months-factor is about 17
    assert ok["projected_corpus"] == pytest.approx(r["corpus_needed"], rel=1e-4)


def test_retirement_zero_real_return_needs_simple_sum():
    r = pl.retirement(40, 60, 80, 10000, 0, 0, 0)
    assert r["corpus_needed"] == 10000 * 12 * 20 and r["extra_monthly_sip_needed"] == pytest.approx(r["corpus_needed"] / 240, abs=0.01)


@pytest.mark.parametrize("kw", [dict(current_age=60, retirement_age=55, life_expectancy=85),
                                dict(current_age=30, retirement_age=60, life_expectancy=60),
                                dict(current_age=30, retirement_age=60, life_expectancy=85, monthly_expense_today=500)])
def test_retirement_rejects_bad_ages_and_expenses(kw):
    base = dict(current_age=30, retirement_age=60, life_expectancy=85, monthly_expense_today=50000, inflation_pct=6,
                pre_return_pct=11, post_return_pct=7)
    with pytest.raises(pl.PlanningError):
        pl.retirement(**{**base, **kw})


def test_portfolio_percentages_concentration_flags_and_drift():
    r = pl.portfolio_analysis([{"name": "A", "asset_class": "equity", "value": 600000},
                               {"name": "B", "asset_class": "Debt", "value": 300000},
                               {"asset_class": "gold", "value": 100000}], {"Equity": 50, "Debt": 40, "Gold": 10})
    assert sum(a["pct"] for a in r["allocation"]) == pytest.approx(100, abs=0.02)
    assert r["total_value"] == 1_000_000 and r["holdings"][0]["name"] == "A"
    assert r["concentration_hhi"] == pytest.approx(4600, abs=0.01) and r["flags"][0]["code"] == "single_holding_over_25"
    assert {d["asset_class"]: d["difference_pct"] for d in r["drift"]} == {"Equity": 10.0, "Debt": -10.0, "Gold": 0.0}
    even = pl.portfolio_analysis([{"asset_class": "equity", "value": 1}, {"asset_class": "debt", "value": 1}] * 5)
    assert even["concentration_hhi"] == pytest.approx(1000, abs=0.01)


@pytest.mark.parametrize("holdings,target", [([], None), ([{"asset_class": "crypto", "value": 5}], None),
                                             ([{"asset_class": "equity", "value": 0}], None),
                                             ([{"asset_class": "equity", "value": 5}], {"Equity": 50})])
def test_portfolio_rejects_bad_input(holdings, target):
    with pytest.raises(pl.PlanningError):
        pl.portfolio_analysis(holdings, target)


# ------------------------------------------------------------------ gateway routes
def _client():
    from fastapi.testclient import TestClient
    from app.gateway_main import create_app
    return TestClient(create_app())


def test_routes_return_results_and_422_on_bad_input():
    c = _client()
    r = c.post("/planning/sip", json={"monthly": 10000, "annual_return_pct": 12, "years": 10})
    assert r.status_code == 200 and r.json()["future_value"] == pytest.approx(2323390.76, abs=1) and "disclaimer" in r.json()
    assert c.post("/planning/sip", json={"monthly": 5, "annual_return_pct": 12, "years": 10}).status_code == 422
    assert c.post("/planning/sip", json={"monthly": 5000, "annual_return_pct": 12, "years": 10, "x": 1}).status_code == 422
    assert c.post("/planning/sip-compare", json={"amounts": [5000, 10000], "annual_return_pct": 12, "years": 5}).status_code == 200
    ret = c.post("/planning/retirement", json={"current_age": 30, "retirement_age": 60, "monthly_expense_today": 50000})
    assert ret.status_code == 200 and ret.json()["years_to_retirement"] == 30
    assert c.post("/planning/retirement", json={"current_age": 70, "retirement_age": 60, "monthly_expense_today": 50000}).status_code == 422
    pf = c.post("/planning/portfolio", json={"holdings": [{"asset_class": "equity", "value": 1000}, {"asset_class": "debt", "value": 1000}]})
    assert pf.status_code == 200 and pf.json()["allocation"][0]["pct"] == 50.0
    assert c.post("/planning/portfolio", json={"holdings": [{"asset_class": "nft", "value": 10}]}).status_code == 422
