"""Stock screen through the chat path (mocked services): routing, login, band cap, validator, refusals."""
import asyncio
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_phase6 import Fake, env, make_token  # noqa: E402

from src.phase6 import intent, orchestrator  # noqa: E402
from src.phase6.clients import Registry  # noqa: E402
from src.phase6.store import Store  # noqa: E402

PICK = dict(rank=1, symbol="HINDUNILVR", name="Hindustan Unilever", sector="FMCG", score=81.2, beta=0.62, vol_pct=17.4,
            drawdown_pct=14.9, cagr3y_pct=6.1, sharpe=0.31, reasons=["beta 0.62, within the 0.90 limit"],
            resilience_pct=74.3, drivers=[dict(feature="vol_1y", label="1-year volatility", effect="helps")])
SCREEN = dict(band_requested="Aggressive", band_used="Moderately Conservative", cap_reasons=["capped"], savings_rate_pct=4.0,
              criteria=dict(max_beta=0.9, max_vol_pct=28.0, max_drawdown_pct=35.0), window_years=3, universe_size=39,
              with_data=37, passing=9, picks=[PICK], excluded={"over_beta": 20}, data_as_of="2026-11-27",
              ml=dict(used=True, weight_pct=35, horizon_days=252, drawdown_limit_pct=20, walk_forward_auc=0.7),
              disclaimer="Educational screen.")


def make(tmp_path, band="Aggressive", income=60000.0, rate=4.0, screen=None, status=200, budget_offline=False):
    fake = Fake()
    fake.on("payments", "GET", "/transactions", env([]))
    summary = {"total_income": income, "savings_rate_pct": rate, "total_spend": 57600.0}
    fake.on("budget", "POST", "/analyze", {"month": "2026-11", "summary": summary, "alerts": [], "tips": []})
    fake.on("investments", "POST", "/screen-stocks", screen if screen is not None else SCREEN, status=status)
    if budget_offline:
        fake.go_offline("budget")
    registry = Registry(transport=httpx.MockTransport(fake.handle))
    store = Store(tmp_path / "gw.db")
    if band:
        store.save_band(7, band, 55.0)
    store.add_entry(7, "2026-11-01", "credit", 6000000, "SALARY", None)
    return fake, registry, store


def chat(ctx, msg, token="__default__"):
    _, registry, store = ctx
    token = make_token(7) if token == "__default__" else token
    return asyncio.run(orchestrator.handle_chat(msg, [], token, registry=registry, store=store))


@pytest.mark.parametrize("msg,expected", [
    ("Which stocks suit my profile?", "stock_screen"),
    ("suggest some good Indian stocks for me", "stock_screen"),
    ("give me low risk stocks", "stock_screen"),
    ("what is a stock", "knowledge_qa"),
    ("explain what shares are", "knowledge_qa"),
    ("which stock should I buy this week", "knowledge_qa"),      # timing/tip: stays with the refusing knowledge module
    ("give me a multibagger stock tip", "knowledge_qa"),
    ("which fund should I invest in?", "investment_reco"),         # unchanged
])
def test_router(msg, expected):
    assert intent.route(msg).intent == expected


def test_us_stock_question_is_still_refused(tmp_path):
    out = chat(make(tmp_path), "suggest the best two US stocks for me")
    assert out["intent"] == "out_of_scope" and "US stocks" in out["reply_text"] and not out["cards"]


def test_screen_card_and_text(tmp_path):
    ctx = make(tmp_path)
    out = chat(ctx, "Which stocks suit my profile?")
    card = out["cards"][0]
    assert out["intent"] == "stock_screen" and card["type"] == "stock_screen"
    assert card["data"]["picks"][0]["symbol"] == "HINDUNILVR"
    assert "Hindustan Unilever" in out["reply_text"] and "not a recommendation" in out["reply_text"]
    body = [c for c in ctx[0].calls if c["path"] == "/screen-stocks"][0]["body"]
    assert body["band"] == "Aggressive" and body["savings_rate_pct"] == 4.0       # the user's own savings rate is sent


def test_no_income_sends_no_savings_rate(tmp_path):
    ctx = make(tmp_path, income=0.0, rate=None)
    chat(ctx, "Which stocks suit my profile?")
    body = [c for c in ctx[0].calls if c["path"] == "/screen-stocks"][0]["body"]
    assert "savings_rate_pct" not in body


def test_login_required(tmp_path):
    assert chat(make(tmp_path), "Which stocks suit my profile?", token=None).get("requires_login") is True


def test_no_saved_band_asks_for_the_questionnaire(tmp_path):
    out = chat(make(tmp_path, band=None), "Which stocks suit my profile?")
    assert out["cards"][0]["type"] == "risk_questionnaire"


def test_budget_offline_still_screens_with_a_note(tmp_path):
    out = chat(make(tmp_path, budget_offline=True), "Which stocks suit my profile?")
    assert out["cards"][0]["type"] == "stock_screen" and "could not adjust" in out["reply_text"]


def test_reply_text_numbers_are_all_in_the_card():
    from src.phase7 import numcheck
    text = orchestrator.summarize_stock_screen(SCREEN)
    v = numcheck.validate_numbers(text, [[{"type": "stock_screen", "data": SCREEN}], None], "Which stocks suit my profile?")
    assert v["status"] == "ok", v


def test_prices_not_downloaded_gives_a_clear_message(tmp_path):
    out = chat(make(tmp_path, screen={"detail": "No cached price data"}, status=409), "Which stocks suit my profile?")
    assert "not been downloaded" in out["reply_text"] and not out["cards"]


def test_ml_sentence_and_resilience_numbers_pass_the_validator():
    text = orchestrator.summarize_stock_screen(SCREEN)
    assert "resilience estimate 74.3%" in text and "252 trading days" in text
