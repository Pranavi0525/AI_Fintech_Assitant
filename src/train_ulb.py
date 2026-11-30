"""Train and compare fraud models on ULB. Also holds the training routine that
train_paysim.py and train_ieee.py reuse.

Usage: python src\\train_ulb.py [--smote] [--models lr rf xgb lgbm]
                              [--threshold-strategy f1|precision] [--min-precision 0.5]
"""
import argparse
import gc
import json
import os
import random
import time

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score,
                             precision_recall_curve, precision_score, recall_score,
                             roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

import config
from data_loader import LOADERS, Preprocessor, time_split

MODEL_KEYS = ["lr", "rf", "xgb", "lgbm"]
NAMES = {"lr": "LogisticRegression", "rf": "RandomForest",
         "xgb": "XGBoost", "lgbm": "LightGBM"}
REVIEW_MIN_PRECISION = 0.10  # sets the default REVIEW threshold (chosen on validation)


def parse_args(description, extra=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--models", nargs="+", choices=MODEL_KEYS, default=MODEL_KEYS)
    parser.add_argument("--smote", action="store_true",
                        help="also train SMOTE variants (LR and XGBoost), training split only")
    parser.add_argument("--threshold-strategy", choices=["f1", "precision"], default="f1")
    parser.add_argument("--min-precision", type=float, default=0.5)
    if extra:
        extra(parser)
    return parser.parse_args()


def set_seeds():
    os.environ["PYTHONHASHSEED"] = str(config.SEED)
    random.seed(config.SEED)
    np.random.seed(config.SEED)


def pick_threshold(y, prob, strategy, min_precision):
    precision, recall, thresholds = precision_recall_curve(y, prob)
    precision, recall = precision[:-1], recall[:-1]
    if strategy == "precision":
        ok = np.flatnonzero(precision >= min_precision)
        if len(ok):
            return float(thresholds[ok[np.argmax(recall[ok])]])
        print(f"    [warn] precision >= {min_precision} never reached; using max F1")
    f1 = 2 * precision * recall / np.maximum(precision + recall, 1e-12)
    return float(thresholds[np.argmax(f1)])


def review_threshold(y, prob, block):
    """Lowest validation threshold with precision >= REVIEW_MIN_PRECISION, capped at block."""
    precision, _, thresholds = precision_recall_curve(y, prob)
    ok = np.flatnonzero(precision[:-1] >= REVIEW_MIN_PRECISION)
    return float(min(thresholds[ok[0]], block)) if len(ok) else float(block)


def evaluate(y, prob, threshold):
    pred = (prob >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return {
        "pr_auc": float(average_precision_score(y, prob)),
        "roc_auc": float(roc_auc_score(y, prob)),
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "f1": float(f1_score(y, pred, zero_division=0)),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "fraud_rate": float(np.mean(y)),
    }


def prep_steps(kind):
    steps = [("imputer", SimpleImputer(strategy="median", keep_empty_features=True))]
    if kind == "lr":
        steps.append(("scaler", StandardScaler()))
    return steps


def make_classifier(kind, pos_weight, n_rows, weighted=True):
    if kind == "lr":
        return LogisticRegression(max_iter=1000, random_state=config.SEED,
                                  class_weight="balanced" if weighted else None)
    if kind == "rf":
        # On large data each tree sees a subsample to limit memory and run time.
        return RandomForestClassifier(
            n_estimators=150, max_depth=16, min_samples_leaf=5, n_jobs=-1,
            class_weight="balanced_subsample" if weighted else None,
            max_samples=0.3 if n_rows > 300_000 else None, random_state=config.SEED)
    if kind == "xgb":
        from xgboost import XGBClassifier
        return XGBClassifier(
            n_estimators=2000, learning_rate=0.03, max_depth=6, min_child_weight=5,
            subsample=0.8, colsample_bytree=0.8, reg_lambda=5.0, max_delta_step=1,
            scale_pos_weight=pos_weight if weighted else 1.0, tree_method="hist",
            eval_metric="aucpr", early_stopping_rounds=100, n_jobs=-1,
            random_state=config.SEED)
    from lightgbm import LGBMClassifier
    return LGBMClassifier(
        n_estimators=2000, learning_rate=0.02, num_leaves=63, min_child_samples=100,
        subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=5.0,
        scale_pos_weight=pos_weight if weighted else 1.0, metric="average_precision",
        deterministic=True, force_col_wise=True, n_jobs=-1,
        random_state=config.SEED, verbose=-1)


def fit_model(kind, X_train, y_train, X_val, y_val, pos_weight, smote=False):
    clf = make_classifier(kind, pos_weight, len(X_train), weighted=not smote)
    if smote:
        from imblearn.over_sampling import SMOTE
        # SMOTE needs complete, comparably scaled data. Fitted on training rows only.
        prep = Pipeline([("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
                         ("scaler", StandardScaler())])
        Z_train = prep.fit_transform(X_train)
        Z_res, y_res = SMOTE(sampling_strategy=0.1, random_state=config.SEED).fit_resample(
            Z_train, y_train)
        del Z_train
        if kind == "xgb":
            clf.fit(Z_res, y_res, eval_set=[(prep.transform(X_val), y_val)], verbose=False)
        else:
            clf.fit(Z_res, y_res)
        return Pipeline(prep.steps + [("clf", clf)])
    if kind in ("lr", "rf"):
        return Pipeline(prep_steps(kind) + [("clf", clf)]).fit(X_train, y_train)
    if kind == "xgb":
        clf.fit(X_train, y_train, eval_set=[(X_val, y_val)], verbose=False)
    else:
        from lightgbm import early_stopping
        clf.fit(X_train, y_train, eval_set=[(X_val, y_val)],
                callbacks=[early_stopping(100, first_metric_only=True, verbose=False)])
    return clf


def plot_pr(name, model_name, curves, test_metrics):
    fig, ax = plt.subplots(figsize=(7, 5))
    for label, y, prob in curves:
        precision, recall, _ = precision_recall_curve(y, prob)
        ax.plot(recall, precision, label=f"{label} (PR-AUC {average_precision_score(y, prob):.3f})")
    ax.scatter([test_metrics["recall"]], [test_metrics["precision"]], color="black",
               zorder=3, label="test at chosen threshold")
    ax.axhline(test_metrics["fraud_rate"], ls="--", color="grey", label="test fraud rate (chance)")
    ax.set(xlabel="Recall", ylabel="Precision", title=f"{name}: {model_name}",
           xlim=(0, 1.01), ylim=(0, 1.02))
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    fig.savefig(config.REPORTS_DIR / f"{name}_pr_curve.png", dpi=150)
    plt.close(fig)


def run(dataset, args, name=None, use_balances=True, sample_every=1):
    name = name or dataset
    set_seeds()
    config.ensure_dirs()
    cfg = config.DATASETS[dataset]
    print("=" * 78 + f"\nTRAINING: {name}\n" + "=" * 78)

    df = LOADERS[dataset]()
    if sample_every > 1:  # systematic sample in time order, for low-RAM machines
        df = df.sort_values(cfg["time"], kind="stable").iloc[::sample_every].reset_index(drop=True)
        print(f"[sample] keeping every {sample_every}th row: {len(df):,} rows")
    y_all = df[cfg["label"]].to_numpy(dtype="int8")
    splits = dict(zip(("train", "val", "test"), time_split(df, cfg["time"])))
    summary = {}
    for split, idx in splits.items():
        times = df[cfg["time"]].to_numpy()[idx]
        fraud = int(y_all[idx].sum())
        summary[split] = {"rows": len(idx), "fraud": fraud,
                          "time_min": float(times.min()), "time_max": float(times.max())}
        print(f"[split] {split:5s} rows={len(idx):>9,} fraud={fraud:>6,} "
              f"({y_all[idx].mean():.3%}) time {times.min():.0f}..{times.max():.0f}")
        if fraud == 0 or fraud == len(idx):
            raise ValueError(f"The {split} split has only one class; cannot evaluate.")

    prep = Preprocessor(dataset, use_balances).fit(df.iloc[splits["train"]])
    X, y = {}, {}
    for split, idx in splits.items():
        X[split] = prep.transform(df.iloc[idx])
        y[split] = y_all[idx]
    del df
    gc.collect()
    print(f"[prep] {len(prep.feature_names)} features")
    if dataset == "ieee":
        print(f"[prep] dropped {len(prep.dropped_columns)} sparse or constant columns")

    pos_weight = float((y["train"] == 0).sum() / (y["train"] == 1).sum())
    print(f"[imbalance] scale_pos_weight = {pos_weight:.1f}")

    jobs = [(k, False) for k in args.models]
    if args.smote:
        jobs += [(k, True) for k in args.models if k in ("lr", "xgb")]

    rows, best = [], None
    for kind, smote in jobs:
        label = NAMES[kind] + ("+SMOTE" if smote else "")
        print(f"\n[fit] {label} ...", flush=True)
        start = time.time()
        model = fit_model(kind, X["train"], y["train"], X["val"], y["val"], pos_weight, smote)
        seconds = time.time() - start
        # SMOTE pipelines were fitted on plain arrays, so pass arrays to them.
        inputs = {s: (X[s].to_numpy() if smote else X[s]) for s in ("val", "test")}
        prob = {s: model.predict_proba(v)[:, 1] for s, v in inputs.items()}
        threshold = pick_threshold(y["val"], prob["val"], args.threshold_strategy,
                                   args.min_precision)
        val, test = (evaluate(y[s], prob[s], threshold) for s in ("val", "test"))
        for split, m in (("val", val), ("test", test)):
            print(f"  {split:4s} PR-AUC={m['pr_auc']:.4f} ROC-AUC={m['roc_auc']:.4f} "
                  f"P={m['precision']:.4f} R={m['recall']:.4f} F1={m['f1']:.4f}")
        c = test["confusion_matrix"]
        print(f"  test confusion: TN={c['tn']:,} FP={c['fp']:,} FN={c['fn']:,} TP={c['tp']:,}")
        print(f"  threshold={threshold:.6f}  fit time={seconds:.0f}s")
        row = {"model": label, "val_pr_auc": val["pr_auc"], "threshold": threshold,
               **{f"test_{k}": v for k, v in test.items() if k != "confusion_matrix"},
               **{f"test_{k}": v for k, v in c.items()}, "fit_seconds": round(seconds, 1)}
        rows.append(row)
        # The winner is chosen on VALIDATION PR-AUC. Test results never drive a choice.
        if best is None or val["pr_auc"] > best["val"]["pr_auc"]:
            best = {"model": model, "kind": kind, "smote": smote, "label": label,
                    "threshold": threshold, "val": val, "test": test, "prob": prob}
        del model
        gc.collect()

    table = pd.DataFrame(rows).sort_values("val_pr_auc", ascending=False)
    table["selected"] = table["model"] == best["label"]
    table.to_csv(config.REPORTS_DIR / f"{name}_model_comparison.csv", index=False)

    review = review_threshold(y["val"], best["prob"]["val"], best["threshold"])
    bundle = {"model": best["model"], "kind": best["kind"], "smote": best["smote"],
              "model_name": best["label"], "dataset": dataset, "name": name,
              "feature_names": prep.feature_names,
              "block_threshold": best["threshold"], "review_threshold": review}
    joblib.dump(bundle, config.MODELS_DIR / f"{name}_model.joblib", compress=3)
    joblib.dump(prep, config.MODELS_DIR / f"{name}_preprocessor.joblib", compress=3)
    metrics = {"dataset": name, "best_model": best["label"], "seed": config.SEED,
               "selection_rule": "highest validation PR-AUC",
               "threshold_strategy": args.threshold_strategy,
               "min_precision": args.min_precision,
               "threshold": best["threshold"], "review_threshold": review,
               "splits": summary, "validation": best["val"], "test": best["test"]}
    path = config.REPORTS_DIR / f"{name}_metrics.json"
    path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    plot_pr(name, best["label"], [(s, y[s], best["prob"][s]) for s in ("val", "test")],
            best["test"])

    print("\n" + "=" * 78 + f"\nMODEL COMPARISON ({name}), sorted by validation PR-AUC")
    columns = ["model", "val_pr_auc", "test_pr_auc", "test_roc_auc",
               "test_precision", "test_recall", "test_f1", "selected"]
    print(table[columns].to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(f"\nSelected: {best['label']} | BLOCK >= {best['threshold']:.4f} "
          f"| REVIEW >= {review:.4f}")
    print(f"Saved model, preprocessor and reports for '{name}'.")


if __name__ == "__main__":
    run("ulb", parse_args("Train ULB fraud models"))
