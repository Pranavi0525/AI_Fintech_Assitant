import pytest
from src.phase6 import loan


def test_textbook_emi():
    # Rs 10 lakh, 9% p.a., 5 years -> EMI about 20,758.30 (standard formula)
    c = loan.calculate("personal", 1_000_000, 9, 60)
    assert abs(c["summary"]["emi"] - 20758.30) < 0.5
    assert c["summary"]["months"] == 60
    assert abs(c["summary"]["total_payment"] - 60 * c["summary"]["emi"]) < 5
    assert c["schedule"][-1]["balance"] == 0
    assert abs(sum(r["principal"] for r in c["schedule"]) - 1_000_000) < 0.05


def test_zero_rate():
    c = loan.calculate("car", 120000, 0, 12)
    assert c["summary"]["emi"] == 10000 and c["summary"]["total_interest"] == 0


def test_prepayment_saves_interest_and_time():
    c = loan.calculate("home", 5_000_000, 8.5, 240, extra_monthly=5000)
    pp = c["prepayment"]
    assert pp["interest_saved"] > 0 and pp["months_saved"] > 0 and pp["months"] < 240
    assert pp["schedule"][-1]["balance"] == 0


def test_lump_sum():
    c = loan.calculate("personal", 500_000, 12, 60, lump_sum=100_000, lump_sum_month=6)
    assert c["prepayment"]["interest_saved"] > 0


def test_compare_picks_cheapest_total():
    r = loan.compare([{"name": "A", "principal": 1e6, "annual_rate_pct": 9, "months": 60},
                      {"name": "B", "principal": 1e6, "annual_rate_pct": 9, "months": 36}])
    assert r["cheapest_total_cost"] == "B"


@pytest.mark.parametrize("args", [("personal", 500, 9, 12), ("personal", 1e5, 50, 12), ("personal", 1e5, 9, 200),
                                  ("zzz", 1e5, 9, 12), ("home", 1e5, 9, 0)])
def test_validation(args):
    with pytest.raises(loan.LoanError):
        loan.calculate(*args)


# ---- chat + gateway wiring (no other module needed: loans are computed in the gateway)
import asyncio
from fastapi.testclient import TestClient
from src.phase6 import orchestrator
from app.gateway_main import create_app


def test_parse_slots_lakh_percent_years():
    s = orchestrator.parse_loan_slots("If I take a 10 lakh loan at 9% interest for 5 years, what will my EMI be?")
    assert s == {"principal": 1_000_000.0, "annual_rate_pct": 9.0, "months": 60, "loan_type": "personal"}
    s = orchestrator.parse_loan_slots("home loan of Rs 50,00,000 at 8.5 percent for 20 years")
    assert s["principal"] == 5_000_000.0 and s["months"] == 240 and s["loan_type"] == "home"


def test_chat_returns_loan_card_without_login():
    c = TestClient(create_app())
    r = c.post("/chat", json={"message": "If I take a 10 lakh loan at 9% interest for 5 years, what will my EMI be?"})
    assert r.status_code == 200
    j = r.json()
    assert j["intent"] == "loan_emi" and j["cards"][0]["type"] == "loan_summary"
    assert "20,758" in j["reply_text"].replace(",", ",")


def test_chat_asks_for_missing_slots():
    j = TestClient(create_app()).post("/chat", json={"message": "calculate EMI for a home loan"}).json()
    assert j["intent"] == "loan_emi" and j["cards"][0]["type"] == "loan_form"


def test_gateway_routes():
    c = TestClient(create_app())
    ok = c.post("/loan/calc", json={"principal": 1000000, "annual_rate_pct": 9, "years": 5, "extra_monthly": 2000})
    assert ok.status_code == 200 and ok.json()["prepayment"]["interest_saved"] > 0
    assert c.post("/loan/calc", json={"principal": 1000000, "annual_rate_pct": 9}).status_code == 422
    assert c.post("/loan/calc", json={"principal": 1000000, "annual_rate_pct": 90, "years": 5}).status_code == 422
    cmp = c.post("/loan/compare", json={"offers": [{"principal": 1e6, "annual_rate_pct": 9, "months": 60},
                                                    {"principal": 1e6, "annual_rate_pct": 8, "months": 60}]})
    assert cmp.status_code == 200 and cmp.json()["offers"][1]["emi"] < cmp.json()["offers"][0]["emi"]
