import json

import pytest

from core.ml_engine import MLEngine


@pytest.fixture(autouse=True)
def reset_singleton(monkeypatch):
    monkeypatch.setattr(MLEngine, "_instance", None)


def test_falha_se_faltarem_artefactos(tmp_path):
    with pytest.raises(FileNotFoundError):
        MLEngine(models_dir=str(tmp_path))


def test_singleton_nao_fica_meio_inicializado(tmp_path):
    with pytest.raises(FileNotFoundError):
        MLEngine(models_dir=str(tmp_path))
    with pytest.raises(FileNotFoundError):
        MLEngine(models_dir=str(tmp_path))


def test_singleton_devolve_sempre_a_mesma_instancia(trained_artifacts):
    models_dir, _ = trained_artifacts
    a = MLEngine(models_dir=str(models_dir))
    b = MLEngine(models_dir="caminho/ignorado")
    assert a is b


def test_nome_do_modelo_vem_dos_metadados(trained_artifacts):
    engine = MLEngine(models_dir=str(trained_artifacts[0]))
    assert engine.model_name.startswith("LightGBM_")


def test_risco_do_bairro_sem_estatisticas_e_a_taxa_global_do_treino(trained_artifacts):
    """BD sem resultados: o mesmo valor para todos os bairros, como o treino antes do primeiro resultado (#36)."""
    engine = MLEngine(models_dir=str(trained_artifacts[0]))
    default = engine.neighbourhood_risk["DEFAULT_RISK"]
    for bairro in ("CENTRO", " centro ", "BAIRRO NOVO"):
        assert engine.get_neighbourhood_risk(bairro) == default
        assert engine.get_neighbourhood_risk(bairro, []) == default


def test_risco_do_bairro_a_partir_das_estatisticas_da_bd(trained_artifacts):
    engine = MLEngine(models_dir=str(trained_artifacts[0]))
    m = engine.meta["neighbourhood_smoothing"]
    stats = [
        {"neighbourhood": "CENTRO", "appointments": 30, "no_shows": 15},
        {"neighbourhood": "ILHA", "appointments": 10, "no_shows": 1},
    ]
    global_rate = 16 / 40
    assert engine.get_neighbourhood_risk(" centro ", stats) == pytest.approx((15 + m * global_rate) / (30 + m))
    # Bairro sem consultas registadas: fica na taxa global
    assert engine.get_neighbourhood_risk("BAIRRO NOVO", stats) == pytest.approx(global_rate)
    # O nome normaliza-se como na vista (maiúsculas, sem espaços nas pontas)
    assert engine.get_neighbourhood_risk("Centro", stats) == engine.get_neighbourhood_risk("CENTRO", stats)


def test_risco_do_bairro_da_bd_igual_ao_do_treino_para_os_mesmos_dados(mlops, raw_df, trained_artifacts):
    """A vista neighbourhood_stats + MLEngine dá o mesmo que build_neighbourhood_risk no treino."""
    engine = MLEngine(models_dir=str(trained_artifacts[0]))
    df = mlops.pipeline.transform_data(raw_df)
    grouped = df.groupby(df["Neighbourhood"].str.strip().str.upper())["No-show"]
    stats = [
        {"neighbourhood": n, "appointments": int(c), "no_shows": int(s)}
        for n, c, s in zip(grouped.size().index, grouped.size(), grouped.sum(), strict=True)
    ]
    trained = mlops.train.build_neighbourhood_risk(df)
    for neighbourhood in grouped.size().index:
        assert engine.get_neighbourhood_risk(neighbourhood, stats) == pytest.approx(trained[neighbourhood])


def test_risco_do_bairro_no_treino_igual_ao_que_a_api_calcularia(mlops, raw_df, trained_artifacts):
    """
    Para cada consulta, a feature Neighbourhood_Risk do treino é o que a API calcularia com a BD
    no dia da marcação (vista neighbourhood_stats = consultas que já tinham acontecido).
    """
    engine = MLEngine(models_dir=str(trained_artifacts[0]))
    df = mlops.pipeline.transform_data(raw_df)
    X, _ = mlops.train.engineer_features(df)
    checked = 0
    for idx in X.index[::5]:
        row = df.loc[idx]
        past = df[df["AppointmentDay"] < row["ScheduledDay"].normalize()]
        if past.empty:
            continue  # BD sem resultados: a API usaria o neighbourhood_risk.json
        grouped = past.groupby(past["Neighbourhood"].str.strip().str.upper())["No-show"]
        stats = [
            {"neighbourhood": n, "appointments": int(c), "no_shows": int(s)}
            for n, c, s in zip(grouped.size().index, grouped.size(), grouped.sum(), strict=True)
        ]
        assert X.loc[idx, "Neighbourhood_Risk"] == pytest.approx(
            engine.get_neighbourhood_risk(row["Neighbourhood"], stats)
        )
        checked += 1
    assert checked > 20


def test_predict_com_todas_as_colunas_do_treino(trained_artifacts):
    models_dir, X_engineered = trained_artifacts
    engine = MLEngine(models_dir=str(models_dir))
    p = engine.predict(X_engineered.iloc[[0]])
    assert isinstance(p, float) and 0.0 <= p <= 1.0


def test_predict_ignora_a_ordem_das_colunas(trained_artifacts):
    models_dir, X_engineered = trained_artifacts
    engine = MLEngine(models_dir=str(models_dir))
    row = X_engineered.iloc[[0]]
    assert engine.predict(row[row.columns[::-1]]) == engine.predict(row)


def test_predict_com_colunas_em_falta_da_erro_claro(trained_artifacts):
    models_dir, X_engineered = trained_artifacts
    engine = MLEngine(models_dir=str(models_dir))
    with pytest.raises(ValueError, match="Faltam features para o modelo: \\['AgeGroup'\\]"):
        engine.predict(X_engineered.iloc[[0]].drop(columns="AgeGroup"))


def test_avisa_se_a_versao_do_sklearn_for_diferente(trained_artifacts, capsys):
    models_dir, _ = trained_artifacts
    meta_path = models_dir / "model_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta_path.write_text(json.dumps({**meta, "sklearn_version": "0.0.1"}), encoding="utf-8")
    MLEngine(models_dir=str(models_dir))
    assert "treinado com scikit-learn 0.0.1" in capsys.readouterr().out
