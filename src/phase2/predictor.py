"""Rules-first categorizer with ML fallback. Shared by run_demo.py and the FastAPI router."""
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from src.phase2 import config
from src.phase2.merchant_rules import rules_predict
from src.phase2.text_clean import clean_narration, extract_merchant, ml_text


class CategoryPredictor:
    def __init__(self, model_path=config.MODEL_PATH, min_confidence=config.MIN_CONFIDENCE,
                 use_rules=True, use_ml=True):
        self.min_confidence = min_confidence
        self.use_rules = use_rules
        self.model = None
        self.model_name = None
        if use_ml and Path(model_path).exists():
            bundle = joblib.load(model_path)
            self.model = bundle["pipeline"]
            self.model_name = bundle.get("model_name")
        elif use_ml:
            print(f"[predictor] no model at {model_path}; running rules-only (train it first)")

    @property
    def model_loaded(self):
        return self.model is not None

    def _ml_scores(self, texts):
        if hasattr(self.model, "predict_proba"):
            probs = self.model.predict_proba(texts)
        else:  # LinearSVC: pseudo-confidence from decision scores
            scores = self.model.decision_function(texts) * config.SVM_CONF_SCALE
            scores = scores - scores.max(axis=1, keepdims=True)
            probs = np.exp(scores)
            probs = probs / probs.sum(axis=1, keepdims=True)
        idx = probs.argmax(axis=1)
        return self.model.classes_[idx], probs.max(axis=1)

    def categorize_frame(self, df, overwrite=False):
        """Fill category, category_source, category_confidence (and merchant) for a schema DataFrame."""
        out = df.copy().reset_index(drop=True)
        cats, srcs, confs, merchants, ml_idx = [], [], [], [], []
        for i, r in enumerate(out.itertuples(index=False)):
            desc = str(r.description or "")
            direction = r.direction
            if (not overwrite) and r.category in config.CATEGORY_SET:
                cats.append(r.category)
                srcs.append("given")
                confs.append(1.0)
                merchants.append(r.merchant or extract_merchant(desc))
                continue
            hit = rules_predict(desc, direction) if self.use_rules else None
            if hit:
                cats.append(hit["category"])
                srcs.append("rules")
                confs.append(0.95)
                merchants.append(hit["merchant"])
            else:
                cats.append("Other")
                srcs.append("default")
                confs.append(0.0)
                merchants.append(r.merchant or extract_merchant(desc))
                if self.model is not None and direction == "debit":
                    ml_idx.append(i)
        if ml_idx:
            texts = [ml_text(out.at[i, "description"], out.at[i, "channel"]) for i in ml_idx]
            labels, conf = self._ml_scores(texts)
            for i, lab, c in zip(ml_idx, labels, conf):
                confs[i] = float(c)
                if c >= self.min_confidence:
                    cats[i] = str(lab)
                    srcs[i] = "ml"
                else:
                    srcs[i] = "low_confidence_other"
        out["category"] = cats
        out["category_source"] = srcs
        out["category_confidence"] = np.round(confs, 3)
        out["merchant"] = merchants
        return out

    def predict_one(self, description, amount=None, direction="debit", channel="other"):
        row = pd.DataFrame([{
            "txn_id": "t1", "user_id": "u1", "timestamp": pd.Timestamp.now(),
            "amount": amount if amount is not None else 0.0, "direction": direction,
            "description": description, "merchant": "", "category": "", "channel": channel,
            "balance_after": np.nan,
        }])
        res = self.categorize_frame(row).iloc[0]
        return {"category": res["category"], "confidence": float(res["category_confidence"]),
                "source": res["category_source"], "merchant": res["merchant"],
                "cleaned_description": clean_narration(description)}