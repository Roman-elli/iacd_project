"""Registo das experiências no MLflow (parâmetros, métricas, artefactos e registry do modelo).

O treino só depende de NullTracker / MlflowTracker, por isso corre igual com ou sem MLflow.
"""
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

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

    def log_export(self, meta, models_dir, promote):
        return None


def _git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                             cwd=cfg.PROJECT_ROOT, timeout=5)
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
        version = client.create_model_version(self.registered_model, source=source, run_id=self.run_id,
                                              tags={"model_name": meta["model_name"]})
        client.set_registered_model_alias(self.registered_model, "candidate", version.version)

        has_production = True
        try:
            client.get_model_version_by_alias(self.registered_model, "production")
        except mlflow.exceptions.MlflowException:
            has_production = False
        if promote or not has_production:
            client.set_registered_model_alias(self.registered_model, "production", version.version)
            return {"version": str(version.version), "alias": "production"}
        return {"version": str(version.version), "alias": "candidate"}
