"""scripts/nfr03_features.py: o treino e a API calculam as mesmas features (dados sintéticos, modelo de teste)."""

import pandas as pd
import pytest

from core.ml_engine import MLEngine


@pytest.fixture
def nfr03(mlops):
    import nfr03_features

    return nfr03_features


@pytest.fixture
def medicao(nfr03, trained_artifacts, raw_df, monkeypatch):
    monkeypatch.setattr(MLEngine, "_instance", None)
    return nfr03.medir(raw_df, trained_artifacts[0], n=400, primeiro_dia="2016-01-01", ultimo_dia="2016-12-31")


def test_so_difere_no_arranque_a_frio(medicao):
    """Com a BD já com resultados, as features e a pontuação são iguais; a exceção é o risco do bairro sem eles."""
    diferencas, dif_pontuacao, arranque_a_frio = medicao
    assert (~arranque_a_frio).sum() > 100
    assert (diferencas[~arranque_a_frio] <= 1e-9).all(axis=None)
    assert (dif_pontuacao[~arranque_a_frio] < 1e-9).all()


def test_arranque_a_frio_difere_so_no_risco_do_bairro(medicao):
    """Sem resultados na BD o treino usa a taxa global do dataset e a API o risco por bairro do treino."""
    diferencas, _, arranque_a_frio = medicao
    assert arranque_a_frio.any()
    colunas = diferencas.columns[(diferencas[arranque_a_frio] > 1e-9).any()]
    assert list(colunas) == ["Neighbourhood_Risk"]


def test_resumo_cumpre_so_sem_diferencas(nfr03):
    zeros = pd.DataFrame({"Age": [0.0, 0.0], "Neighbourhood_Risk": [0.0, 0.0]})
    frio = pd.Series([False, False])
    texto, cumpre = nfr03.resumo(zeros, pd.Series([0.0, 1e-12]), frio)
    assert cumpre and "cumpre" in texto

    com_diferenca = zeros.assign(Neighbourhood_Risk=[0.0, 0.05])
    texto, cumpre = nfr03.resumo(com_diferenca, pd.Series([0.0, 0.01]), pd.Series([False, True]))
    assert not cumpre
    assert "Neighbourhood_Risk: 1 consultas" in texto and "arranque a frio): 1" in texto
