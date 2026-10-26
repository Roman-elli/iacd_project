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

TEST_SIZE = 0.2

NUMBER_OF_SEEDS = 50
OPTUNA_TRAIN_STEPS = 30

# Intervalos das features categóricas. O backend tem uma cópia em backend/src/core/features.py
# (tests/test_backend_features.py garante que são iguais).
AGE_BINS = [-1, 12, 25, 45, 65, 120]
AGE_LABELS = ['Crianca', 'Jovem', 'Adulto', 'MeiaIdade', 'Idoso']
WAITING_DAYS_BINS = [-1, 0, 3, 7, 14, 30, float('inf')]
WAITING_DAYS_LABELS = ['MesmoDia', '1-3_Dias', '4-7_Dias', '8-14_Dias', '15-30_Dias', 'Mais_de_30_Dias']

# Suavização do risco dos bairros: (faltas + m * taxa_global) / (consultas + m).
# Um bairro com poucas consultas fica perto da média global em vez de 0% ou 100%.
NEIGHBOURHOOD_SMOOTHING = 20

# Probabilidade a partir da qual a API considera que o paciente vai faltar
DECISION_THRESHOLD = 0.5
