import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier

from test_mlops_pipeline import raw_rows


@pytest.fixture
def engineered(mlops, raw_df):
    df = mlops.pipeline.transform_data(raw_df)
    return df, *mlops.train.engineer_features(df)


def features_for(mlops, *rows):
    return mlops.train.engineer_features(mlops.pipeline.transform_data(raw_rows(*rows)))[0]


# ---------------------------------------------------------------- engineer_features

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


def test_sem_colunas_de_target_ou_identificadores(engineered):
    _, X, _ = engineered
    assert not {"No-show", "NoShow_num", "PatientId", "Neighbourhood", "ScheduledDay", "AppointmentDay"} & set(X.columns)


def test_X_e_y_alinhados(engineered):
    df, X, y = engineered
    assert X.index.equals(y.index)
    assert (y == df.loc[y.index, "No-show"].astype(int)).all()


def test_risco_do_bairro_nao_usa_a_propria_linha(mlops):
    X = features_for(
        mlops,
        (1, "2016-04-01T09:00:00Z", "2016-04-01T00:00:00Z", "Yes"),
        (2, "2016-04-02T09:00:00Z", "2016-04-02T00:00:00Z", "No"),
    )
    assert X["Neighbourhood_Risk"].tolist() == [0.0, 1.0]


@pytest.mark.xfail(reason="DATA LEAKAGE: o histórico é ordenado por AppointmentDay, não pelo que já se sabia "
                          "na marcação. Nos dados reais ~30% dos pares de histórico usados no treino ainda "
                          "não tinham acontecido quando a consulta foi marcada")
def test_historico_nao_inclui_consultas_que_ainda_nao_aconteceram_na_marcacao(mlops):
    # Duas consultas marcadas no mesmo momento: quando a 2.ª foi marcada, a 1.ª ainda não tinha acontecido
    X = features_for(
        mlops,
        (1, "2016-04-01T09:00:00Z", "2016-04-10T00:00:00Z", "Yes"),
        (1, "2016-04-01T09:00:00Z", "2016-04-20T00:00:00Z", "No"),
    )
    assert X["Past_Appointments"].tolist() == [0, 0]


@pytest.mark.xfail(reason="DATA LEAKAGE: consultas do mesmo dia veem o resultado umas das outras "
                          "(e a ordem entre elas depende do sort, que não é estável)")
def test_consultas_no_mesmo_dia_nao_partilham_resultado(mlops):
    X = features_for(
        mlops,
        (1, "2016-04-01T09:00:00Z", "2016-04-01T00:00:00Z", "Yes"),
        (1, "2016-04-01T09:05:00Z", "2016-04-01T00:00:00Z", "Yes"),
    )
    assert X["Past_NoShows"].tolist() == [0, 0]


# ---------------------------------------------------------------- preprocess_features

def test_preprocess_devolve_float32_sem_nans(mlops, raw_df):
    df = mlops.pipeline.transform_data(raw_df)
    X, y, preprocessor = mlops.train.preprocess_features(df)
    assert len(X) == len(y) == len(df)
    assert (X.dtypes == "float32").all()
    assert not X.isna().any().any()
    assert "Gender_M" in X.columns


@pytest.mark.filterwarnings("ignore:Found unknown categories")
def test_preprocessor_lida_com_categorias_desconhecidas(mlops, raw_df):
    df = mlops.pipeline.transform_data(raw_df)
    X_eng, _ = mlops.train.engineer_features(df)
    _, _, preprocessor = mlops.train.preprocess_features(df)
    row = X_eng.iloc[[0]].copy()
    row["Gender"] = "X"
    assert preprocessor.transform(row).shape[1] == preprocessor.transform(X_eng.iloc[[0]]).shape[1]


# ---------------------------------------------------------------- neighbourhood_risk.json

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


def test_preprocess_features_nao_escreve_ficheiros(mlops, raw_df, tmp_path):
    mlops.train.preprocess_features(mlops.pipeline.transform_data(raw_df))
    assert list(tmp_path.iterdir()) == []


def test_save_artifacts_gera_o_que_o_backend_carrega(mlops, trained_artifacts):
    import json

    import joblib

    models_dir, X_engineered = trained_artifacts
    assert {p.name for p in models_dir.iterdir()} == {"model.pkl", "model_meta.json", "neighbourhood_risk.json"}
    meta = json.loads((models_dir / "model_meta.json").read_text(encoding="utf-8"))
    assert meta["feature_columns"] == list(X_engineered.columns)
    assert meta["threshold"] == mlops.train.cfg.DECISION_THRESHOLD
    assert meta["model_name"].startswith("LightGBM_") and len(meta["model_name"]) <= 50  # VARCHAR(50) na BD
    pipeline = joblib.load(models_dir / "model.pkl")
    assert pipeline.predict_proba(X_engineered.iloc[[0]]).shape == (1, 2)


@pytest.mark.xfail(reason="TRAIN/SERVE MISMATCH (fase 6): no treino Neighbourhood_Risk é uma média cumulativa "
                          "(começa em 0 e oscila); na API é o mapa suavizado. O modelo vê valores diferentes em produção")
def test_risco_do_bairro_igual_no_treino_e_na_api(mlops, raw_df):
    df = mlops.pipeline.transform_data(raw_df)
    X, _ = mlops.train.engineer_features(df)
    risk = mlops.train.build_neighbourhood_risk(df)
    served = df.loc[X.index, "Neighbourhood"].str.upper().map(risk)
    assert X["Neighbourhood_Risk"].round(6).equals(served.round(6))


# ---------------------------------------------------------------- treino e avaliação

def test_tune_model_devolve_modelo_com_hiperparametros_no_intervalo(mlops, engineered):
    _, X, y = engineered
    X = X.select_dtypes("number")
    model = mlops.train.tune_model(X, y, "LogisticRegression", n_trials=2)
    assert isinstance(model, LogisticRegression)
    assert 1e-4 <= model.C <= 10


def test_get_optuna_model_modelo_desconhecido(mlops):
    import optuna
    trial = optuna.create_study().ask()
    with pytest.raises(ValueError):
        mlops.train.get_optuna_model(trial, "SVM")


def test_evaluate_robustness_devolve_uma_metrica_por_seed(mlops, engineered):
    _, X, y = engineered
    X = X.select_dtypes("number")
    metrics, model, cm = mlops.train.evaluate_robustness(X, y, LogisticRegression(max_iter=500), n_seeds=3)
    assert all(len(v) == 3 for v in metrics.values())
    assert cm.shape == (2, 2) and cm.sum() == int(np.ceil(len(X) * 0.2))
    assert all(0 <= v <= 1 for v in metrics["roc_auc"])


def test_modelo_final_e_treinado_com_todos_os_dados(mlops, engineered):
    _, X, y = engineered
    X = X.select_dtypes("number")
    _, model, _ = mlops.train.evaluate_robustness(X, y, KNeighborsClassifier(), n_seeds=2)
    assert model.n_samples_fit_ == len(X)


def test_evaluate_robustness_nao_altera_o_modelo_recebido(mlops, engineered):
    _, X, y = engineered
    X = X.select_dtypes("number")
    original = LogisticRegression(max_iter=500, random_state=42)
    mlops.train.evaluate_robustness(X, y, original, n_seeds=2)
    assert original.random_state == 42 and not hasattr(original, "coef_")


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
