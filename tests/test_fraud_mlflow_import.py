"""Tests for scripts/log_fraud_reports_to_mlflow.py (skipped where mlflow is not installed, e.g. CI)."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("mlflow")
ROOT = Path(__file__).resolve().parents[1]

HEADER = "model,val_pr_auc,test_pr_auc,test_roc_auc,test_precision,test_recall,test_f1,selected\n"


def load_script():
    spec = importlib.util.spec_from_file_location("log_fraud", ROOT / "scripts" / "log_fraud_reports_to_mlflow.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_reports(tmp_path):
    rep = tmp_path / "reports"
    rep.mkdir()
    (rep / "paysim_model_comparison.csv").write_text(
        HEADER + "RandomForest,0.91,0.88,0.99,0.80,0.85,0.82,True\nXGBoost,0.90,0.86,0.99,0.78,0.84,0.81,False\n",
        encoding="utf-8")
    (rep / "category_model_comparison.csv").write_text("model,accuracy\nSGD,0.9\n", encoding="utf-8")
    return rep


def test_import_logs_one_run_per_model_and_is_idempotent(tmp_path, capsys):
    mod = load_script()
    rep, db = make_reports(tmp_path), tmp_path / "m.db"
    args = ["--reports", str(rep), "--db", str(db)]
    assert mod.main(args) == 0
    out = capsys.readouterr().out
    assert "added 2 runs" in out and "skipped 1 non-fraud" in out

    import mlflow
    from mlflow import MlflowClient
    mlflow.set_tracking_uri(f"sqlite:///{db.resolve().as_posix()}")
    client = MlflowClient()
    exp = client.get_experiment_by_name("fraud-models")
    runs = client.search_runs([exp.experiment_id])
    assert {r.info.run_name for r in runs} == {"paysim/RandomForest", "paysim/XGBoost"}
    rf = next(r for r in runs if r.info.run_name == "paysim/RandomForest")
    assert rf.data.metrics["test_pr_auc"] == 0.88 and rf.data.metrics["test_recall"] == 0.85
    assert rf.data.params["selected"] == "True" and rf.data.params["dataset"] == "paysim"
    assert rf.data.tags["imported_from_saved_report"] == "true"

    assert mod.main(args) == 0                      # second run adds nothing
    assert len(client.search_runs([exp.experiment_id])) == 2


def test_missing_reports_folder_is_a_clean_error(tmp_path, capsys):
    mod = load_script()
    assert mod.main(["--reports", str(tmp_path / "nope"), "--db", str(tmp_path / "x.db")]) == 1
    assert "No *_model_comparison.csv" in capsys.readouterr().out
