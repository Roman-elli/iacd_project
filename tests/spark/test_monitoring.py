"""Partes do job Spark de métricas que não precisam do Spark (spark/jobs/monitoring.py)."""

import math

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import roc_auc_score

import monitoring as mon

REFERENCE = {"recall": 0.57, "precision": 0.32, "roc_auc": 0.73}


# --- ROC-AUC ---


def test_roc_auc_igual_ao_do_sklearn():
    rng = np.random.default_rng(0)
    y = rng.integers(0, 2, 500).astype(bool)
    scores = np.round(rng.random(500) * 0.5 + y * 0.3, 2)  # arredondado: há empates
    assert mon.roc_auc(y, scores) == pytest.approx(roc_auc_score(y, scores))


def test_roc_auc_sem_as_duas_classes_e_none():
    assert mon.roc_auc([True, True], [0.2, 0.9]) is None
    assert mon.roc_auc([], []) is None


# --- PSI ---


def test_psi_zero_com_a_mesma_distribuicao():
    assert mon.psi({"a": 10, "b": 30}, {"a": 100, "b": 300}) == pytest.approx(0)


def test_psi_conta_categorias_que_so_existem_de_um_lado():
    assert mon.psi({"a": 50, "b": 50}, {"a": 50, "b": 40, "c": 10}) > mon.PSI_MODERATE


def test_psi_sem_dados_e_nan():
    assert math.isnan(mon.psi({}, {"a": 1}))


@pytest.mark.parametrize(
    "value, status",
    [(0.0, "estável"), (0.15, "moderado"), (0.2, "drift"), (float("nan"), "sem dados"), (None, "sem dados")],
)
def test_estado_do_drift(value, status):
    assert mon.drift_status(value) == status


# --- Veredicto (ok ou degradado) ---


@pytest.mark.parametrize(
    "n, recall, auc, status",
    [
        (500, 0.56, 0.72, "ok"),
        (500, 0.51, 0.72, "degradado"),  # recall caiu mais de 0,05
        (500, 0.56, 0.67, "degradado"),  # ROC-AUC caiu mais de 0,05
        (500, 0.56, None, "ok"),  # ROC-AUC impossível (uma só classe): decide o recall
        (50, 0.10, 0.50, "poucos dados"),
    ],
)
def test_veredicto_da_degradacao(n, recall, auc, status):
    assert mon.degradation_status(n, recall, auc, REFERENCE, min_labeled=200, tolerance=0.05) == status


def test_sem_referencia_para_outro_modelo():
    assert mon.degradation_status(500, 0.1, 0.5, None, min_labeled=200, tolerance=0.05) == "sem referência"


# --- modelo ---


def batch_input(n=5):
    return pd.DataFrame(
        {
            "appointment_id": np.arange(1, n + 1),
            "gender": ["F", "M"] * (n // 2) + ["F"] * (n % 2),
            "age": np.linspace(5, 80, n).astype(int),
            "scholarship": False,
            "hipertension": True,
            "diabetes": False,
            "alcoholism": False,
            "handcap": 0,
            "sms_received": True,
            "scheduled_at": pd.Timestamp("2026-12-14 10:00"),
            "appointment_day": pd.Timestamp("2026-12-20").date(),
            "past_appointments": [0, 1, 2, 3, 4][:n] + [0] * max(0, n - 5),
            "past_noshows": [0, 0, 1, 1, 4][:n] + [0] * max(0, n - 5),
            "neighbourhood_risk": 0.2,
        }
    )


def test_pontua_como_o_backend(trained_artifacts):
    from core.ml_engine import MLEngine
    from noshow_shared.features import build_features

    models_dir, _ = trained_artifacts
    pdf = batch_input()
    scored = mon.score_batch(models_dir, pdf)
    assert list(scored["appointment_id"]) == [1, 2, 3, 4, 5]

    MLEngine._instance = None
    engine = MLEngine(str(models_dir))
    try:
        for row, probability in zip(pdf.itertuples(), scored["probability"], strict=True):
            features = build_features(
                patient=dict(
                    gender=row.gender,
                    age=row.age,
                    scholarship=row.scholarship,
                    hipertension=row.hipertension,
                    diabetes=row.diabetes,
                    alcoholism=row.alcoholism,
                    handcap=row.handcap,
                ),
                appointment_day=row.appointment_day,
                sms_received=row.sms_received,
                scheduled_at=row.scheduled_at.tz_localize("UTC").to_pydatetime(),
                past_no_shows=[True] * row.past_noshows + [False] * (row.past_appointments - row.past_noshows),
                neighbourhood_risk=row.neighbourhood_risk,
            )
            assert probability == pytest.approx(engine.predict(features))
    finally:
        MLEngine._instance = None


def test_lote_vazio(trained_artifacts):
    models_dir, _ = trained_artifacts
    assert mon.score_batch(models_dir, batch_input().iloc[:0]).empty


def test_modelo_carregado_uma_vez_por_processo(trained_artifacts):
    models_dir, _ = trained_artifacts
    assert mon.load_model(models_dir) is mon.load_model(models_dir)
    model = mon.load_model(models_dir)
    assert model.name.startswith("LightGBM") and model.threshold == 0.42
    assert model.reference["roc_auc"] == 0.73
