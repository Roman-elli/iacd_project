import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import numpy as np
import optuna
import joblib
import sklearn
import matplotlib.pyplot as plt
import seaborn as sns

from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score, confusion_matrix
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.ensemble import RandomForestClassifier
from xgboost import XGBClassifier
from lightgbm import LGBMClassifier

import src.config as cfg

# Desativar logs verbosos do Optuna
optuna.logging.set_verbosity(optuna.logging.WARNING)

def engineer_features(df):
    """
    Passo 1.1: Feature Engineering (Lógica de Negócio).
    Separámos isto do scaling porque esta lógica é replicada na API
    (backend/src/core/features.py).
    """
    df = df.copy()
    df = df.sort_values(by='AppointmentDay')
    df['NoShow_num'] = df['No-show'].astype(int)

    df['Past_Appointments'] = df.groupby('PatientId').cumcount()
    df['Past_NoShows'] = df.groupby('PatientId')['NoShow_num'].transform(lambda x: x.shift().cumsum()).fillna(0)
    df['Patient_NoShow_Rate'] = np.where(df['Past_Appointments'] > 0,
                                         df['Past_NoShows'] / df['Past_Appointments'], 0)

    df['WaitingDays_Group'] = pd.cut(df['WaitingDays'], bins=cfg.WAITING_DAYS_BINS, labels=cfg.WAITING_DAYS_LABELS)
    df['AgeGroup'] = pd.cut(df['Age'], bins=cfg.AGE_BINS, labels=cfg.AGE_LABELS)

    df['Neighbourhood_Risk'] = df.groupby('Neighbourhood')['NoShow_num'].transform(
        lambda x: x.shift().expanding().mean()
    ).fillna(0)

    drop_cols = ['PatientId', 'ScheduledDay', 'AppointmentDay', 'No-show', 'NoShow_num', 'Neighbourhood']
    X = df.drop(columns=[col for col in drop_cols if col in df.columns])
    y = df['No-show'].astype(int)

    return X, y

def get_preprocessor(X):
    """
    Passo 1.2: Cria a pipeline de transformação.
    """
    # Deteta automaticamente as colunas numéricas e categóricas
    num_features = X.select_dtypes(include=['int64', 'float64', 'float32', 'int32']).columns.tolist()
    cat_features = X.select_dtypes(include=['object', 'category', 'bool']).columns.tolist()

    # StandardScaler para números
    numeric_transformer = StandardScaler()

    # OneHotEncoder para categorias
    # IMPORTANTE: handle_unknown='ignore' faz com que, se a API receber um bairro/categoria
    # que não existia no treino, ele ignore (coloca tudo a 0) em vez de crashar.
    categorical_transformer = OneHotEncoder(drop='first', sparse_output=False, handle_unknown='ignore')

    # verbose_feature_names_out=False mantém os nomes simples ('Age', 'Gender_M'), que são os mesmos
    # com que o modelo é treinado; assim o Pipeline final (preprocessor + modelo) não perde os nomes.
    preprocessor = ColumnTransformer(
        transformers=[
            ('num', numeric_transformer, num_features),
            ('cat', categorical_transformer, cat_features)
        ],
        remainder='passthrough',
        verbose_feature_names_out=False,
    )
    preprocessor.set_output(transform='pandas')

    return preprocessor, num_features, cat_features

def preprocess_features(df):
    """
    Função principal orquestradora.
    Devolve as features processadas, o target e o 'preprocessor' (para exportar com save_artifacts).
    """
    # 1. Aplicar a lógica de negócio
    X_engineered, y = engineer_features(df)

    # 2. Criar a planta (preprocessor)
    preprocessor, _, _ = get_preprocessor(X_engineered)

    # 3. FIT & TRANSFORM (Aprender com os dados e transformar). Sai um DataFrame com os nomes das colunas.
    X_processed = preprocessor.fit_transform(X_engineered).astype('float32')

    return X_processed, y, preprocessor

def build_neighbourhood_risk(df, smoothing=cfg.NEIGHBOURHOOD_SMOOTHING):
    """
    Taxa de faltas por bairro, suavizada para a média global:
    (faltas + m * taxa_global) / (consultas + m). DEFAULT_RISK é a taxa global (bairros desconhecidos).
    """
    global_rate = float(df['No-show'].mean())
    neighbourhood = df['Neighbourhood'].str.strip().str.upper()
    stats = df.groupby(neighbourhood)['No-show'].agg(['sum', 'size'])
    risk = (stats['sum'] + smoothing * global_rate) / (stats['size'] + smoothing)

    risk = {name: float(value) for name, value in risk.items()}
    risk['DEFAULT_RISK'] = global_rate
    return risk

def get_optuna_model(trial, model_name):
    """Define o espaço de pesquisa de hiperparâmetros para cada modelo com pesos balanceados."""
    if model_name == 'LogisticRegression':
        C = trial.suggest_float('C', 1e-4, 10.0, log=True)
        return LogisticRegression(C=C, class_weight='balanced', max_iter=1000, random_state=42)

    elif model_name == 'KNN':
        n_neighbors = trial.suggest_int('n_neighbors', 3, 30)
        # O KNN não tem suporte direto para class_weight na sua implementação base
        return KNeighborsClassifier(n_neighbors=n_neighbors, n_jobs=-1)

    elif model_name == 'RandomForest':
        n_estimators = trial.suggest_int('n_estimators', 50, 200)
        max_depth = trial.suggest_int('max_depth', 3, 15)
        return RandomForestClassifier(n_estimators=n_estimators, max_depth=max_depth, class_weight='balanced', random_state=42, n_jobs=-1)

    elif model_name == 'XGBoost':
        n_estimators = trial.suggest_int('n_estimators', 50, 200)
        max_depth = trial.suggest_int('max_depth', 3, 10)
        learning_rate = trial.suggest_float('learning_rate', 0.01, 0.3)
        return XGBClassifier(n_estimators=n_estimators, max_depth=max_depth, learning_rate=learning_rate, scale_pos_weight=3.95, eval_metric='logloss', random_state=42, n_jobs=-1)

    elif model_name == 'LightGBM':
        n_estimators = trial.suggest_int('n_estimators', 50, 200)
        max_depth = trial.suggest_int('max_depth', 3, 10)
        learning_rate = trial.suggest_float('learning_rate', 0.01, 0.3)
        return LGBMClassifier(n_estimators=n_estimators, max_depth=max_depth, learning_rate=learning_rate, class_weight='balanced', random_state=42, verbose=-1, n_jobs=-1)

    raise ValueError(f"Modelo desconhecido: '{model_name}'. Verifica a lista 'modelos' em config.py.")

def tune_model(X_train, y_train, model_name, n_trials=20):
    """Executa o Optuna para encontrar os melhores hiperparâmetros num subset inicial."""
    def objective(trial):
        model = get_optuna_model(trial, model_name)
        # Split estático para manter as métricas de validação comparáveis no Optuna
        X_t, X_v, y_t, y_v = train_test_split(X_train, y_train, test_size=0.2, random_state=42)
        model.fit(X_t, y_t)
        return roc_auc_score(y_v, model.predict_proba(X_v)[:, 1])

    study = optuna.create_study(direction='maximize')
    study.optimize(objective, n_trials=n_trials)

    return get_optuna_model(study.best_trial, model_name)

def evaluate_robustness(X, y, best_model, n_seeds=100):
    """
    Avalia os melhores hiperparâmetros em n_seeds partições diferentes dos dados e,
    no fim, treina o modelo final com todos os dados (é esse que vai para a API).
    """
    metrics = {'accuracy': [], 'precision': [], 'recall': [], 'f1': [], 'roc_auc': []}
    last_cm = None

    for seed in range(n_seeds):
        # A seed altera a divisão dos dados a cada iteração
        X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=cfg.TEST_SIZE, random_state=seed)

        # Cópia limpa em cada partição; a seed também garante aleatoriedade interna (ex: Random Forest)
        model = clone(best_model)
        if hasattr(model, 'random_state'):
            model.set_params(random_state=seed)

        model.fit(X_train, y_train)
        y_pred = model.predict(X_test)
        y_proba = model.predict_proba(X_test)[:, 1]

        metrics['accuracy'].append(accuracy_score(y_test, y_pred))
        metrics['precision'].append(precision_score(y_test, y_pred, zero_division=0))
        metrics['recall'].append(recall_score(y_test, y_pred))
        metrics['f1'].append(f1_score(y_test, y_pred))
        metrics['roc_auc'].append(roc_auc_score(y_test, y_proba))

        # Guarda a matriz de confusão da última iteração/partição do ciclo
        if seed == n_seeds - 1:
            last_cm = confusion_matrix(y_test, y_pred)

    # Modelo final: mesmos hiperparâmetros, treinado com 100% dos dados
    final_model = clone(best_model).fit(X, y)

    return metrics, final_model, last_cm

def save_artifacts(model, preprocessor, neighbourhood_risk, model_name, metrics, output_dir):
    """
    Guarda numa pasta tudo o que o backend precisa:
      - model.pkl: Pipeline (preprocessor + modelo), para nunca ficarem dessincronizados
      - model_meta.json: colunas esperadas, threshold, nome/versão do modelo, versão do sklearn e métricas
      - neighbourhood_risk.json: risco de cada bairro (ver build_neighbourhood_risk)
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    trained_at = datetime.now(timezone.utc)

    pipeline = Pipeline([('preprocessor', preprocessor), ('model', model)])
    joblib.dump(pipeline, output_dir / 'model.pkl')

    meta = {
        'model_name': f"{model_name}_{trained_at:%Y%m%d}",
        'threshold': cfg.DECISION_THRESHOLD,
        # A API usa o mesmo m quando calcula o risco do bairro a partir da BD
        'neighbourhood_smoothing': cfg.NEIGHBOURHOOD_SMOOTHING,
        'feature_columns': list(preprocessor.feature_names_in_),
        'sklearn_version': sklearn.__version__,
        'trained_at': trained_at.isoformat(timespec='seconds'),
        'metrics': {name: float(value) for name, value in metrics.items()},
    }
    with open(output_dir / 'model_meta.json', 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    with open(output_dir / 'neighbourhood_risk.json', 'w', encoding='utf-8') as f:
        json.dump(neighbourhood_risk, f, ensure_ascii=False, indent=2)

    print(f"[+] Artefactos para a API guardados em: {output_dir}")
    return meta

def save_confusion_matrix(cm, model_name, output_dir):
    """Gera e guarda um gráfico da matriz de confusão."""
    plt.figure(figsize=(6, 5))
    sns.heatmap(cm, annot=True, fmt='d', cmap='Blues',
                xticklabels=['Compareceu', 'Faltou'],
                yticklabels=['Compareceu', 'Faltou'])
    plt.ylabel('Verdadeiro')
    plt.xlabel('Previsto')
    plt.title(f'Matriz de Confusão - {model_name}')

    plt.tight_layout()
    plt.savefig(output_dir / f"{model_name}_confusion_matrix.png", dpi=300)
    plt.close()
