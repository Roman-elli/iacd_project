import pandas as pd
import pytest

import load_data
from support.helpers import PROJECT_ROOT

PROCESSED_CSV = PROJECT_ROOT / "mlops" / "data" / "processed_appointments.csv"


def processed_rows(*rows):
    """Linhas no formato do processed_appointments.csv: (patient, appointment_day, age, no_show)."""
    return pd.DataFrame(
        [
            {
                "PatientId": patient,
                "Gender": "F",
                "ScheduledDay": f"{day} 08:00:00+00:00",
                "AppointmentDay": f"{day} 00:00:00+00:00",
                "Age": age,
                "Neighbourhood": "CENTRO",
                "Scholarship": 0,
                "Hipertension": 1,
                "Diabetes": 0,
                "Alcoholism": 0,
                "Handcap": 0,
                "SMS_received": 1,
                "No-show": no_show,
            }
            for patient, day, age, no_show in rows
        ]
    )


def test_clean_remove_ids_nao_inteiros_e_idades_negativas():
    df = load_data.clean(
        processed_rows(
            (1.0, "2016-04-29", 30, False),
            (1.5, "2016-04-29", 30, False),
            (2.0, "2016-04-29", -1, False),
        )
    )
    assert df["PatientId"].tolist() == [1]
    assert df["PatientId"].dtype == "int64"


def test_build_patients_um_por_paciente_com_a_idade_mais_recente():
    df = load_data.clean(
        processed_rows(
            (1.0, "2016-05-10", 31, False),
            (1.0, "2016-04-01", 30, False),
            (2.0, "2016-04-01", 50, True),
        )
    )
    patients = load_data.build_patients(df).set_index("patient_id")
    assert list(patients.columns) == load_data.PATIENT_COLUMNS[1:]
    assert patients.loc[1, "age"] == 31
    assert patients["hipertension"].dtype == bool


def test_build_appointments_converte_datas_e_booleanos():
    appts = load_data.build_appointments(load_data.clean(processed_rows((1.0, "2016-04-29", 30, True))))
    row = appts.iloc[0]
    assert list(appts.columns) == load_data.APPOINTMENT_COLUMNS
    assert row["appointment_day"] == "2016-04-29"
    assert row["no_show"] is True or row["no_show"] == True  # noqa: E712 (numpy bool)


def test_csv_path_existe():
    assert load_data.CSV_PATH.exists()


@pytest.mark.skipif(not PROCESSED_CSV.exists(), reason="CSV processado não existe")
def test_dados_reais_respeitam_as_restricoes_do_schema():
    df = load_data.clean(pd.read_csv(PROCESSED_CSV))
    patients = load_data.build_patients(df)
    appts = load_data.build_appointments(df)

    assert patients["patient_id"].is_unique
    assert patients["gender"].isin(["F", "M"]).all()
    assert (patients["age"] >= 0).all()
    assert patients["handcap"].between(0, 4).all()
    assert patients["neighbourhood"].str.len().max() <= 100
    assert appts["patient_id"].isin(patients["patient_id"]).all()
    # CHECK (appointment_day >= scheduled_at::date)
    scheduled = pd.to_datetime(appts["scheduled_at"], utc=True).dt.date
    assert (pd.to_datetime(appts["appointment_day"]).dt.date >= scheduled).all()
    assert appts["no_show"].dtype == bool
