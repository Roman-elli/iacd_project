import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LogisticRegression

from test_mlops_pipeline import raw_rows


@pytest.fixture
def engineered(mlops, raw_df):
    df = mlops.pipeline.transform_data(raw_df)
    return df, *mlops.train.engineer_features(df)


def features_for(mlops, *rows):
    return mlops.train.engineer_features(mlops.pipeline.transform_data(raw_rows(*rows)))[0]


# ---------------------------------------------------------------- engineer_features: sem fuga de informação

def test_historico_do_paciente_so_usa_consultas_anteriores(mlops):
    X = features_for(
        mlops,
        (1, "2016-04-01T09:00:00Z", "2016-04-01T00:00:00Z", "Yes"),
        (1, "2016-04-05T09:00:00Z", "2016-04-05T00:00:00Z", "No"),
        (1, "2016-04-09T09:00:00Z", "2016-04-09T00:00:00Z", "No"),
    )
    assert X["Past_Appointments"].tolist() == [0, 1, 2]
    assert X["Past_NoShows"].tolist() == [0, 1, 1]
    assert X["Patient_NoShow_Rate"].tolist() == [0, 1.0, 0.5]


def test_historico_nao_inclui_consultas_que_ainda_nao_aconteceram_na_marcacao(mlops):
    # Duas consultas marcadas no mesmo momento: quando a 2.ª foi marcada, a 1.ª ainda não tinha acontecido
    X = features_for(
        mlops,
        (1, "2016-04-01T09:00:00Z", "2016-04-10T00:00:00Z", "Yes"),
        (1, "2016-04-01T09:00:00Z", "2016-04-20T00:00:00Z", "No"),
    )
    assert X["Past_Appointments"].tolist() == [0, 0]


def test_consultas_no_mesmo_dia_nao_partilham_resultado(mlops):
    X = features_for(
        mlops,
        (1, "2016-04-01T09:00:00Z", "2016-04-01T00:00:00Z", "Yes"),
        (1, "2016-04-01T09:05:00Z", "2016-04-01T00:00:00Z", "Yes"),
    )
    assert X["Past_NoShows"].tolist() == [0, 0]


def test_historico_igual_a_forca_bruta(engineered):
    """Para cada consulta, conta à mão as consultas do paciente que aconteceram antes do dia da marcação."""
    df, X, _ = engineered
    for idx in X.index[:150]:
        row = df.loc[idx]
        past = df[(df["PatientId"] == row["PatientId"]) & (df["AppointmentDay"] < row["ScheduledDay"].normalize())]
        assert X.loc[idx, "Past_Appointments"] == len(past)
        assert X.loc[idx, "Past_NoShows"] == past["No-show"].sum()


def test_risco_do_bairro_so_usa_faltas_anteriores_a_marcacao(mlops):
    m = mlops.train.cfg.NEIGHBOURHOOD_SMOOTHING
    X = features_for(
        mlops,
        (1, "2016-04-01T09:00:00Z", "2016-04-01T00:00:00Z", "Yes"),
        (2, "2016-04-01T10:00:00Z", "2016-04-01T00:00:00Z", "No"),   # mesmo dia: não vê a 1.ª
        (3, "2016-04-02T09:00:00Z", "2016-04-02T00:00:00Z", "No"),   # vê as duas do dia 1 (1 falta em 2)
    )
    # Sem resultados anteriores usa-se a média do dataset (1/3) como constante
    assert X["Neighbourhood_Risk"].tolist()[:2] == pytest.approx([1 / 3, 1 / 3])
    assert X["Neighbourhood_Risk"].iloc[2] == pytest.approx((1 + m * 0.5) / (2 + m))


def test_sem_colunas_de_target_ou_identificadores(engineered):
    _, X, _ = engineered
    assert not {"No-show", "NoShow_num", "PatientId", "Neighbourhood", "ScheduledDay", "AppointmentDay"} & set(X.columns)


def test_X_e_y_alinhados(engineered):
    df, X, y = engineered
    assert X.index.equals(y.index)
    assert (y == df.loc[y.index, "No-show"].astype(int)).all()


# ---------------------------------------------------------------- build_pipeline

def test_pipeline_ajusta_o_preprocessador_so_com_os_dados_do_fit(mlops, engineered):
    _, X, y = engineered
    X_train, y_train = X.iloc[:200], y.iloc[:200]
    pipeline = mlops.train.build_pipeline(X_train, LogisticRegression(max_iter=500)).fit(X_train, y_train)
    scaler = pipeline.named_steps["preprocessor"].named_transformers_["num"]
    assert scaler.mean_[list(scaler.feature_names_in_).index("Age")] == pytest.approx(X_train["Age"].mean())
    assert pipeline.predict_proba(X.iloc[200:]).shape == (len(X) - 200, 2)


@pytest.mark.filterwarnings("ignore:Found unknown categories")
def test_pipeline_lida_com_categorias_desconhecidas(mlops, engineered):
    _, X, y = engineered
    pipeline = mlops.train.build_pipeline(X, LogisticRegression(max_iter=500)).fit(X, y)
    row = X.iloc[[0]].copy()
    row["Gender"] = "X"
    assert 0 <= pipeline.predict_proba(row)[0, 1] <= 1


# ---------------------------------------------------------------- risco dos bairros (neighbourhood_risk.json)

def neighbourhood_rows(*rows):
    """(bairro, faltou) -> DataFrame mínimo para build_neighbourhood_risk."""
    return pd.DataFrame([{"Neighbourhood": n, "No-show": no_show} for n, no_show in rows])


def test_risco_dos_bairros_suavizado_para_a_media_global(mlops):
    # 20 consultas no CENTRO (10 faltas) e 1 consulta em ILHA (1 falta): taxa global = 11/21
    df = neighbourhood_rows(*([("CENTRO", True)] * 10 + [("CENTRO", False)] * 10 + [("ILHA", True)]))
    risk = mlops.train.build_neighbourhood_risk(df, smoothing=20)
    global_rate = 11 / 21
    assert risk["DEFAULT_RISK"] == pytest.approx(global_rate)
    assert risk["CENTRO"] == pytest.approx((10 + 20 * global_rate) / (20 + 20))
    # Um bairro com 1 consulta fica perto da média global, não em 100%
    assert risk["ILHA"] == pytest.approx((1 + 20 * global_rate) / (1 + 20))


def test_risco_dos_bairros_chaves_normalizadas(mlops):
    risk = mlops.train.build_neighbourhood_risk(neighbourhood_rows((" maruípe ", True), ("MARUÍPE", False)))
    assert set(risk) == {"MARUÍPE", "DEFAULT_RISK"}


def test_save_artifacts_gera_o_que_o_backend_carrega(mlops, trained_artifacts, tmp_path):
    import json

    import joblib

    models_dir, X_engineered = trained_artifacts
    assert {p.name for p in models_dir.iterdir()} == {"model.pkl", "model_meta.json", "neighbourhood_risk.json"}
    meta = json.loads((models_dir / "model_meta.json").read_text(encoding="utf-8"))
    assert meta["feature_columns"] == list(X_engineered.columns)
    assert meta["threshold"] == 0.42
    assert meta["model_name"].startswith("LightGBM_") and len(meta["model_name"]) <= 50  # VARCHAR(50) na BD
    pipeline = joblib.load(models_dir / "model.pkl")
    assert pipeline.predict_proba(X_engineered.iloc[[0]]).shape == (1, 2)
    # Nada é escrito fora da pasta indicada
    assert {p.name for p in tmp_path.iterdir()} == {"models"}


# ---------------------------------------------------------------- divisão e validação temporais

def test_temporal_split_teste_sao_os_ultimos_dias(mlops, engineered):
    df, X, _ = engineered
    dates = df.loc[X.index, "AppointmentDay"]
    is_test = mlops.train.temporal_split(dates, test_size=0.2)
    assert dates[~is_test].max() < dates[is_test].min()
    assert 0.2 <= is_test.mean() < 0.35  # dias inteiros: pode ficar um pouco acima de 20%


def test_walk_forward_valida_sempre_no_futuro(mlops, engineered):
    df, X, _ = engineered
    dates = df.loc[X.index, "AppointmentDay"]
    splits = list(mlops.train.walk_forward_splits(dates, n_folds=3))
    assert len(splits) == 3
    previous_train = 0
    for train, val in splits:
        assert dates[train].max() < dates[val].min()
        assert train.sum() > previous_train  # janela crescente
        previous_train = train.sum()
    # As validações não se sobrepõem
    assert sum(val for _, val in splits).max() == 1


def test_evaluate_walk_forward(mlops, engineered):
    df, X, y = engineered
    dates = df.loc[X.index, "AppointmentDay"]
    original = LogisticRegression(max_iter=500)
    aucs, oof = mlops.train.evaluate_walk_forward(X, y, dates, original, n_folds=3)
    assert len(aucs) == 3 and all(0 <= a <= 1 for a in aucs)
    first_train = next(mlops.train.walk_forward_splits(dates, 3))[0]
    # O primeiro bloco nunca é validado; o resto tem previsão
    assert oof[first_train].isna().all() and oof[~first_train].between(0, 1).all()
    assert not hasattr(original, "coef_")  # o modelo recebido não é alterado


def test_compute_metrics(mlops):
    metrics = mlops.train.compute_metrics([0, 0, 1, 1], [0.1, 0.6, 0.4, 0.9], threshold=0.5)
    assert metrics == pytest.approx({"accuracy": 0.5, "precision": 0.5, "recall": 0.5, "f1": 0.5, "roc_auc": 0.75})


def test_threshold_escolhido_pelo_custo(mlops):
    y = np.array([1] * 20 + [0] * 80)
    proba = np.array([0.9] * 20 + [0.1] * 80)
    # Separação perfeita: o threshold escolhido sinaliza todas as faltas e nenhuma presença
    t = mlops.train.choose_threshold(y, proba)
    assert ((proba >= t) == (y == 1)).all()


def test_threshold_nao_sinaliza_ninguem_se_a_chamada_nao_compensar(mlops, monkeypatch):
    monkeypatch.setattr(mlops.train.cfg, "CALL_MINUTES", 1000)
    proba = np.linspace(0.05, 0.9, 100)
    t = mlops.train.choose_threshold((proba > 0.5).astype(int), proba)
    assert (proba >= t).sum() == 0


def test_tune_model_devolve_modelo_com_hiperparametros_no_intervalo(mlops, engineered):
    df, X, y = engineered
    model = mlops.train.tune_model(X, y, df.loc[X.index, "AppointmentDay"], "LogisticRegression", n_trials=2)
    assert isinstance(model, LogisticRegression)
    assert 1e-4 <= model.C <= 10
    assert not hasattr(model, "coef_")  # devolvido por treinar


def test_get_optuna_model_modelo_desconhecido(mlops):
    import optuna
    trial = optuna.create_study().ask()
    with pytest.raises(ValueError):
        mlops.train.get_optuna_model(trial, "SVM")


# ---------------------------------------------------------------- analyze

def test_simulacao_de_eficiencia_operacional(mlops, capsys):
    # 600 pacientes, 120 faltas; o modelo apanha 60 (TP), falha 60 (FN) e dá 60 falsos alarmes (FP)
    y_true = pd.Series([1] * 120 + [0] * 480)
    y_pred = np.array([1] * 60 + [0] * 60 + [1] * 60 + [0] * 420)
    mlops.analyze.simulate_operational_efficiency(y_true, y_pred)
    out = capsys.readouterr().out
    assert "Sem IA (Ligar a todos):     30 horas" in out       # 600 * 3 min
    assert "Com IA (Apenas Alto Risco): 6 horas" in out        # 120 * 3 min
    assert "Sem IA (Todas as faltas):   60 horas" in out       # 120 * 30 min
    assert "Com IA (Faltas reduzidas):  48 horas" in out       # (60 + 60*0.6) * 30 min
    assert "Aprox. 24 consultas salvas" in out                 # 60 * 0.4
