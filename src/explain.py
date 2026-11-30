"""SHAP explanations for the saved best model of each dataset.

Usage: python src\\explain.py [--datasets ulb paysim ieee] [--rows 2000]

contributions() is also used by the API for per-transaction reasons. XGBoost and
LightGBM compute exact TreeSHAP natively; for Logistic Regression coef * scaled value
is the linear SHAP value (feature independence, training mean as baseline). Random
Forest uses shap.TreeExplainer. Units: log-odds, except Random Forest (probability).
Explanations describe the model, not the real-world cause of fraud.
"""
import argparse

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import config
from data_loader import LOADERS, time_split

_RF_EXPLAINERS = {}


def contributions(bundle, X):
    """SHAP values, shape (rows, features). X is the Preprocessor's output."""
    model, kind = bundle["model"], bundle["kind"]
    if hasattr(model, "named_steps"):
        estimator = model.named_steps["clf"]
        data = X.to_numpy() if bundle["smote"] else X
        Z = np.asarray(model[:-1].transform(data))
    else:
        estimator, Z = model, X
    if kind == "lr":
        return Z * estimator.coef_[0]
    if kind == "xgb":
        from xgboost import DMatrix
        booster = estimator.get_booster()
        # Use the same trees as predict_proba (up to the early-stopping best round).
        best = getattr(estimator, "best_iteration", None)
        rounds = (0, best + 1) if best is not None else (0, 0)
        values = booster.predict(DMatrix(Z), pred_contribs=True, iteration_range=rounds)
        return values[:, :-1]  # last column is the base value
    if kind == "lgbm":
        return np.asarray(estimator.predict(Z, pred_contrib=True))[:, :-1]
    import shap
    key = id(estimator)
    if key not in _RF_EXPLAINERS:
        _RF_EXPLAINERS[key] = shap.TreeExplainer(estimator)
    values = _RF_EXPLAINERS[key].shap_values(Z, check_additivity=False)
    if isinstance(values, list):  # older shap: one array per class
        return values[1]
    return values[:, :, 1] if values.ndim == 3 else values


def explain_dataset(name, max_rows):
    model_path = config.MODELS_DIR / f"{name}_model.joblib"
    if not model_path.exists():
        print(f"[skip] {name}: {model_path.name} not found (train it first)")
        return
    bundle = joblib.load(model_path)
    prep = joblib.load(config.MODELS_DIR / f"{name}_preprocessor.joblib")
    dataset = bundle["dataset"]
    df = LOADERS[dataset]()
    _, _, test = time_split(df, config.DATASETS[dataset]["time"])
    # If you trained with --sample-every, these rows still come from the late time window.
    rng = np.random.default_rng(config.SEED)
    labels = df[config.DATASETS[dataset]["label"]].to_numpy()[test]
    fraud, legit = test[labels == 1], test[labels == 0]
    limit = min(max_rows, 200) if bundle["kind"] == "rf" else max_rows
    # Fraud is over-sampled (up to half) so the plots show what drives fraud scores.
    n_fraud = min(len(fraud), limit // 2)
    chosen = np.concatenate([rng.choice(fraud, n_fraud, replace=False),
                             rng.choice(legit, min(len(legit), limit - n_fraud), replace=False)])
    X = prep.transform(df.iloc[chosen])
    print(f"[explain] {name}: {bundle['model_name']} on {len(X)} test rows ({n_fraud} fraud)")
    values = np.asarray(contributions(bundle, X))

    importance = np.abs(values).mean(axis=0)
    top = np.argsort(importance)[::-1][:20]
    for i in top[:10]:
        print(f"    {prep.feature_names[i]:<22s} mean|SHAP| = {importance[i]:.4f}")
    fig, ax = plt.subplots(figsize=(8, 7))
    ax.barh([prep.feature_names[i] for i in top][::-1], importance[top][::-1])
    ax.set(xlabel="mean |SHAP value|", title=f"{name}: {bundle['model_name']}")
    fig.tight_layout()
    fig.savefig(config.REPORTS_DIR / f"{name}_shap_bar.png", dpi=150)
    plt.close(fig)
    try:
        import shap
    except ImportError:
        print("    shap is not installed: saved the bar plot only (no beeswarm)")
        return
    shap.summary_plot(values, X, max_display=20, show=False)
    plt.title(f"{name}: {bundle['model_name']}")
    plt.tight_layout()
    plt.savefig(config.REPORTS_DIR / f"{name}_shap_summary.png", dpi=150)
    plt.close("all")


def main():
    parser = argparse.ArgumentParser(description="SHAP plots for the best models")
    parser.add_argument("--datasets", nargs="+", default=list(config.DATASETS),
                        help="saved model names, e.g. ulb paysim paysim_nobalance ieee")
    parser.add_argument("--rows", type=int, default=2000)
    args = parser.parse_args()
    config.ensure_dirs()
    for name in args.datasets:
        explain_dataset(name, args.rows)
    print(f"Plots are in {config.REPORTS_DIR}")


if __name__ == "__main__":
    main()
