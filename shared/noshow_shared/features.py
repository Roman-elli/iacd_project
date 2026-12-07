"""Features de uma consulta para o modelo: as mesmas que mlops/src/pipeline.py e
mlops/src/train.py::engineer_features criam no treino.

Os intervalos têm de ser iguais aos de mlops/src/config.py (tests/test_backend_features.py verifica-o).
No dataset de treino a hora e o dia da marcação estão em UTC, por isso aqui também se usa UTC.
"""
from datetime import date, datetime

import pandas as pd

AGE_BINS = [-1, 12, 25, 45, 65, 120]
AGE_LABELS = ['Crianca', 'Jovem', 'Adulto', 'MeiaIdade', 'Idoso']
WAITING_DAYS_BINS = [-1, 0, 3, 7, 14, 30, float('inf')]
WAITING_DAYS_LABELS = ['MesmoDia', '1-3_Dias', '4-7_Dias', '8-14_Dias', '15-30_Dias', 'Mais_de_30_Dias']


def build_features(patient: dict, appointment_day: date, sms_received: bool, scheduled_at: datetime,
                   past_no_shows: list[bool], neighbourhood_risk: float) -> pd.DataFrame:
    """
    Devolve uma linha com as colunas que o modelo espera.

    past_no_shows: se o paciente faltou ou não a cada consulta anterior que já aconteceu.
    scheduled_at: momento da marcação, em UTC.
    """
    waiting_days = max((appointment_day - scheduled_at.date()).days, 0)
    past_appointments = len(past_no_shows)
    past_noshows = sum(past_no_shows)

    features = pd.DataFrame([{
        "Gender": patient["gender"],
        "Age": int(patient["age"]),
        "Scholarship": int(patient["scholarship"]),
        "Hipertension": int(patient["hipertension"]),
        "Diabetes": int(patient["diabetes"]),
        "Alcoholism": int(patient["alcoholism"]),
        "Handcap": int(patient["handcap"]),
        "SMS_received": int(sms_received),
        "WaitingDays": waiting_days,
        "ScheduledHour": scheduled_at.hour,
        "ScheduledDayOfWeek": scheduled_at.weekday(),
        "AppointmentDayOfWeek": appointment_day.weekday(),
        "AppointmentMonth": appointment_day.month,
        "Past_Appointments": past_appointments,
        "Past_NoShows": float(past_noshows),
        "Patient_NoShow_Rate": past_noshows / past_appointments if past_appointments > 0 else 0.0,
        "Neighbourhood_Risk": neighbourhood_risk,
    }])
    features["WaitingDays_Group"] = pd.cut(features["WaitingDays"], bins=WAITING_DAYS_BINS, labels=WAITING_DAYS_LABELS)
    features["AgeGroup"] = pd.cut(features["Age"], bins=AGE_BINS, labels=AGE_LABELS)
    return features
