"""
Rule-based risk questionnaire. 8 questions, transparent points, total 0-100, five bands,
hard caps (config.RISK_CAPS) and a reason for every point awarded. No machine learning.
"""
from __future__ import annotations

from typing import Dict, List

from src.phase3 import config as cfg

QUESTIONS: List[Dict] = [
    dict(key="age", text="What is your age group?", max_points=10, options=[
        ("18_25", "18-25 years", 10), ("26_35", "26-35 years", 8), ("36_45", "36-45 years", 6),
        ("46_55", "46-55 years", 3), ("56_plus", "56 years or above", 1)]),
    dict(key="income_stability", text="How stable is your income?", max_points=12, options=[
        ("very_stable", "Very stable (government / permanent job, multiple earners)", 12),
        ("stable", "Stable salaried job", 9), ("variable", "Variable (commission, business, freelance)", 5),
        ("unstable", "Irregular or uncertain", 1)]),
    dict(key="dependents", text="How many people depend on your income?", max_points=10, options=[
        ("none", "None", 10), ("one", "One", 7), ("two_three", "Two or three", 4), ("four_plus", "Four or more", 1)]),
    dict(key="horizon", text="When will you need most of this money?", max_points=18, options=[
        ("lt_3", "Within 3 years", 1), ("3_5", "3-5 years", 6), ("5_10", "5-10 years", 12), ("gt_10", "More than 10 years", 18)]),
    dict(key="goal", text="What is the main goal of this investment?", max_points=10, options=[
        ("capital_preservation", "Protect my capital", 1), ("regular_income", "Regular income", 4),
        ("balanced_growth", "Balanced growth", 7), ("wealth_creation", "Long-term wealth creation", 10)]),
    dict(key="loss_tolerance", text="If your portfolio fell 20% in three months, what would you do?", max_points=20, options=[
        ("sell_all", "Sell everything", 0), ("sell_some", "Sell part of it", 6),
        ("hold", "Hold and wait", 13), ("buy_more", "Buy more at lower prices", 20)]),
    dict(key="experience", text="What is your investing experience?", max_points=10, options=[
        ("none", "None (only savings / FDs)", 1), ("basic_mf", "Some mutual funds", 4),
        ("regular_investor", "Regular investor in funds / stocks", 7), ("experienced", "Experienced, 5+ years across market cycles", 10)]),
    dict(key="emergency_fund", text="How many months of expenses do you hold as an emergency fund?", max_points=10, options=[
        ("none", "None", 0), ("lt_3_months", "Less than 3 months", 3), ("3_6_months", "3-6 months", 7), ("gt_6_months", "More than 6 months", 10)]),
]
assert sum(q["max_points"] for q in QUESTIONS) == 100


def get_questionnaire() -> List[Dict]:
    return [dict(key=q["key"], text=q["text"], max_points=q["max_points"],
                 options=[dict(code=c, label=l, points=p) for c, l, p in q["options"]]) for q in QUESTIONS]


def band_from_score(score: float) -> str:
    band = cfg.RISK_BANDS[0][0]
    for name, lo, _hi in cfg.RISK_BANDS:
        if score >= lo:
            band = name
    return band


def score_answers(answers: Dict[str, str]) -> Dict:
    total, breakdown, reasons = 0, [], []
    for q in QUESTIONS:
        key = q["key"]
        if key not in answers:
            raise ValueError(f"Missing answer for '{key}'. Allowed: {[o[0] for o in q['options']]}")
        lookup = {c: (l, p) for c, l, p in q["options"]}
        ans = str(answers[key])
        if ans not in lookup:
            raise ValueError(f"Invalid answer '{ans}' for '{key}'. Allowed: {list(lookup)}")
        label, pts = lookup[ans]
        total += pts
        breakdown.append(dict(question=key, answer=ans, answer_label=label, points=pts, max_points=q["max_points"]))
        reasons.append(f"{q['text']} '{label}' -> {pts}/{q['max_points']} points.")
    score = float(total)
    raw_band = band_from_score(score)
    band_idx = cfg.BAND_ORDER.index(raw_band)
    caps_applied = []
    for cap in cfg.RISK_CAPS:
        if answers.get(cap["question"]) == cap["option"]:
            limit = cfg.BAND_ORDER.index(cap["max_band"])
            if band_idx > limit:
                band_idx = limit
                caps_applied.append(cap["why"])
    band = cfg.BAND_ORDER[band_idx]
    reasons.append(f"Total score {score:.0f}/100 -> band '{raw_band}' by score alone.")
    for why in caps_applied:
        reasons.append(f"CAP APPLIED: {why} Final band: '{band}'.")
    return dict(score=score, band=band, score_band=raw_band, caps_applied=caps_applied,
                reasons=reasons, breakdown=breakdown, disclaimer=cfg.DISCLAIMER)


if __name__ == "__main__":
    sample = dict(age="36_45", income_stability="variable", dependents="two_three", horizon="5_10",
                  goal="balanced_growth", loss_tolerance="hold", experience="basic_mf", emergency_fund="lt_3_months")
    res = score_answers(sample)
    print("SAMPLE answers ->", res["score"], res["band"])
    for r in res["reasons"]:
        print(" -", r)
    print(cfg.DISCLAIMER)