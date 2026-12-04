from pathlib import Path

# Pasta mlops/
PROJECT_ROOT = Path(__file__).resolve().parent.parent

RAW_DATA_PATH = PROJECT_ROOT / "assets" / "appointments_dataset.csv"
DATA_PATH = PROJECT_ROOT / "data"
RESULTS_PATH = PROJECT_ROOT / "results"
MODELS_PATH = RESULTS_PATH / "models"
MATRICES_PATH = RESULTS_PATH / "confusion_matrices"

# Variável de controlo do pipeline
RUN_TRANSFORMATION = True

# Caminho para o ficheiro processado
PROCESSED_FILE_PATH = DATA_PATH / "processed_appointments.csv"

IMPORTANT_COLUMNS = [
    'PatientId',
    #'AppointmentID',
    'Gender',
    'ScheduledDay', # 2016-04-29T16:08:27Z (podemos extrair mes, dia, hora,...)
    'AppointmentDay', 
    'Age',
    'Neighbourhood',
    'Scholarship',
    'Hipertension',
    'Diabetes',
    'Alcoholism',
    'Handcap',
    'SMS_received',
    'No-show'
    ]

# Training model variables
modelos = [
    'LogisticRegression', 
    'KNN', 
    'RandomForest', 
    'XGBoost', 
    'LightGBM'
]

# Avaliação temporal: o teste são os últimos TEST_SIZE das consultas (por dia de consulta);
# no treino, validação walk-forward em N_TIME_FOLDS janelas
TEST_SIZE = 0.2
N_TIME_FOLDS = 4

OPTUNA_TRAIN_STEPS = 30

# Modelo exportado para a API. Por omissão o LightGBM (o SHAP do notebook explica árvores); 'auto' escolhe o de
# maior ROC-AUC médio na validação walk-forward (nunca o do teste). Também aceita o nome de um dos 'modelos'
EXPORT_MODEL = 'LightGBM'

# MLflow: nome da experiência e do modelo no registry (o servidor vem de MLFLOW_TRACKING_URI)
MLFLOW_EXPERIMENT = 'no-show-prediction'
MLFLOW_MODEL_NAME = 'no-show-predictor'

# Intervalos das features categóricas. O backend tem uma cópia em backend/src/core/features.py
# (tests/test_backend_features.py garante que são iguais).
AGE_BINS = [-1, 12, 25, 45, 65, 120]
AGE_LABELS = ['Crianca', 'Jovem', 'Adulto', 'MeiaIdade', 'Idoso']
WAITING_DAYS_BINS = [-1, 0, 3, 7, 14, 30, float('inf')]
WAITING_DAYS_LABELS = ['MesmoDia', '1-3_Dias', '4-7_Dias', '8-14_Dias', '15-30_Dias', 'Mais_de_30_Dias']

# Suavização do risco dos bairros: (faltas + m * taxa_global) / (consultas + m).
# Um bairro com poucas consultas fica perto da média global em vez de 0% ou 100%.
NEIGHBOURHOOD_SMOOTHING = 20

# Modelo de custos (simulação de impacto e escolha do threshold): ligar a um paciente de risco custa
# CALL_MINUTES de trabalho administrativo e evita a falta em INTERVENTION_SUCCESS_RATE dos casos,
# recuperando APPOINTMENT_MINUTES de consulta
APPOINTMENT_MINUTES = 30
CALL_MINUTES = 3
INTERVENTION_SUCCESS_RATE = 0.40
