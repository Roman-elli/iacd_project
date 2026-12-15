"""Verificações estáticas de infraestrutura e configuração (Dockerfiles, requirements, artefactos)."""

import json
import re
import subprocess
import sys

import pytest

from support.helpers import PROJECT_ROOT


def pinned_version(requirements: str, package: str) -> str:
    return re.search(rf"^{package}==([\d.]+)$", requirements, re.M).group(1)


@pytest.mark.parametrize(
    "path",
    [
        "backend/Dockerfile",
        "mlops/Dockerfile",
        "infra/mlflow/Dockerfile",
        "infra/docker-compose.yml",
    ],
)
def test_ficheiros_de_infra_nao_estao_vazios(path):
    assert (PROJECT_ROOT / path).read_text().strip()


def test_dockerfile_do_backend_copia_ficheiros_existentes():
    """A imagem do backend é construída a partir da raiz (precisa do shared/), por isso os COPY são relativos à raiz."""
    dockerfile = (PROJECT_ROOT / "backend" / "Dockerfile").read_text()
    sources = re.findall(r"^COPY\s+(\S+)\s+\S+", dockerfile, re.M)
    assert "shared/" in sources
    for src in sources:
        assert (PROJECT_ROOT / src).exists(), f"COPY {src}: não existe na raiz do repositório"
    compose = (PROJECT_ROOT / "infra" / "docker-compose.yml").read_text()
    assert re.search(r"context: \.\.\n\s+dockerfile: backend/Dockerfile", compose)
    ignore = (PROJECT_ROOT / ".dockerignore").read_text().split()
    assert ignore[0] == "*" and {"!shared", "!backend/src", "!backend/requirements.txt"} <= set(ignore)


def test_dockerfile_do_mlops_corre_o_script_de_treino():
    """Também construída a partir da raiz: o config.py importa os intervalos das features do shared/."""
    dockerfile = (PROJECT_ROOT / "mlops" / "Dockerfile").read_text()
    sources = re.findall(r"^COPY\s+(\S+)\s+\S+", dockerfile, re.M)
    assert "shared/" in sources
    for src in sources:
        assert (PROJECT_ROOT / src).exists(), f"COPY {src}: não existe na raiz do repositório"
    module = re.search(r'ENTRYPOINT \["python", "-m", "([\w.]+)"', dockerfile).group(1)
    assert (PROJECT_ROOT / "mlops" / (module.replace(".", "/") + ".py")).exists()
    compose = (PROJECT_ROOT / "infra" / "docker-compose.yml").read_text()
    assert re.search(r"context: \.\.\n\s+dockerfile: mlops/Dockerfile", compose)
    ignore = (PROJECT_ROOT / ".dockerignore").read_text().split()
    assert {"!shared", "!mlops/src", "!mlops/requirements.txt"} <= set(ignore)


def test_mesma_versao_do_mlflow_no_treino_no_backend_e_no_servidor():
    mlops = (PROJECT_ROOT / "mlops" / "requirements.txt").read_text()
    backend = (PROJECT_ROOT / "backend" / "requirements.txt").read_text()
    server = (PROJECT_ROOT / "infra" / "mlflow" / "Dockerfile").read_text()
    versions = {
        re.search(r"^mlflow==([\d.]+)$", mlops, re.M).group(1),
        re.search(r"^mlflow-skinny==([\d.]+)$", backend, re.M).group(1),
        re.search(r"mlflow==([\d.]+)", server).group(1),
    }
    assert len(versions) == 1, f"versões diferentes do MLflow: {versions}"


def test_dockerfile_do_frontend_copia_ficheiros_existentes():
    dockerfile = (PROJECT_ROOT / "frontend" / "Dockerfile").read_text()
    for src in re.findall(r"^COPY\s+(\S+)\s+\S+", dockerfile, re.M):
        assert (PROJECT_ROOT / "frontend" / src).exists(), f"COPY {src}: não existe em frontend/"
    assert re.search(r'CMD \["streamlit", "run", "app.py"', dockerfile)
    assert (PROJECT_ROOT / "frontend" / "src" / "app.py").exists()


@pytest.mark.parametrize("package", ["scikit-learn", "lightgbm"])
def test_mesma_versao_exata_no_treino_e_no_backend(package):
    """Os pickles do modelo só são fiáveis com as mesmas versões com que foram criados."""
    backend = (PROJECT_ROOT / "backend" / "requirements.txt").read_text()
    mlops = (PROJECT_ROOT / "mlops" / "requirements.txt").read_text()
    pinned = rf"^{package}==([\d.]+)$"
    assert re.search(pinned, backend, re.M) and re.search(pinned, mlops, re.M), "tem de estar fixado com =="
    assert pinned_version(backend, package) == pinned_version(mlops, package)


def test_notebook_consegue_importar_src():
    """Corre o setup da 1.ª célula do notebook (até ao import de src.config) a partir da pasta do notebook."""
    notebook = json.loads((PROJECT_ROOT / "mlops" / "notebooks" / "note.ipynb").read_text(encoding="utf-8"))
    first_cell = "".join(next(c for c in notebook["cells"] if c["cell_type"] == "code")["source"])
    setup = first_cell[: first_cell.index("import src.config as cfg") + len("import src.config as cfg")]
    # Bibliotecas pesadas (shap, sklearn...) não interessam para este teste
    third_party = r"^(import|from) (numpy|pandas|shap|joblib|matplotlib|tqdm|sklearn)\b"
    setup = "\n".join(line for line in setup.splitlines() if not re.match(third_party, line))
    r = subprocess.run([sys.executable, "-c", setup], cwd=PROJECT_ROOT / "mlops" / "notebooks", capture_output=True)
    assert r.returncode == 0, r.stderr.decode()[-300:]


def test_backend_nao_arranca_em_modo_debug():
    assert "debug=True" not in (PROJECT_ROOT / "backend" / "src" / "app.py").read_text()
