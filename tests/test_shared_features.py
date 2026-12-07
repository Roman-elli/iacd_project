"""As features construídas na API têm de ser as mesmas que o treino cria."""
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from core import features

PATIENT = dict(gender="F", age=30, scholarship=False, hipertension=True, diabetes=False, alcoholism=False, handcap=1)
SCHEDULED_AT = datetime(2016, 4, 29, 18, 38, tzinfo=timezone.utc)  # sexta-feira


def build(appointment_day=date(2016, 5, 2), past_no_shows=(True, False), patient=PATIENT, scheduled_at=SCHEDULED_AT):
    return features.build_features(patient, appointment_day, True, scheduled_at, list(past_no_shows), 0.25).iloc[0]


@pytest.mark.parametrize("name", ["AGE_BINS", "AGE_LABELS", "WAITING_DAYS_BINS", "WAITING_DAYS_LABELS"])
def test_intervalos_iguais_aos_do_treino(mlops, name):
    assert getattr(features, name) == getattr(mlops.train.cfg, name)


def test_mesmas_colunas_que_o_treino(mlops, raw_df):
    X, _ = mlops.train.engineer_features(mlops.pipeline.transform_data(raw_df))
    row = features.build_features(PATIENT, date(2016, 5, 2), True, SCHEDULED_AT, [], 0.2)
    assert set(row.columns) == set(X.columns)


def test_igual_ao_treino_para_a_mesma_consulta(mlops):
    """Uma consulta do CSV original passa pelo pipeline de treino e pela API e dá as mesmas features."""
    raw = pd.DataFrame([{
        "PatientId": 1.0, "AppointmentID": 1, "Gender": "F", "ScheduledDay": "2016-04-29T18:38:08Z",
        "AppointmentDay": "2016-05-02T00:00:00Z", "Age": 30, "Neighbourhood": "CENTRO", "Scholarship": 0,
        "Hipertension": 1, "Diabetes": 0, "Alcoholism": 0, "Handcap": 1, "SMS_received": 1, "No-show": "No",
    }])
    X, _ = mlops.train.engineer_features(mlops.pipeline.transform_data(raw))
    api = features.build_features(PATIENT, date(2016, 5, 2), True, datetime(2016, 4, 29, 18, 38, 8, tzinfo=timezone.utc), [], 0.0)
    for col in X.columns:
        assert api[col].iloc[0] == X[col].iloc[0], col


def test_calendario_em_utc():
    row = build()
    assert (row["ScheduledHour"], row["ScheduledDayOfWeek"]) == (18, 4)
    assert (row["AppointmentDayOfWeek"], row["AppointmentMonth"]) == (0, 5)


def test_dias_de_espera_e_grupos():
    row = build(appointment_day=date(2016, 5, 2))
    assert row["WaitingDays"] == 3 and row["WaitingDays_Group"] == "1-3_Dias"
    assert build(appointment_day=date(2016, 4, 29))["WaitingDays_Group"] == "MesmoDia"
    assert row["AgeGroup"] == "Adulto"


def test_historico_do_paciente():
    row = build(past_no_shows=(True, False, False, True))
    assert (row["Past_Appointments"], row["Past_NoShows"], row["Patient_NoShow_Rate"]) == (4, 2, 0.5)
    assert build(past_no_shows=())["Patient_NoShow_Rate"] == 0.0


def test_booleanos_passam_a_inteiros_como_no_csv():
    row = build()
    assert (row["Hipertension"], row["Scholarship"], row["SMS_received"]) == (1, 0, 1)
