"""Registo das experiências no MLflow (parâmetros, métricas, artefactos e registry do modelo).

O treino só depende de NullTracker / MlflowTracker, por isso corre igual com ou sem MLflow.
"""

import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import joblib

import src.config as cfg

# Ficheiros que o backend precisa (ver train.save_artifacts); ficam juntos numa só pasta do run
API_ARTIFACTS = ("model.pkl", "model_meta.json", "neighbourhood_risk.json")
API_ARTIFACTS_DIR = "api_artifacts"


class NullTracker:
    """Não regista nada (--no-mlflow e testes)."""

    @contextmanager
    def run(self, run_name, params=None):
        yield

    def log_candidate(self, model_name, params, metrics, files=()):
        pass

    def load_production(self):
        return None

    def log_decision(self, decision, production=None):
        pass

    def log_export(self, meta, models_dir, promote):
        return None


def _git_commit():
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=cfg.PROJECT_ROOT, timeout=5
        )
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _loggable(params):
    """O MLflow guarda parâmetros como texto (máx. 500 caracteres); ignora valores que não são simples."""
    return {k: v for k, v in params.items() if isinstance(v, (str, int, float, bool)) or v is None}


class MlflowTracker:
    def __init__(self, tracking_uri=None, experiment=cfg.MLFLOW_EXPERIMENT, registered_model=cfg.MLFLOW_MODEL_NAME):
        import mlflow

        self.mlflow = mlflow
        self.registered_model = registered_model
        self.tracking_uri = tracking_uri or os.environ.get("MLFLOW_TRACKING_URI") or self._local_uri()
        mlflow.set_tracking_uri(self.tracking_uri)
        self._set_experiment(experiment)
        self.run_id = None

    @staticmethod
    def _local_uri():
        """Sem servidor configurado, guarda tudo em mlops/results (que não vai para o git)."""
        cfg.RESULTS_PATH.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{cfg.RESULTS_PATH / 'mlflow.db'}"

    def _set_experiment(self, name):
        # Num servidor, quem decide onde ficam os artefactos é ele; numa BD local, escolhemos a pasta
        if self.mlflow.get_experiment_by_name(name) is None and not self.tracking_uri.startswith("http"):
            self.mlflow.create_experiment(name, artifact_location=(cfg.RESULTS_PATH / "mlartifacts").as_uri())
        self.mlflow.set_experiment(name)

    @contextmanager
    def run(self, run_name, params=None):
        with self.mlflow.start_run(run_name=run_name) as run:
            self.run_id = run.info.run_id
            self.mlflow.set_tags({"git_commit": _git_commit() or "desconhecido"})
            self.mlflow.log_params(_loggable(params or {}))
            yield

    def log_candidate(self, model_name, params, metrics, files=()):
        """Um run filho por modelo candidato: hiperparâmetros, métricas (walk-forward e teste) e gráficos."""
        with self.mlflow.start_run(run_name=model_name, nested=True):
            self.mlflow.log_params(_loggable(params))
            self.mlflow.log_metrics({k: float(v) for k, v in metrics.items()})
            for path in files:
                self.mlflow.log_artifact(str(path), artifact_path="confusion_matrix")

    def _production_version(self):
        """
        Número da versão em produção, ou None se ainda não houver. Qualquer outro erro (servidor em baixo, por
        exemplo) é lançado: tratá-lo como "não há modelo" promovia o novo sem comparação.
        """
        try:
            registered = self.mlflow.MlflowClient().get_registered_model(self.registered_model)
        except self.mlflow.exceptions.MlflowException as e:
            if e.error_code == "RESOURCE_DOES_NOT_EXIST":
                return None
            raise
        version = registered.aliases.get("production")
        return None if version is None else str(version)

    def load_production(self):
        """(versão, modelo) em produção, ou None. O modelo é só o classificador, sem o pré-processador."""
        version = self._production_version()
        if version is None:
            return None
        with tempfile.TemporaryDirectory() as tmp:
            path = self.mlflow.artifacts.download_artifacts(
                artifact_uri=f"models:/{self.registered_model}/{version}", dst_path=tmp
            )
            pipeline = joblib.load(Path(path) / "model.pkl")
        return version, pipeline.named_steps["model"]

    def log_decision(self, decision, production=None):
        """No run do treino: a decisão, o motivo e as métricas do modelo em produção (versão, métricas)."""
        self.mlflow.set_tags(
            {"promotion": "promovido" if decision.promoted else "rejeitado", "promotion_reason": decision.reason}
        )
        if production is not None:
            version, metrics = production
            self.mlflow.set_tag("compared_with_version", version)
            self.mlflow.log_metrics({f"production_{k}": float(v) for k, v in metrics.items()})

    def log_export(self, meta, models_dir, promote):
        """
        Guarda os artefactos da API no run e regista uma nova versão no registry.
        A versão fica com o alias 'candidate'; com promote (ou se ainda não houver nenhuma) fica também 'production'.
        """
        mlflow = self.mlflow
        mlflow.log_metrics({f"export_{k}": v for k, v in meta["metrics"].items()})
        mlflow.log_metric("export_threshold", meta["threshold"])
        mlflow.set_tags({"exported_model": meta["model_name"], "sklearn_version": meta["sklearn_version"]})
        for name in API_ARTIFACTS:
            mlflow.log_artifact(str(Path(models_dir) / name), artifact_path=API_ARTIFACTS_DIR)

        client = mlflow.MlflowClient()
        source = f"{mlflow.get_artifact_uri()}/{API_ARTIFACTS_DIR}"
        try:
            client.create_registered_model(self.registered_model)
        except mlflow.exceptions.MlflowException:
            pass  # já existe
        version = client.create_model_version(
            self.registered_model, source=source, run_id=self.run_id, tags={"model_name": meta["model_name"]}
        )
        client.set_registered_model_alias(self.registered_model, "candidate", version.version)

        if promote or self._production_version() is None:
            client.set_registered_model_alias(self.registered_model, "production", version.version)
            return {"version": str(version.version), "alias": "production"}
        return {"version": str(version.version), "alias": "candidate"}
