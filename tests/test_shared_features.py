"""As features do pacote shared (API e jobs em lote) têm de ser as mesmas que o treino cria."""

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from noshow_shared import features

PATIENT = dict(gender="F", age=30, scholarship=False, hipertension=True, diabetes=False, alcoholism=False, handcap=1)
SCHEDULED_AT = datetime(2016, 4, 29, 18, 38, tzinfo=UTC)  # sexta-feira


def build(appointment_day=date(2016, 5, 2), past_no_shows=(True, False), patient=PATIENT, scheduled_at=SCHEDULED_AT):
    return features.build_features(patient, appointment_day, True, scheduled_at, list(past_no_shows), 0.25).iloc[0]


@pytest.mark.parametrize("name", ["AGE_BINS", "AGE_LABELS", "WAITING_DAYS_BINS", "WAITING_DAYS_LABELS"])
def test_treino_usa_os_intervalos_do_shared(mlops, name):
    """O config do mlops importa os intervalos daqui, em vez de ter uma cópia."""
    assert getattr(mlops.train.cfg, name) is getattr(features, name)


def test_mesmas_colunas_que_o_treino(mlops, raw_df):
    X, _ = mlops.train.engineer_features(mlops.pipeline.transform_data(raw_df))
    row = features.build_features(PATIENT, date(2016, 5, 2), True, SCHEDULED_AT, [], 0.2)
    assert set(row.columns) == set(X.columns)


def test_igual_ao_treino_para_a_mesma_consulta(mlops):
    """Uma consulta do CSV original passa pelo pipeline de treino e pela API e dá as mesmas features."""
    raw = pd.DataFrame(
        [
            {
                "PatientId": 1.0,
                "AppointmentID": 1,
                "Gender": "F",
                "ScheduledDay": "2016-04-29T18:38:08Z",
                "AppointmentDay": "2016-05-02T00:00:00Z",
                "Age": 30,
                "Neighbourhood": "CENTRO",
                "Scholarship": 0,
                "Hipertension": 1,
                "Diabetes": 0,
                "Alcoholism": 0,
                "Handcap": 1,
                "SMS_received": 1,
                "No-show": "No",
            }
        ]
    )
    X, _ = mlops.train.engineer_features(mlops.pipeline.transform_data(raw))
    api = features.build_features(
        PATIENT, date(2016, 5, 2), True, datetime(2016, 4, 29, 18, 38, 8, tzinfo=UTC), [], 0.0
    )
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


def test_lote_igual_a_uma_consulta_de_cada_vez():
    """build_features_batch (jobs em lote) dá o mesmo que build_features (API), linha a linha."""
    rng = np.random.default_rng(0)
    rows = []
    for _ in range(50):
        scheduled_at = SCHEDULED_AT + timedelta(days=int(rng.integers(0, 60)), hours=int(rng.integers(0, 23)))
        rows.append(
            dict(
                patient=dict(
                    PATIENT,
                    age=int(rng.integers(0, 110)),
                    gender=str(rng.choice(["F", "M"])),
                    scholarship=bool(rng.integers(0, 2)),
                ),
                appointment_day=scheduled_at.date() + timedelta(days=int(rng.integers(0, 45))),
                sms_received=bool(rng.integers(0, 2)),
                scheduled_at=scheduled_at,
                past_no_shows=[bool(x) for x in rng.integers(0, 2, size=int(rng.integers(0, 5)))],
                neighbourhood_risk=float(rng.random()),
            )
        )
    one_by_one = pd.concat([features.build_features(**r) for r in rows], ignore_index=True)
    batch = features.build_features_batch(
        pd.DataFrame(
            [
                {
                    **{k: r["patient"][k] for k in features.PATIENT_FIELDS},
                    "sms_received": r["sms_received"],
                    "scheduled_at": r["scheduled_at"],
                    "appointment_day": r["appointment_day"],
                    "past_appointments": len(r["past_no_shows"]),
                    "past_noshows": sum(r["past_no_shows"]),
                    "neighbourhood_risk": r["neighbourhood_risk"],
                }
                for r in rows
            ]
        )
    )
    pd.testing.assert_frame_equal(batch, one_by_one)


def test_lote_mantem_o_indice():
    df = pd.DataFrame(
        [
            {
                **PATIENT,
                "sms_received": True,
                "scheduled_at": SCHEDULED_AT,
                "appointment_day": date(2016, 5, 2),
                "past_appointments": 0,
                "past_noshows": 0,
                "neighbourhood_risk": 0.2,
            }
        ]
        * 3,
        index=[10, 20, 30],
    )
    assert list(features.build_features_batch(df).index) == [10, 20, 30]


def test_risco_suavizado():
    assert features.smoothed_risk(15, 30, 0.4, 20) == pytest.approx((15 + 20 * 0.4) / (30 + 20))
    # Sem consultas fica na taxa global; funciona também com colunas
    assert features.smoothed_risk(0, 0, 0.4, 20) == pytest.approx(0.4)
    col = features.smoothed_risk(pd.Series([0, 10]), pd.Series([0, 10]), 0.2, 20)
    assert col.tolist() == pytest.approx([0.2, (10 + 4) / 30])
