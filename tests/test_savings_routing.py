"""Short personal savings asks reach the planner; textbook and long-horizon questions do not."""
import pytest
from src.phase6.intent import route


@pytest.mark.parametrize("msg", [
    "plan my savings",
    "how much can I save every month",
    "how much should I save",
])
def test_short_personal_savings_asks_reach_the_planner(msg):
    assert route(msg).intent == "savings_plan"


@pytest.mark.parametrize("msg", [
    "what is a savings plan",
    "how much can I save for retirement",
])
def test_textbook_and_long_horizon_asks_do_not(msg):
    assert route(msg).intent != "savings_plan"


def test_past_tense_question_stays_a_records_question():
    assert route("how much did I save last month").intent == "my_money"
