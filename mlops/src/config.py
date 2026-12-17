from pathlib import Path

from noshow_shared.features import AGE_BINS, AGE_LABELS, WAITING_DAYS_BINS, WAITING_DAYS_LABELS  # noqa: F401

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
    "PatientId",
    #'AppointmentID',
    "Gender",
    "ScheduledDay",  # 2016-04-29T16:08:27Z (podemos extrair mes, dia, hora,...)
    "AppointmentDay",
    "Age",
    "Neighbourhood",
    "Scholarship",
    "Hipertension",
    "Diabetes",
    "Alcoholism",
    "Handcap",
    "SMS_received",
    "No-show",
]

# Training model variables
modelos = ["LogisticRegression", "KNN", "RandomForest", "XGBoost", "LightGBM"]

# Avaliação temporal: o teste são os últimos TEST_SIZE das consultas (por dia de consulta);
# no treino, validação walk-forward em N_TIME_FOLDS janelas
TEST_SIZE = 0.2
N_TIME_FOLDS = 4

OPTUNA_TRAIN_STEPS = 30

# Modelo exportado para a API. Por omissão o LightGBM (o SHAP do notebook explica árvores); 'auto' escolhe o de
# maior ROC-AUC médio na validação walk-forward (nunca o do teste). Também aceita o nome de um dos 'modelos'
EXPORT_MODEL = "LightGBM"

# Promoção controlada (--promote-if-better): o modelo novo só passa a production se, no teste, o ROC-AUC subir pelo
# menos PROMOTION_MIN_GAIN (menos do que isso pode ser ruído) e o recall não cair mais de PROMOTION_MAX_RECALL_DROP
PROMOTION_MIN_GAIN = 0.005
PROMOTION_MAX_RECALL_DROP = 0.05

# MLflow: nome da experiência e do modelo no registry (o servidor vem de MLFLOW_TRACKING_URI)
MLFLOW_EXPERIMENT = "no-show-prediction"
MLFLOW_MODEL_NAME = "no-show-predictor"

# Suavização do risco dos bairros: (faltas + m * taxa_global) / (consultas + m).
# Um bairro com poucas consultas fica perto da média global em vez de 0% ou 100%.
NEIGHBOURHOOD_SMOOTHING = 20

# Modelo de custos (simulação de impacto e escolha do threshold): ligar a um paciente de risco custa
# CALL_MINUTES de trabalho administrativo e evita a falta em INTERVENTION_SUCCESS_RATE dos casos,
# recuperando APPOINTMENT_MINUTES de consulta
APPOINTMENT_MINUTES = 30
CALL_MINUTES = 3
INTERVENTION_SUCCESS_RATE = 0.40
