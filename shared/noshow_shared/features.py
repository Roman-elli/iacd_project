"""Features de uma consulta para o modelo: as mesmas que mlops/src/pipeline.py e
mlops/src/train.py::engineer_features criam no treino.

Usado pelo backend (uma consulta de cada vez) e pelos jobs em lote (build_features_batch).
O mlops/src/config.py importa daqui os intervalos, por isso o treino e a API usam os mesmos.
No dataset de treino a hora e o dia da marcação estão em UTC, por isso aqui também se usa UTC.
"""

from datetime import date, datetime

import numpy as np
import pandas as pd

AGE_BINS = [-1, 12, 25, 45, 65, 120]
AGE_LABELS = ["Crianca", "Jovem", "Adulto", "MeiaIdade", "Idoso"]
WAITING_DAYS_BINS = [-1, 0, 3, 7, 14, 30, float("inf")]
WAITING_DAYS_LABELS = ["MesmoDia", "1-3_Dias", "4-7_Dias", "8-14_Dias", "15-30_Dias", "Mais_de_30_Dias"]

PATIENT_FIELDS = ["gender", "age", "scholarship", "hipertension", "diabetes", "alcoholism", "handcap"]
BATCH_INPUT_COLUMNS = PATIENT_FIELDS + [
    "sms_received",
    "scheduled_at",
    "appointment_day",
    "past_appointments",
    "past_noshows",
    "neighbourhood_risk",
]


def smoothed_risk(no_shows, appointments, global_rate, m):
    """Taxa de faltas suavizada para a média global: um bairro com poucas consultas fica perto de global_rate.

    Funciona com números ou com colunas (pandas/numpy).
    """
    return (no_shows + m * global_rate) / (appointments + m)


def build_features_batch(df: pd.DataFrame) -> pd.DataFrame:
    """
    Features de várias consultas de uma vez (mantém o índice de df).

    df tem as colunas de BATCH_INPUT_COLUMNS: scheduled_at é o momento da marcação (convertido para UTC);
    past_appointments e past_noshows contam só consultas do paciente que já aconteceram.
    """
    scheduled_at = pd.to_datetime(df["scheduled_at"], utc=True)
    appointment_day = pd.to_datetime(df["appointment_day"])
    waiting_days = (appointment_day - scheduled_at.dt.tz_localize(None).dt.normalize()).dt.days.clip(lower=0)
    past_appointments = df["past_appointments"].astype("int64")
    past_noshows = df["past_noshows"].astype("float64")

    features = pd.DataFrame(
        {
            "Gender": df["gender"],
            "Age": df["age"].astype("int64"),
            "Scholarship": df["scholarship"].astype("int64"),
            "Hipertension": df["hipertension"].astype("int64"),
            "Diabetes": df["diabetes"].astype("int64"),
            "Alcoholism": df["alcoholism"].astype("int64"),
            "Handcap": df["handcap"].astype("int64"),
            "SMS_received": df["sms_received"].astype("int64"),
            "WaitingDays": waiting_days.astype("int64"),
            "ScheduledHour": scheduled_at.dt.hour.astype("int64"),
            "ScheduledDayOfWeek": scheduled_at.dt.weekday.astype("int64"),
            "AppointmentDayOfWeek": appointment_day.dt.weekday.astype("int64"),
            "AppointmentMonth": appointment_day.dt.month.astype("int64"),
            "Past_Appointments": past_appointments,
            "Past_NoShows": past_noshows,
            "Patient_NoShow_Rate": np.where(past_appointments > 0, past_noshows / past_appointments.clip(lower=1), 0.0),
            "Neighbourhood_Risk": df["neighbourhood_risk"].astype("float64"),
        },
        index=df.index,
    )
    features["WaitingDays_Group"] = pd.cut(features["WaitingDays"], bins=WAITING_DAYS_BINS, labels=WAITING_DAYS_LABELS)
    features["AgeGroup"] = pd.cut(features["Age"], bins=AGE_BINS, labels=AGE_LABELS)
    return features


def build_features(
    patient: dict,
    appointment_day: date,
    sms_received: bool,
    scheduled_at: datetime,
    past_no_shows: list[bool],
    neighbourhood_risk: float,
) -> pd.DataFrame:
    """
    Devolve uma linha com as colunas que o modelo espera.

    past_no_shows: se o paciente faltou ou não a cada consulta anterior que já aconteceu.
    scheduled_at: momento da marcação, em UTC.
    """
    return build_features_batch(
        pd.DataFrame(
            [
                {
                    **{field: patient[field] for field in PATIENT_FIELDS},
                    "sms_received": sms_received,
                    "scheduled_at": scheduled_at,
                    "appointment_day": appointment_day,
                    "past_appointments": len(past_no_shows),
                    "past_noshows": sum(past_no_shows),
                    "neighbourhood_risk": neighbourhood_risk,
                }
            ]
        )
    )
