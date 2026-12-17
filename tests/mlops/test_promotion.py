"""Promoção controlada: a regra (promotion.py) e o treino com --promote-if-better, com dados sintéticos."""

import json

import pytest

from support.helpers import make_raw_appointments


def metrics(roc_auc, recall=0.60):
    return {"test_roc_auc": roc_auc, "test_recall": recall}


@pytest.mark.parametrize(
    "candidate, production, promoted",
    [
        (metrics(0.740), metrics(0.730), True),
        (metrics(0.735), metrics(0.730), True),  # exatamente o ganho mínimo
        (metrics(0.734), metrics(0.730), False),  # melhor, mas menos do que o mínimo
        (metrics(0.730), metrics(0.730), False),
        (metrics(0.700), metrics(0.730), False),
        (metrics(0.740, recall=0.55), metrics(0.730, recall=0.60), True),  # exatamente a queda máxima
        (metrics(0.740, recall=0.54), metrics(0.730, recall=0.60), False),
        (metrics(float("nan")), metrics(0.730), False),
        (metrics(0.600), None, True),  # ainda não há produção
    ],
)
def test_regra_de_promocao(mlops, candidate, production, promoted):
    from src.promotion import decide_promotion

    decision = decide_promotion(candidate, production, min_gain=0.005, max_recall_drop=0.05)
    assert decision.promoted is promoted
    assert decision.reason


@pytest.fixture
def training(mlops, tmp_path, monkeypatch):
    """run(**kwargs) treina com dados sintéticos e um MLflow local; tudo em pastas temporárias."""
    pytest.importorskip("mlflow")
    import src.config as cfg
    import src.run_training as module
    from src.tracking import MlflowTracker

    monkeypatch.setattr(cfg, "RESULTS_PATH", tmp_path / "results")
    monkeypatch.setattr(cfg, "MATRICES_PATH", tmp_path / "results" / "confusion_matrices")
    df = module.data_transform.transform_data(make_raw_appointments(n_rows=1500, n_patients=300))
    tracker = MlflowTracker(tracking_uri=f"sqlite:///{tmp_path / 'mlflow.db'}")

    def run(**kwargs):
        options = {"model_names": ["LogisticRegression"], "n_trials": 1, "export_model": "auto", "tracker": tracker}
        return module.run_experiment(df, output_dir=tmp_path / "models", **(options | kwargs))

    run.tracker, run.models_dir = tracker, tmp_path / "models"
    return run


def snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_primeiro_promovido_e_o_repetido_rejeitado_sem_tocar_no_volume(training):
    first = training(promote_if_better=True)
    assert first.promotion.promoted and first.registry == {"version": "1", "alias": "production"}
    before = snapshot(training.models_dir)
    assert set(before) == {"model.pkl", "model_meta.json", "neighbourhood_risk.json"}  # sem .tmp esquecidos

    second = training(promote_if_better=True)  # os mesmos dados: ganho 0
    assert not second.promotion.promoted and second.registry == {"version": "2", "alias": "candidate"}
    assert "+0.0000" in second.promotion.reason  # o modelo em produção é avaliado nas mesmas condições
    assert snapshot(training.models_dir) == before
    assert training.tracker.load_production()[0] == "1"

    runs = training.tracker.mlflow.search_runs(filter_string="tags.promotion = 'rejeitado'")
    assert len(runs) == 1
    assert runs.loc[0, "tags.compared_with_version"] == "1"
    assert runs.loc[0, "metrics.production_test_roc_auc"] == pytest.approx(
        second.results.loc[0, "test_roc_auc"], abs=1e-6
    )


def test_modelo_melhor_e_promovido_e_vai_para_o_volume(training):
    training(promote=True)
    result = training(promote_if_better=True, min_gain=-1.0)  # qualquer ganho serve: força o caminho da promoção
    assert result.promotion.promoted and result.registry == {"version": "2", "alias": "production"}
    assert json.loads((training.models_dir / "model_meta.json").read_text(encoding="utf-8")) == result.meta


def test_mlflow_em_baixo_falha_em_vez_de_promover(training, monkeypatch):
    from mlflow.exceptions import MlflowException

    def down(*args, **kwargs):
        raise MlflowException("ligação recusada")

    monkeypatch.setattr(training.tracker.mlflow.MlflowClient, "get_registered_model", down)
    with pytest.raises(MlflowException, match="ligação recusada"):
        training(promote_if_better=True)
    assert not training.models_dir.exists()


def test_opcoes_incompativeis(training, capsys):
    from src.run_training import parse_args

    for argv in (["--promote", "--promote-if-better"], ["--no-mlflow", "--promote-if-better"]):
        with pytest.raises(SystemExit):
            parse_args(argv)
    with pytest.raises(ValueError, match="precisa do MLflow"):
        training(promote_if_better=True, tracker=None)
