"""Partes do job de métricas que não precisam do Spark: carregar o modelo, pontuar um lote, ROC-AUC, PSI e
o veredicto da NFR-05. Ficam aqui para se poderem testar sem Java.
"""
import json
import math
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from noshow_shared.features import BATCH_INPUT_COLUMNS, build_features_batch

# PSI (population stability index): abaixo de 0,1 a distribuição não mudou; acima de 0,2 mudou muito
PSI_MODERATE = 0.1
PSI_HIGH = 0.2
_PSI_EPSILON = 1e-4   # proporção mínima de cada categoria, para o logaritmo não rebentar com categorias vazias

_models: dict = {}


class Model:
    def __init__(self, models_dir):
        path = Path(models_dir)
        self.pipeline = joblib.load(path / "model.pkl")
        self.meta = json.loads((path / "model_meta.json").read_text(encoding="utf-8"))
        self.neighbourhood_risk = json.loads((path / "neighbourhood_risk.json").read_text(encoding="utf-8"))

    @property
    def name(self) -> str:
        return self.meta["model_name"]

    @property
    def threshold(self) -> float:
        return self.meta["threshold"]

    @property
    def reference(self) -> dict:
        """Métricas do modelo no conjunto de teste do treino: a referência para detetar degradação."""
        m = self.meta.get("metrics", {})
        return {"recall": m.get("test_recall"), "precision": m.get("test_precision"), "roc_auc": m.get("test_roc_auc")}

    def predict(self, pdf: pd.DataFrame) -> np.ndarray:
        """Probabilidade de falta de cada linha (colunas de BATCH_INPUT_COLUMNS)."""
        if pdf.empty:
            return np.array([], dtype="float64")
        features = build_features_batch(pdf[BATCH_INPUT_COLUMNS])
        return self.pipeline.predict_proba(features[self.meta["feature_columns"]])[:, 1]


def load_model(models_dir) -> Model:
    """Uma vez por processo: cada worker Python do Spark carrega o modelo só na primeira partição."""
    key = str(models_dir)
    if key not in _models:
        _models[key] = Model(models_dir)
    return _models[key]


def score_batch(models_dir, pdf: pd.DataFrame) -> pd.DataFrame:
    """Para o mapInPandas: recebe appointment_id + BATCH_INPUT_COLUMNS, devolve appointment_id + probability."""
    return pd.DataFrame({"appointment_id": pdf["appointment_id"].to_numpy(),
                         "probability": load_model(models_dir).predict(pdf)})


def roc_auc(y_true, scores) -> float | None:
    """ROC-AUC (Mann-Whitney, empates contam metade). None se só houver uma classe."""
    y = np.asarray(y_true, dtype=bool)
    s = np.asarray(scores, dtype="float64")
    positives, negatives = y.sum(), (~y).sum()
    if positives == 0 or negatives == 0:
        return None
    ranks = pd.Series(s).rank(method="average").to_numpy()
    return float((ranks[y].sum() - positives * (positives + 1) / 2) / (positives * negatives))


def psi(reference: dict, current: dict) -> float:
    """PSI entre duas contagens por categoria ({categoria: n}). Categorias que só existem num lado também contam."""
    ref_total, cur_total = sum(reference.values()), sum(current.values())
    if not ref_total or not cur_total:
        return float("nan")
    value = 0.0
    for category in set(reference) | set(current):
        r = max(reference.get(category, 0) / ref_total, _PSI_EPSILON)
        c = max(current.get(category, 0) / cur_total, _PSI_EPSILON)
        value += (c - r) * math.log(c / r)
    return value


def drift_status(value: float) -> str:
    if value is None or math.isnan(value):
        return "sem dados"
    if value >= PSI_HIGH:
        return "drift"
    if value >= PSI_MODERATE:
        return "moderado"
    return "estável"


def degradation_status(n: int, recall: float | None, roc_auc_value: float | None, reference: dict | None, *,
                       min_labeled: int, tolerance: float) -> str:
    """NFR-05: o modelo está degradado se o recall ou o ROC-AUC caírem mais do que `tolerance` face ao teste."""
    if not reference or reference.get("recall") is None:
        return "sem referência"   # previsões de um modelo que já não é o atual
    if n < min_labeled:
        return "poucos dados"
    worse = [(value, reference.get(name)) for name, value in (("recall", recall), ("roc_auc", roc_auc_value))]
    if any(v is not None and ref is not None and v < ref - tolerance for v, ref in worse):
        return "degradado"
    return "ok"
