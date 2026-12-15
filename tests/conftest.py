"""Configuração partilhada dos testes.

- Põe no sys.path as pastas de código (backend/src, frontend/src, mlops, database, generator/src, spark/jobs, scripts).
- Substitui o pacote `supabase` por um stub em memória: nenhum teste fala com a BD real.
- Desativa o load_dotenv para que o .env real (com chaves) nunca seja carregado.
"""

import sys
import types
from pathlib import Path

import pandas as pd
import pytest

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from support.helpers import PROJECT_ROOT, make_raw_appointments  # noqa: E402

for sub in ("backend/src", "frontend/src", "mlops", "database", "generator/src", "spark/jobs", "scripts"):
    sys.path.insert(0, str(PROJECT_ROOT / sub))

# --- .env real nunca é lido nos testes ---
import dotenv  # noqa: E402

dotenv.load_dotenv = lambda *args, **kwargs: False

# --- Stub do pacote supabase ---
from support.fakes import AuthApiError, FakeSupabase, PostgrestAPIError  # noqa: E402

supabase_stub = types.ModuleType("supabase")
supabase_stub.Client = FakeSupabase
supabase_stub.create_client = lambda url, key: FakeSupabase()
supabase_stub.AuthApiError = AuthApiError
supabase_stub.PostgrestAPIError = PostgrestAPIError
sys.modules["supabase"] = supabase_stub


@pytest.fixture(autouse=True)
def run_in_tmp_dir(tmp_path, monkeypatch):
    """Cada teste corre numa pasta temporária: código que escreve em caminhos relativos não suja o repo."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture(scope="session")
def schema_sql() -> str:
    return (PROJECT_ROOT / "database" / "schema.sql").read_text()


@pytest.fixture
def raw_df() -> pd.DataFrame:
    return make_raw_appointments()


@pytest.fixture(scope="session")
def mlops():
    """Módulos de mlops/src. Faz skip se o xgboost/lightgbm não carregarem (ex.: falta a libomp no macOS)."""
    try:
        import src.analyze as analyze
        import src.pipeline as pipeline
        import src.train as train
    except Exception as e:  # XGBoostError / OSError quando falta a libomp
        pytest.skip(f"mlops não importa neste ambiente: {type(e).__name__}. No macOS: brew install libomp")
    return types.SimpleNamespace(pipeline=pipeline, train=train, analyze=analyze)


@pytest.fixture
def trained_artifacts(tmp_path, mlops, raw_df):
    """Artefactos que o MLEngine carrega, gerados com mlops/src/train.py::save_artifacts sobre dados sintéticos.

    Devolve (models_dir, X_engineered). O modelo é uma LogisticRegression (rápida); o que interessa
    aqui é o contrato entre o treino e a API, não a qualidade do modelo.
    """
    from sklearn.linear_model import LogisticRegression

    df = mlops.pipeline.transform_data(raw_df)
    X, y = mlops.train.engineer_features(df)
    models_dir = tmp_path / "models"
    mlops.train.save_artifacts(
        pipeline=mlops.train.build_pipeline(X, LogisticRegression(max_iter=500)).fit(X, y),
        neighbourhood_risk=mlops.train.build_neighbourhood_risk(df),
        model_name="LightGBM",
        metrics={"test_roc_auc": 0.73},
        threshold=0.42,
        output_dir=models_dir,
    )
    return models_dir, X
