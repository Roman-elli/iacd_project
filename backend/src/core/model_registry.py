"""Descarrega do MLflow Model Registry os artefactos que o MLEngine carrega (model.pkl e metadados)."""

import tempfile


def download_model(tracking_uri: str, name: str, alias: str) -> tuple[str, str]:
    """
    Devolve a pasta local com os artefactos da versão do modelo `name` que tem o alias `alias`
    (ver mlops/src/tracking.py, que os regista) e o número dessa versão (aparece no /health).
    Falha se o servidor não responder ou o alias não existir.
    """
    import mlflow  # só é preciso quando se usa o registry

    mlflow.set_tracking_uri(tracking_uri)
    # Resolve o alias primeiro e descarrega essa versão: se o alias mudar entretanto, a versão indicada continua certa
    version = mlflow.MlflowClient().get_model_version_by_alias(name, alias).version
    path = mlflow.artifacts.download_artifacts(
        artifact_uri=f"models:/{name}/{version}",
        dst_path=tempfile.mkdtemp(prefix="model-"),
    )
    print(f"[*] Modelo '{name}@{alias}' (versão {version}) descarregado do MLflow ({tracking_uri}) para {path}")
    return path, str(version)
