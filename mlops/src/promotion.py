"""Promoção controlada (R-09): o modelo novo só substitui o que está em produção se for melhor."""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import src.config as cfg


@dataclass(frozen=True)
class PromotionDecision:
    promoted: bool
    reason: str


def decide_promotion(
    candidate, production, min_gain=cfg.PROMOTION_MIN_GAIN, max_recall_drop=cfg.PROMOTION_MAX_RECALL_DROP
):
    """
    Compara as métricas de teste (test_roc_auc e test_recall) dos dois modelos, ambos treinados só com os dias de
    treino e avaliados nos mesmos dias. production=None: ainda não há modelo em produção.
    """
    if production is None:
        return PromotionDecision(True, "ainda não há modelo em produção")

    # Arredondado: 0,735 - 0,730 em vírgula flutuante pode dar um pouco menos de 0,005
    gain = round(candidate["test_roc_auc"] - production["test_roc_auc"], 6)
    recall_drop = round(production["test_recall"] - candidate["test_recall"], 6)
    summary = (
        f"ROC-AUC {production['test_roc_auc']:.4f} -> {candidate['test_roc_auc']:.4f} ({gain:+.4f}), "
        f"recall {production['test_recall']:.4f} -> {candidate['test_recall']:.4f}"
    )
    # "not (a >= b)" em vez de "a < b": com uma métrica NaN, não promove
    if not (gain >= min_gain):
        return PromotionDecision(False, f"{summary}: o ROC-AUC não subiu o mínimo de {min_gain}")
    if not (recall_drop <= max_recall_drop):
        return PromotionDecision(False, f"{summary}: o recall caiu mais de {max_recall_drop}")
    return PromotionDecision(True, f"{summary}: melhor do que o modelo em produção")


def install_artifacts(source_dir, output_dir, names):
    """Copia os artefactos para a pasta que a API e o Spark leem, sem nunca lá deixar um ficheiro a meio."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copyfile(Path(source_dir) / name, output_dir / f"{name}.tmp")
    for name in names:
        os.replace(output_dir / f"{name}.tmp", output_dir / name)
