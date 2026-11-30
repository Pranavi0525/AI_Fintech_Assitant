"""Cross-dataset sanity check.

The saved full models CANNOT be applied across these datasets:
  * ULB V1-V28 are anonymised PCA components. IEEE also has columns called V1, V2, ...
    but they are unrelated vendor features: matching names does NOT mean matching meaning.
  * PaySim has simulated balances and transaction types with no ULB/IEEE equivalent.
  * ULB and IEEE do not disclose their clock origin, so hour-of-day cannot be aligned.
Only the transaction amount has a shared meaning. Currencies and scales differ, so
each amount is converted to its percentile within that dataset's own training split
(this uses unlabelled target-training amounts). A small one-feature model is then
trained on a source and scored on each target's latest-in-time test split.
This measures how much amount alone transfers. It is NOT evidence of generalisation.

Usage: python src\\evaluate_cross.py
"""
import gc
import json

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.tree import DecisionTreeClassifier

import config
from data_loader import LOADERS, time_split


def amount_view(name):
    cfg = config.DATASETS[name]
    df = LOADERS[name]()
    train, _, test = time_split(df, cfg["time"])
    amount = df[cfg["amount"]].to_numpy(dtype="float64")
    label = df[cfg["label"]].to_numpy(dtype="int8")
    reference = np.sort(amount[train])

    def percentile(values):
        return (np.searchsorted(reference, values, side="right") / len(reference)).reshape(-1, 1)

    view = (percentile(amount[train]), label[train], percentile(amount[test]), label[test])
    del df
    gc.collect()
    return view


def main():
    config.ensure_dirs()
    print("=" * 78 + "\nCROSS-DATASET SANITY CHECK\n" + "=" * 78)
    print("Full-feature transfer: NOT POSSIBLE for any pair (feature meanings do not align).")
    print("Running the only defensible alignment: within-dataset amount percentile.\n")
    views, skipped = {}, {}
    for name in config.DATASETS:
        try:
            views[name] = amount_view(name)
        except FileNotFoundError as error:
            skipped[name] = str(error)
            print(f"[skip] {name}: {error}")

    rows = []
    for source, (X_train, y_train, _, _) in views.items():
        model = DecisionTreeClassifier(max_depth=4, min_samples_leaf=500 if len(y_train) > 20000 else 50,
                                       class_weight="balanced", random_state=config.SEED)
        model.fit(X_train, y_train)
        for target, (_, _, X_test, y_test) in views.items():
            prob = model.predict_proba(X_test)[:, 1]
            pr_auc = average_precision_score(y_test, prob)
            rows.append({"train_on": source, "test_on": target,
                         "kind": "in-domain reference" if source == target else "cross-dataset",
                         "features": "amount percentile only",
                         "pr_auc": pr_auc, "chance_pr_auc": y_test.mean(),
                         "lift_over_chance": pr_auc / y_test.mean(),
                         "roc_auc": roc_auc_score(y_test, prob)})
    if not rows:
        print("No datasets available. Nothing evaluated.")
        return
    table = pd.DataFrame(rows)
    print("\n" + table.drop(columns="features").to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print("\nReading it: lift near 1 and ROC-AUC near 0.5 mean no useful transfer; "
          "ROC-AUC below 0.5 means the amount pattern reverses.")
    table.to_csv(config.REPORTS_DIR / "cross_dataset_results.csv", index=False)
    report = {"full_feature_transfer": "not possible: feature schemas cannot be aligned",
              "restricted_check": "transaction amount percentile only", "skipped": skipped,
              "results": rows}
    (config.REPORTS_DIR / "cross_dataset_report.json").write_text(
        json.dumps(report, indent=2, default=float), encoding="utf-8")
    print(f"Saved to {config.REPORTS_DIR}")


if __name__ == "__main__":
    main()
