"""Descarrega do MLflow Model Registry os artefactos que o MLEngine carrega (model.pkl e metadados)."""
import tempfile


def download_model(tracking_uri: str, name: str, alias: str) -> str:
    """
    Devolve a pasta local com os artefactos da versão do modelo `name` que tem o alias `alias`
    (ver mlops/src/tracking.py, que os regista). Falha se o servidor não responder ou o alias não existir.
    """
    import mlflow  # só é preciso quando se usa o registry

    mlflow.set_tracking_uri(tracking_uri)
    path = mlflow.artifacts.download_artifacts(
        artifact_uri=f"models:/{name}@{alias}",
        dst_path=tempfile.mkdtemp(prefix="model-"),
    )
    print(f"[*] Modelo '{name}@{alias}' descarregado do MLflow ({tracking_uri}) para {path}")
    return path
