import pandas as pd
import numpy as np
import optuna
import joblib
import matplotlib.pyplot as plt
import seaborn as sns
from pathlib import Path

from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score, confusion_matrix
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.ensemble import RandomForestClassifier
from xgboost import XGBClassifier
from lightgbm import LGBMClassifier

import src.config as cfg

# Desativar logs verbosos do Optuna
optuna.logging.set_verbosity(optuna.logging.WARNING)

# Adicione estes imports no topo do seu train.py
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import StandardScaler, OneHotEncoder
import numpy as np
import pandas as pd

def engineer_features(df):
    """
    Passo 1.1: Feature Engineering (Lógica de Negócio).
    Separámos isto do scaling porque esta lógica será aplicada 
    exatamente da mesma forma na API.
    """
    df = df.copy()
    df = df.sort_values(by='AppointmentDay')
    df['NoShow_num'] = df['No-show'].astype(int)
    
    df['Past_Appointments'] = df.groupby('PatientId').cumcount()
    df['Past_NoShows'] = df.groupby('PatientId')['NoShow_num'].transform(lambda x: x.shift().cumsum()).fillna(0)
    df['Patient_NoShow_Rate'] = np.where(df['Past_Appointments'] > 0, 
                                         df['Past_NoShows'] / df['Past_Appointments'], 0)
    
    bins = [-1, 0, 3, 7, 14, 30, float('inf')]
    labels = ['MesmoDia', '1-3_Dias', '4-7_Dias', '8-14_Dias', '15-30_Dias', 'Mais_de_30_Dias']
    df['WaitingDays_Group'] = pd.cut(df['WaitingDays'], bins=bins, labels=labels)

    df["AgeGroup"] = pd.cut(df["Age"], bins=[-1, 12, 25, 45, 65, 120],
                            labels=["Crianca", "Jovem", "Adulto", "MeiaIdade", "Idoso"])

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
    
    preprocessor = ColumnTransformer(
        transformers=[
            ('num', numeric_transformer, num_features),
            ('cat', categorical_transformer, cat_features)
        ],
        remainder='passthrough'
    )
    
    return preprocessor, num_features, cat_features

import json # <-- Adicione no topo do ficheiro (junto dos outros imports)

def preprocess_features(df):
    """
    Função principal orquestradora.
    Retorna o 'preprocessor' e exporta o dicionário de risco dos bairros.
    """
    # 1. Calcular a taxa histórica média de faltas para cada bairro
    df_temp = df.copy()
    df_temp['NoShow_num'] = df_temp['No-show'].astype(int)
    risco_bairro = df_temp.groupby('Neighbourhood')['NoShow_num'].mean().to_dict()
    
    # 2. Converter chaves para maiúsculas (para garantir match perfeito na API)
    risco_bairro = {str(k).upper(): float(v) for k, v in risco_bairro.items()}
    risco_bairro['DEFAULT_RISK'] = 0.20 # Valor padrão para bairros desconhecidos
    
    # 3. Guardar no disco
    with open("neighbourhood_risk.json", "w", encoding="utf-8") as f:
        json.dump(risco_bairro, f, ensure_ascii=False, indent=4)
    print("[+] Ficheiro 'neighbourhood_risk.json' criado com sucesso!")
    # ----------------------------------------------

    # 1. Aplicar a lógica de negócio
    X_engineered, y = engineer_features(df)
    
    # 2. Criar a planta (preprocessor)
    preprocessor, num_cols, cat_cols = get_preprocessor(X_engineered)
    
    # 3. FIT & TRANSFORM (Aprender com os dados e transformar)
    X_processed_array = preprocessor.fit_transform(X_engineered)
    
    # 4. Reconstruir o DataFrame para o SHAP e os gráficos continuarem a funcionar
    ohe = preprocessor.named_transformers_['cat']
    cat_feature_names = ohe.get_feature_names_out(cat_cols)
    all_feature_names = num_cols + list(cat_feature_names)
    
    X_processed = pd.DataFrame(X_processed_array, columns=all_feature_names, index=X_engineered.index)
    X_processed = X_processed.astype('float32')
    
    return X_processed, y, preprocessor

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
    """Treina o modelo nos melhores hiperparâmetros, variando a partição de dados 100 vezes."""
    metrics = {'accuracy': [], 'precision': [], 'recall': [], 'f1': [], 'roc_auc': []}
    last_cm = None
    
    for seed in range(n_seeds):
        # A seed altera a divisão dos dados a cada iteração (100 partições diferentes)
        X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=cfg.TEST_SIZE, random_state=seed)
        
        # A seed também garante aleatoriedade interna (ex: amostragem em Random Forest)
        if hasattr(best_model, 'random_state'):
            best_model.set_params(random_state=seed)
            
        best_model.fit(X_train, y_train)
        y_pred = best_model.predict(X_test)
        y_proba = best_model.predict_proba(X_test)[:, 1]
        
        metrics['accuracy'].append(accuracy_score(y_test, y_pred))
        metrics['precision'].append(precision_score(y_test, y_pred, zero_division=0))
        metrics['recall'].append(recall_score(y_test, y_pred))
        metrics['f1'].append(f1_score(y_test, y_pred))
        metrics['roc_auc'].append(roc_auc_score(y_test, y_proba))
        
        # Guarda a matriz de confusão da última iteração/partição do ciclo
        if seed == n_seeds - 1:
            last_cm = confusion_matrix(y_test, y_pred)
            
    return metrics, best_model, last_cm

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