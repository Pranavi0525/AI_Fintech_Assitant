"""Router regression: stock-screen wording goes to the screener, textbook questions still go to the RAG."""
import pytest
from src.phase6.intent import route
from src.phase3 import stock_screen


def _intent(msg):
    r = route(msg)
    try:
        return r.intent
    except AttributeError:
        return r[0]


@pytest.mark.parametrize("msg", [
    "screen stocks for a moderate investor",
    "screen stocks for a conservative investor",
    "stocks for an aggressive investor",
    "shortlist some stocks for a balanced profile",
])
def test_screen_wording_reaches_the_stock_screener(msg):
    assert _intent(msg) == "stock_screen"


@pytest.mark.parametrize("msg", [
    "what is a stock",
    "what is a stock screener",
    "what is a liquid fund",
])
def test_textbook_questions_do_not_reach_the_stock_screener(msg):
    assert _intent(msg) != "stock_screen"


def test_ml_weight_is_low_because_the_real_result_was_weak():
    assert stock_screen.ML_WEIGHT <= 0.10
