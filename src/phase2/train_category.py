"""
Train and evaluate the transaction category model.
Run from the project root:  python -m src.phase2.train_category            (full run)
                            python -m src.phase2.train_category --fraction 0.003   (quick smoke test)

Labels are PROXY labels (MCC -> canonical category). See config.py for assumptions.
"""
import argparse
import json
import time
from datetime import datetime

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression, SGDClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC

from src.phase2 import config
from src.phase2.adapters import (from_categorization_dataset, load_card_transactions_sample,
                                 load_mcc_descriptions)
from src.phase2.merchant_rules import rules_predict
from src.phase2.text_clean import ml_text


def make_features():
    """TF-IDF word (1-2) + character (2-4) n-grams. Always fitted on training data only."""
    return FeatureUnion([
        ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2, max_features=100_000,
                                 sublinear_tf=True)),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), min_df=3, max_features=150_000,
                                 sublinear_tf=True)),
    ])


def model_factories(seed):
    return {
        "LogisticRegression": lambda: LogisticRegression(max_iter=300, C=5.0, class_weight="balanced",
                                                         random_state=seed),
        "LinearSVC": lambda: LinearSVC(C=0.5, class_weight="balanced", random_state=seed),
        "SGD_modified_huber": lambda: SGDClassifier(loss="modified_huber", alpha=1e-5, max_iter=30,
                                                    tol=1e-3, class_weight="balanced", random_state=seed,
                                                    n_jobs=-1),
    }


def score(y_true, y_pred):
    labels = sorted(set(y_true))   # macro over classes that exist in the test set
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "macro_f1": float(f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0)),
        "weighted_f1": float(f1_score(y_true, y_pred, labels=labels, average="weighted", zero_division=0)),
    }


def write_mapping_report(mcc_desc, mcc_counts):
    rows = []
    for code, desc in mcc_desc.items():
        cat, how = config.map_mcc(code, desc)
        try:
            n = int(mcc_counts.get(int(code), 0))
        except ValueError:
            n = 0
        rows.append({"mcc": code, "description": desc, "category": cat, "mapped_by": how,
                     "rows_in_sample": n})
    df = pd.DataFrame(rows).sort_values(["category", "mcc"]).reset_index(drop=True)
    df.to_csv(config.MCC_MAPPING_REPORT_PATH, index=False)
    print(f"\n[mapping] {len(df)} MCC labels -> canonical categories (saved to {config.MCC_MAPPING_REPORT_PATH})")
    print(df.groupby("category").size().to_string())
    weak = df[df["mapped_by"].str.contains("low-confidence")]
    print(f"\n[mapping] {len(weak)} labels mapped with LOW confidence (review these):")
    for r in weak.itertuples():
        print(f"   {r.mcc:>5}  {r.description[:55]:<55} -> {r.category}  [{r.mapped_by}]")
    return df


def save_confusion_matrix(y_true, y_pred, labels, path, title):
    cm = confusion_matrix(y_true, y_pred, labels=labels)
    row_sums = cm.sum(axis=1, keepdims=True)
    norm = np.divide(cm, row_sums, out=np.zeros(cm.shape, dtype=float), where=row_sums > 0)
    fig, ax = plt.subplots(figsize=(11, 9))
    im = ax.imshow(norm, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=8)
    for i in range(len(labels)):
        for j in range(len(labels)):
            if cm[i, j] > 0:
                ax.text(j, i, str(cm[i, j]), ha="center", va="center", fontsize=7,
                        color="white" if norm[i, j] > 0.5 else "black")
    ax.set_xlabel("Predicted category")
    ax.set_ylabel("True category (proxy label from MCC)")
    ax.set_title(title)
    fig.colorbar(im, ax=ax, label="Row-normalised (recall)")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def run(fraction, seed):
    config.ensure_dirs()
    t_all = time.time()
    print("=" * 80)
    print("PHASE 2 | CATEGORY MODEL TRAINING (proxy labels from MCC)")
    print("=" * 80)

    print("\n[1/7] Loading data")
    mcc_desc = load_mcc_descriptions()
    raw = load_card_transactions_sample(fraction, seed)
    write_mapping_report(mcc_desc, raw["mcc"].value_counts())

    print("\n[2/7] Adapting to the shared schema and building model text")
    df = from_categorization_dataset(raw, mcc_desc)
    n_credit = int((df["direction"] == "credit").sum())
    df = df[df["direction"] == "debit"].reset_index(drop=True)
    print(f"[data] kept {len(df):,} debit rows (dropped {n_credit:,} refund/credit rows)")
    df["text"] = [ml_text(d, c) for d, c in zip(df["description"], df["channel"])]
    print("\n[data] class distribution (proxy labels):")
    print(df["category"].value_counts().to_string())
    missing = [c for c in config.CATEGORIES if c not in set(df["category"])]
    print(f"\n[data] canonical categories with NO rows in this dataset (rules-only): {missing}")

    print("\n[3/7] Time-based split (train = earliest 80%, test = latest 20%)")
    df = df.sort_values("timestamp").reset_index(drop=True)
    cut = int(len(df) * (1 - config.TEST_FRACTION))
    train, test = df.iloc[:cut], df.iloc[cut:]
    print(f"[split] train {len(train):,} rows: {train['timestamp'].min()} -> {train['timestamp'].max()}")
    print(f"[split] test  {len(test):,} rows: {test['timestamp'].min()} -> {test['timestamp'].max()}")
    ytr, yte = train["category"].tolist(), test["category"].tolist()

    print("\n[4/7] Fitting TF-IDF (word + char n-grams) on TRAIN ONLY")
    feats = make_features()
    Xtr = feats.fit_transform(train["text"].tolist())
    Xte = feats.transform(test["text"].tolist())
    print(f"[tfidf] feature matrix train {Xtr.shape}, test {Xte.shape}")

    print("\n[5/7] Baselines and models")
    results, preds, fitted = {}, {}, {}
    majority = pd.Series(ytr).value_counts().idxmax()
    results["baseline_majority_class"] = score(yte, [majority] * len(yte))
    hits = [rules_predict(d, "debit") for d in test["description"]]
    rules_pred = [h["category"] if h else "Other" for h in hits]
    fire_rate = float(np.mean([h is not None for h in hits]))
    results["baseline_rules_only"] = score(yte, rules_pred)
    print(f"[baseline] majority class '{majority}': macro-F1 {results['baseline_majority_class']['macro_f1']:.4f}")
    print(f"[baseline] rules only: macro-F1 {results['baseline_rules_only']['macro_f1']:.4f} "
          f"(rules fired on {fire_rate:.1%} of test rows; the dataset has no Indian merchant names)")

    factories = model_factories(seed)
    for name, factory in factories.items():
        print(f"[model] fitting {name} ...")
        t0 = time.time()
        clf = factory()
        clf.fit(Xtr, ytr)
        secs = time.time() - t0
        pred = clf.predict(Xte)
        results[name] = score(yte, pred)
        results[name]["train_seconds"] = round(secs, 1)
        preds[name], fitted[name] = pred, clf
        r = results[name]
        print(f"[model] {name}: accuracy {r['accuracy']:.4f} | macro-F1 {r['macro_f1']:.4f} | "
              f"weighted-F1 {r['weighted_f1']:.4f} | {secs:.0f}s")

    best_name = max(factories, key=lambda n: results[n]["macro_f1"])
    best_pred = preds[best_name]
    hybrid_pred = [h["category"] if h else p for h, p in zip(hits, best_pred)]
    results["hybrid_rules_then_" + best_name] = score(yte, hybrid_pred)
    print(f"\n[best] {best_name} (primary metric macro-F1 = {results[best_name]['macro_f1']:.4f})")
    gain = results[best_name]["macro_f1"] - results["baseline_rules_only"]["macro_f1"]
    print(f"[best] ML adds {gain:+.4f} macro-F1 over rules-only on this dataset")

    print("\n[6/7] Per-class results for the best model (weak classes are NOT hidden)")
    labels = sorted(set(yte))
    print(classification_report(yte, best_pred, labels=labels, digits=3, zero_division=0))
    report = classification_report(yte, best_pred, labels=labels, output_dict=True, zero_division=0)
    weak = [lab for lab in labels if report[lab]["f1-score"] < config.LOW_CONF_F1
            or report[lab]["support"] < config.LOW_SUPPORT]
    print(f"[weak] classes with F1 < {config.LOW_CONF_F1} or fewer than {config.LOW_SUPPORT} test rows: {weak}")
    cm_labels = sorted(set(yte) | set(best_pred))
    save_confusion_matrix(yte, best_pred, cm_labels, config.CONFUSION_PATH,
                          f"Confusion matrix - {best_name} (time-based test set)")
    print(f"[saved] {config.CONFUSION_PATH}")

    print("\n[7/7] Unseen-merchant check (the honest generalisation number)")
    gss = GroupShuffleSplit(n_splits=1, test_size=config.TEST_FRACTION, random_state=seed)
    tr_idx, te_idx = next(gss.split(df, groups=df["merchant"]))
    feats_g = make_features()
    Xg_tr = feats_g.fit_transform(df.iloc[tr_idx]["text"].tolist())
    Xg_te = feats_g.transform(df.iloc[te_idx]["text"].tolist())
    clf_g = factories[best_name]()
    clf_g.fit(Xg_tr, df.iloc[tr_idx]["category"].tolist())
    unseen = score(df.iloc[te_idx]["category"].tolist(), clf_g.predict(Xg_te))
    print(f"[unseen merchants] {best_name}: accuracy {unseen['accuracy']:.4f} | "
          f"macro-F1 {unseen['macro_f1']:.4f}  (merchants in test never appear in train)")

    final_pipe = Pipeline([("tfidf", feats), ("clf", fitted[best_name])])
    joblib.dump({"pipeline": final_pipe, "model_name": best_name, "classes": list(final_pipe.classes_),
                 "trained_at": datetime.now().isoformat(timespec="seconds"), "seed": seed,
                 "sample_fraction": fraction, "split": "time-based 80/20",
                 "min_confidence": config.MIN_CONFIDENCE}, config.MODEL_PATH)
    print(f"\n[saved] {config.MODEL_PATH}")

    comparison = pd.DataFrame([{"model": k, **v} for k, v in results.items()])
    comparison.to_csv(config.COMPARISON_PATH, index=False)
    print(f"[saved] {config.COMPARISON_PATH}")
    print(comparison.to_string(index=False))

    metrics = {
        "note": "Labels are PROXY labels derived from MCC; the dataset has no narration text. "
                "Features: merchant_id, city, state, chip/online, channel tokens. Amount is not a feature.",
        "dataset": {"rows_after_cleaning_debits": int(len(df)), "sample_fraction": fraction,
                    "train_rows": int(len(train)), "test_rows": int(len(test)),
                    "train_period": [str(train["timestamp"].min()), str(train["timestamp"].max())],
                    "test_period": [str(test["timestamp"].min()), str(test["timestamp"].max())],
                    "class_counts": {k: int(v) for k, v in df["category"].value_counts().items()},
                    "categories_with_no_rows": missing},
        "split": "time-based, latest 20% is test",
        "primary_metric": "macro_f1",
        "models": results,
        "best_model": best_name,
        "best_model_per_class": report,
        "weak_classes": weak,
        "rules_fire_rate_on_test": fire_rate,
        "unseen_merchant_holdout": unseen,
        "seed": seed,
        "trained_at": datetime.now().isoformat(timespec="seconds"),
    }
    with open(config.METRICS_PATH, "w", encoding="utf-8") as fh:
        json.dump(metrics, fh, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    print(f"[saved] {config.METRICS_PATH}")
    print(f"\nDone in {time.time() - t_all:.0f}s.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Train the Phase 2 category model")
    ap.add_argument("--fraction", type=float, default=config.SAMPLE_FRACTION,
                    help="fraction of transactions_data.csv rows to sample (default 0.01)")
    ap.add_argument("--seed", type=int, default=config.SEED)
    args = ap.parse_args()
    run(args.fraction, args.seed)