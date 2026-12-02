"""Log the fraud-model results you ALREADY have (reports\\*_model_comparison.csv) into MLflow, without retraining.

Each row of a comparison CSV (one model on one dataset: val/test PR-AUC, ROC-AUC, precision, recall, F1, selected)
becomes one MLflow run, so the models can be compared side by side in the MLflow UI. The runs are tagged
`imported_from_saved_report` so nobody mistakes them for a fresh training run. Re-running adds only new rows.

It does not touch the training code (Phase 1), the models, or the /predict-fraud service.

Run from the project root (venv active):
    python scripts\\log_fraud_reports_to_mlflow.py
    mlflow ui --backend-store-uri sqlite:///mlflow.db        then open http://127.0.0.1:5000
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

REQUIRED = {"model", "test_pr_auc"}


def read_comparison(path: Path):
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header = set(reader.fieldnames or [])
        if not REQUIRED <= header:
            return None
        return list(reader)


def split_row(row: dict):
    metrics, params = {}, {}
    for key, raw in row.items():
        if key == "model" or raw is None or raw == "":
            continue
        try:
            metrics[key] = float(raw)
        except ValueError:
            params[key] = str(raw)
    return metrics, params


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--reports", default="reports")
    ap.add_argument("--db", default="mlflow.db", help="SQLite file used as the MLflow store")
    ap.add_argument("--experiment", default="fraud-models")
    a = ap.parse_args(argv)

    try:
        import mlflow
        from mlflow import MlflowClient
    except ImportError:
        print("mlflow is not installed in this environment: pip install mlflow")
        return 1

    reports = Path(a.reports)
    files = sorted(reports.glob("*_model_comparison.csv"))
    if not files:
        print(f"No *_model_comparison.csv files found in {reports.resolve()}")
        return 1

    uri = f"sqlite:///{Path(a.db).resolve().as_posix()}"
    mlflow.set_tracking_uri(uri)
    client = MlflowClient()
    exp = client.get_experiment_by_name(a.experiment)
    exp_id = exp.experiment_id if exp else client.create_experiment(a.experiment)

    added = skipped_runs = skipped_files = 0
    for f in files:
        rows = read_comparison(f)
        if rows is None:
            print(f"skipped {f.name}: not a fraud comparison table (needs columns {sorted(REQUIRED)})")
            skipped_files += 1
            continue
        dataset = f.name[: -len("_model_comparison.csv")]
        for row in rows:
            model = row["model"]
            key = f"{dataset}|{model}"
            if client.search_runs([exp_id], filter_string=f"tags.import_key = '{key}'", max_results=1):
                skipped_runs += 1
                continue
            metrics, params = split_row(row)
            run = client.create_run(exp_id, run_name=f"{dataset}/{model}", tags={
                "import_key": key, "imported_from_saved_report": "true", "source_file": f.name,
                "note": "metrics copied from a saved report, not a fresh training run"})
            client.log_param(run.info.run_id, "dataset", dataset)
            client.log_param(run.info.run_id, "model", model)
            for k, v in params.items():
                client.log_param(run.info.run_id, k, v)
            for k, v in metrics.items():
                client.log_metric(run.info.run_id, k, v)
            client.set_terminated(run.info.run_id, "FINISHED")
            added += 1
    print(f"MLflow store: {uri}\nadded {added} runs, skipped {skipped_runs} already imported, "
          f"skipped {skipped_files} non-fraud tables")
    print("View them:  mlflow ui --backend-store-uri sqlite:///mlflow.db   then open http://127.0.0.1:5000")
    return 0


if __name__ == "__main__":
    sys.exit(main())
