"""Script de treino (mlops/src/run_training.py) e registo no MLflow, com dados sintéticos."""

import pandas as pd
import pytest

from support.helpers import make_raw_appointments


@pytest.fixture
def run_training(mlops, tmp_path, monkeypatch):
    """O módulo run_training, com as pastas de resultados numa pasta temporária (nunca em mlops/results)."""
    import src.config as cfg
    import src.run_training as module

    monkeypatch.setattr(cfg, "RESULTS_PATH", tmp_path / "results")
    monkeypatch.setattr(cfg, "MATRICES_PATH", tmp_path / "results" / "confusion_matrices")
    return module


def results_table():
    return pd.DataFrame(
        {"Model": ["A", "B", "C"], "cv_roc_auc_mean": [0.70, 0.74, 0.72], "test_roc_auc": [0.90, 0.60, 0.65]}
    )


def test_auto_escolhe_pelo_walk_forward_e_nunca_pelo_teste(run_training):
    assert run_training.select_export_model(results_table(), "auto") == "B"


def test_modelo_pedido_tem_de_ter_sido_treinado(run_training):
    assert run_training.select_export_model(results_table(), "C") == "C"
    with pytest.raises(ValueError, match="não foi treinado"):
        run_training.select_export_model(results_table(), "LightGBM")


def train(run_training, tmp_path, **kwargs):
    df = run_training.data_transform.transform_data(make_raw_appointments(n_rows=1500, n_patients=300))
    return run_training.run_experiment(
        df,
        model_names=["LogisticRegression"],
        n_trials=1,
        export_model="auto",
        output_dir=tmp_path / "models",
        **kwargs,
    )


def test_modelo_a_exportar_fora_dos_treinados_falha_antes_de_treinar(run_training, tmp_path):
    with pytest.raises(ValueError, match="não está entre os que vão ser treinados"):
        run_training.run_experiment(pd.DataFrame(), model_names=["LogisticRegression"], export_model="LightGBM")


def test_run_experiment_grava_os_artefactos_da_api(run_training, tmp_path):
    result = train(run_training, tmp_path)
    assert result.export_model == "LogisticRegression"
    assert {p.name for p in (tmp_path / "models").iterdir()} == {
        "model.pkl",
        "model_meta.json",
        "neighbourhood_risk.json",
    }
    assert result.meta["threshold"] == result.thresholds["LogisticRegression"]
    assert (tmp_path / "results" / "models_evaluation_results.csv").exists()
    assert result.registry is None  # sem tracker não há registry


def test_run_experiment_regista_no_mlflow_e_promove_so_quando_pedido(run_training, tmp_path):
    pytest.importorskip("mlflow")
    from src.tracking import MlflowTracker

    tracker = MlflowTracker(tracking_uri=f"sqlite:///{tmp_path / 'mlflow.db'}")
    client = tracker.mlflow.MlflowClient()
    name = tracker.registered_model

    first = train(run_training, tmp_path, tracker=tracker)
    second = train(run_training, tmp_path, tracker=tracker)
    third = train(run_training, tmp_path, tracker=tracker, promote=True)

    # A primeira versão fica em produção por não haver outra; a segunda só candidata; a terceira foi promovida
    assert first.registry == {"version": "1", "alias": "production"}
    assert second.registry == {"version": "2", "alias": "candidate"}
    assert third.registry == {"version": "3", "alias": "production"}
    assert str(client.get_model_version_by_alias(name, "production").version) == "3"

    # Um run principal e um filho por modelo, por cada treino
    runs = tracker.mlflow.search_runs(experiment_names=[run_training.cfg.MLFLOW_EXPERIMENT])
    assert sorted(runs["tags.mlflow.runName"]) == ["LogisticRegression"] * 3 + ["training"] * 3
