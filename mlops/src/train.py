import json
from datetime import UTC, datetime
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
import optuna
import pandas as pd
import seaborn as sns
import sklearn
from lightgbm import LGBMClassifier
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score, roc_auc_score
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBClassifier

import src.config as cfg
from noshow_shared.features import smoothed_risk

# Desativar logs verbosos do Optuna
optuna.logging.set_verbosity(optuna.logging.WARNING)


def past_outcomes(df, key):
    """
    Para cada consulta: quantas consultas do mesmo `key` (paciente, bairro...) já tinham acontecido
    antes do dia da marcação, e em quantas o paciente faltou.
    Só conta AppointmentDay < dia de ScheduledDay: é o que a API encontra na BD (consultas com no_show
    registado) no momento em que a consulta é marcada. Usar mais do que isso seria fuga de informação.
    """
    # Contagens acumuladas por dia de consulta
    daily = (
        df.groupby([key, "AppointmentDay"])["NoShow_num"]
        .agg(past_n="size", past_noshows="sum")
        .groupby(level=0)
        .cumsum()
        .reset_index()
        .rename(columns={"AppointmentDay": "cutoff"})
        .sort_values("cutoff")
    )
    rows = (
        pd.DataFrame({key: df[key], "cutoff": df["ScheduledDay"].dt.normalize()})
        .rename_axis("row")
        .reset_index()
        .sort_values("cutoff")
    )

    # Para cada linha, o último acumulado de um dia ESTRITAMENTE anterior ao da marcação
    merged = pd.merge_asof(rows, daily, on="cutoff", by=key, allow_exact_matches=False)
    return merged.set_index("row")[["past_n", "past_noshows"]].reindex(df.index).fillna(0)


def engineer_features(df):
    """
    Passo 1.1: Feature Engineering (Lógica de Negócio).
    Separámos isto do scaling porque esta lógica é replicada na API
    (shared/noshow_shared/features.py, usado pelo backend).
    """
    df = df.copy()
    df = df.sort_values(by="AppointmentDay")
    df["NoShow_num"] = df["No-show"].astype(int)

    # Histórico do paciente, só com consultas que já tinham acontecido no dia da marcação
    patient = past_outcomes(df, "PatientId")
    df["Past_Appointments"] = patient["past_n"].astype(int)
    df["Past_NoShows"] = patient["past_noshows"]
    df["Patient_NoShow_Rate"] = np.where(
        df["Past_Appointments"] > 0, df["Past_NoShows"] / df["Past_Appointments"].clip(lower=1), 0.0
    )

    df["WaitingDays_Group"] = pd.cut(df["WaitingDays"], bins=cfg.WAITING_DAYS_BINS, labels=cfg.WAITING_DAYS_LABELS)
    df["AgeGroup"] = pd.cut(df["Age"], bins=cfg.AGE_BINS, labels=cfg.AGE_LABELS)

    # Risco do bairro: a mesma fórmula suavizada que a API aplica à vista neighbourhood_stats,
    # com as faltas que já tinham acontecido no dia da marcação
    neighbourhood = past_outcomes(df.assign(Neighbourhood=df["Neighbourhood"].str.strip().str.upper()), "Neighbourhood")
    total = past_outcomes(df.assign(_all=0), "_all")
    # Antes do primeiro resultado registado não há taxa global: usa-se a média do dataset (uma constante)
    global_rate = np.where(
        total["past_n"] > 0, total["past_noshows"] / total["past_n"].clip(lower=1), df["NoShow_num"].mean()
    )
    m = cfg.NEIGHBOURHOOD_SMOOTHING
    df["Neighbourhood_Risk"] = smoothed_risk(neighbourhood["past_noshows"], neighbourhood["past_n"], global_rate, m)

    drop_cols = ["PatientId", "ScheduledDay", "AppointmentDay", "No-show", "NoShow_num", "Neighbourhood"]
    X = df.drop(columns=[col for col in drop_cols if col in df.columns])
    y = df["No-show"].astype(int)

    return X, y


def get_preprocessor(X):
    """
    Passo 1.2: Cria a pipeline de transformação.
    """
    # Deteta automaticamente as colunas numéricas e categóricas
    num_features = X.select_dtypes(include=["int64", "float64", "float32", "int32"]).columns.tolist()
    cat_features = X.select_dtypes(include=["object", "category", "bool"]).columns.tolist()

    # StandardScaler para números
    numeric_transformer = StandardScaler()

    # OneHotEncoder para categorias
    # IMPORTANTE: handle_unknown='ignore' faz com que, se a API receber um bairro/categoria
    # que não existia no treino, ele ignore (coloca tudo a 0) em vez de crashar.
    categorical_transformer = OneHotEncoder(drop="first", sparse_output=False, handle_unknown="ignore")

    # verbose_feature_names_out=False mantém os nomes simples ('Age', 'Gender_M'), que são os mesmos
    # com que o modelo é treinado; assim o Pipeline final (preprocessor + modelo) não perde os nomes.
    preprocessor = ColumnTransformer(
        transformers=[("num", numeric_transformer, num_features), ("cat", categorical_transformer, cat_features)],
        remainder="passthrough",
        verbose_feature_names_out=False,
    )
    preprocessor.set_output(transform="pandas")

    return preprocessor, num_features, cat_features


def build_pipeline(X, model):
    """
    Pré-processador + modelo num só Pipeline. O pré-processador é ajustado no fit, por isso
    só aprende com os dados de treino de cada avaliação (e é guardado junto com o modelo).
    """
    preprocessor, _, _ = get_preprocessor(X)
    return Pipeline([("preprocessor", preprocessor), ("model", model)])


def build_neighbourhood_risk(df, smoothing=cfg.NEIGHBOURHOOD_SMOOTHING):
    """
    Taxa de faltas por bairro, suavizada para a média global:
    (faltas + m * taxa_global) / (consultas + m). DEFAULT_RISK é a taxa global (bairros desconhecidos).
    A API só usa este mapa se a BD ainda não tiver presenças registadas.
    """
    global_rate = float(df["No-show"].mean())
    neighbourhood = df["Neighbourhood"].str.strip().str.upper()
    stats = df.groupby(neighbourhood)["No-show"].agg(["sum", "size"])
    risk = smoothed_risk(stats["sum"], stats["size"], global_rate, smoothing)

    risk = {name: float(value) for name, value in risk.items()}
    risk["DEFAULT_RISK"] = global_rate
    return risk


def temporal_split(dates, test_size=cfg.TEST_SIZE):
    """
    Divide pelos dias de consulta: os últimos dias (~test_size das consultas) vão para teste.
    Devolve uma máscara booleana (True = teste). Um dia nunca fica partido entre treino e teste.
    """
    days = dates.dt.normalize()
    cutoff = days.sort_values().iloc[int(len(days) * (1 - test_size))]
    return days >= cutoff


def walk_forward_splits(dates, n_folds):
    """
    Validação temporal com janela crescente: os dias são divididos em n_folds + 1 blocos;
    a janela i treina em todos os blocos anteriores e valida no bloco i.
    """
    days = dates.dt.normalize()
    unique_days = days.drop_duplicates().sort_values().tolist()
    blocks = np.array_split(np.arange(len(unique_days)), n_folds + 1)
    for block in blocks[1:]:
        first_val_day, last_val_day = unique_days[block[0]], unique_days[block[-1]]
        yield (days < first_val_day).values, ((days >= first_val_day) & (days <= last_val_day)).values


def compute_metrics(y_true, proba, threshold):
    """Métricas de classificação para um threshold (o ROC-AUC não depende dele)."""
    y_pred = (np.asarray(proba) >= threshold).astype(int)
    return {
        "accuracy": accuracy_score(y_true, y_pred),
        "precision": precision_score(y_true, y_pred, zero_division=0),
        "recall": recall_score(y_true, y_pred, zero_division=0),
        "f1": f1_score(y_true, y_pred, zero_division=0),
        "roc_auc": roc_auc_score(y_true, proba),
    }


def choose_threshold(y_true, proba):
    """
    Threshold que maximiza os minutos poupados, com o modelo de custos de config.py (o mesmo da simulação
    de impacto): cada paciente sinalizado custa uma chamada de CALL_MINUTES; cada falta sinalizada é evitada
    em INTERVENTION_SUCCESS_RATE dos casos, recuperando APPOINTMENT_MINUTES.
    Escolhido nas previsões de validação (não no teste). Não assume probabilidades calibradas.
    """
    y_true = np.asarray(y_true)
    proba = np.asarray(proba)
    best_threshold, best_saved = 0.5, -np.inf
    for threshold in np.round(np.arange(0.05, 0.96, 0.01), 2):
        flagged = proba >= threshold
        true_positives = (flagged & (y_true == 1)).sum()
        saved = (
            true_positives * cfg.INTERVENTION_SUCCESS_RATE * cfg.APPOINTMENT_MINUTES - flagged.sum() * cfg.CALL_MINUTES
        )
        if saved > best_saved:
            best_threshold, best_saved = float(threshold), saved
    return best_threshold


def get_optuna_model(trial, model_name):
    """Define o espaço de pesquisa de hiperparâmetros para cada modelo com pesos balanceados."""
    if model_name == "LogisticRegression":
        C = trial.suggest_float("C", 1e-4, 10.0, log=True)
        return LogisticRegression(C=C, class_weight="balanced", max_iter=1000, random_state=42)

    elif model_name == "KNN":
        n_neighbors = trial.suggest_int("n_neighbors", 3, 30)
        # O KNN não tem suporte direto para class_weight na sua implementação base
        return KNeighborsClassifier(n_neighbors=n_neighbors, n_jobs=-1)

    elif model_name == "RandomForest":
        n_estimators = trial.suggest_int("n_estimators", 50, 200)
        max_depth = trial.suggest_int("max_depth", 3, 15)
        return RandomForestClassifier(
            n_estimators=n_estimators, max_depth=max_depth, class_weight="balanced", random_state=42, n_jobs=-1
        )

    elif model_name == "XGBoost":
        n_estimators = trial.suggest_int("n_estimators", 50, 200)
        max_depth = trial.suggest_int("max_depth", 3, 10)
        learning_rate = trial.suggest_float("learning_rate", 0.01, 0.3)
        return XGBClassifier(
            n_estimators=n_estimators,
            max_depth=max_depth,
            learning_rate=learning_rate,
            scale_pos_weight=3.95,
            eval_metric="logloss",
            random_state=42,
            n_jobs=-1,
        )

    elif model_name == "LightGBM":
        n_estimators = trial.suggest_int("n_estimators", 50, 200)
        max_depth = trial.suggest_int("max_depth", 3, 10)
        learning_rate = trial.suggest_float("learning_rate", 0.01, 0.3)
        return LGBMClassifier(
            n_estimators=n_estimators,
            max_depth=max_depth,
            learning_rate=learning_rate,
            class_weight="balanced",
            random_state=42,
            verbose=-1,
            n_jobs=-1,
        )

    raise ValueError(f"Modelo desconhecido: '{model_name}'. Verifica a lista 'modelos' em config.py.")


def tune_model(X_train, y_train, dates_train, model_name, n_trials=20):
    """
    Executa o Optuna só com os dados de treino: treina nos dias mais antigos e valida nos mais recentes
    (os últimos 20% do treino), como no split treino/teste. Devolve o modelo (por treinar) com os melhores parâmetros.
    """
    is_val = temporal_split(dates_train, test_size=0.2).values
    X_t, X_v, y_t, y_v = X_train[~is_val], X_train[is_val], y_train[~is_val], y_train[is_val]

    def objective(trial):
        pipeline = build_pipeline(X_t, get_optuna_model(trial, model_name)).fit(X_t, y_t)
        return roc_auc_score(y_v, pipeline.predict_proba(X_v)[:, 1])

    # Seed fixa: sem ela cada execução do notebook escolhe hiperparâmetros (e threshold) diferentes
    study = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=42))
    study.optimize(objective, n_trials=n_trials)

    return get_optuna_model(study.best_trial, model_name)


def evaluate_walk_forward(X, y, dates, model, n_folds=cfg.N_TIME_FOLDS):
    """
    Validação walk-forward: em cada janela treina um Pipeline novo nos dias anteriores e valida nos seguintes.
    Devolve o ROC-AUC de cada janela e as probabilidades out-of-fold (NaN no primeiro bloco, que nunca é
    validado), usadas para escolher o threshold.
    """
    aucs = []
    oof = pd.Series(np.nan, index=X.index)
    for train, val in walk_forward_splits(dates, n_folds):
        pipeline = build_pipeline(X[train], clone(model)).fit(X[train], y[train])
        proba = pipeline.predict_proba(X[val])[:, 1]
        oof[val] = proba
        aucs.append(roc_auc_score(y[val], proba))
    return aucs, oof


def save_artifacts(pipeline, neighbourhood_risk, model_name, metrics, threshold, output_dir):
    """
    Guarda numa pasta tudo o que o backend precisa:
      - model.pkl: Pipeline (preprocessor + modelo) já treinado, para nunca ficarem dessincronizados
      - model_meta.json: colunas esperadas, threshold, nome/versão do modelo, versão do sklearn e métricas
      - neighbourhood_risk.json: risco de cada bairro (ver build_neighbourhood_risk)
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    trained_at = datetime.now(UTC)

    joblib.dump(pipeline, output_dir / "model.pkl")

    meta = {
        "model_name": f"{model_name}_{trained_at:%Y%m%d}",
        "threshold": float(threshold),
        # A API usa o mesmo m quando calcula o risco do bairro a partir da BD
        "neighbourhood_smoothing": cfg.NEIGHBOURHOOD_SMOOTHING,
        "feature_columns": list(pipeline.named_steps["preprocessor"].feature_names_in_),
        "sklearn_version": sklearn.__version__,
        "trained_at": trained_at.isoformat(timespec="seconds"),
        "metrics": {name: float(value) for name, value in metrics.items()},
    }
    with open(output_dir / "model_meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    with open(output_dir / "neighbourhood_risk.json", "w", encoding="utf-8") as f:
        json.dump(neighbourhood_risk, f, ensure_ascii=False, indent=2)

    print(f"[+] Artefactos para a API guardados em: {output_dir}")
    return meta


def save_confusion_matrix(cm, model_name, output_dir):
    """Gera e guarda um gráfico da matriz de confusão."""
    plt.figure(figsize=(6, 5))
    sns.heatmap(
        cm,
        annot=True,
        fmt="d",
        cmap="Blues",
        xticklabels=["Compareceu", "Faltou"],
        yticklabels=["Compareceu", "Faltou"],
    )
    plt.ylabel("Verdadeiro")
    plt.xlabel("Previsto")
    plt.title(f"Matriz de Confusão - {model_name}")

    plt.tight_layout()
    plt.savefig(output_dir / f"{model_name}_confusion_matrix.png", dpi=300)
    plt.close()
