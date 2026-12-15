import pandas as pd


def raw_rows(*rows):
    """Linhas no formato do CSV original. Cada row: (patient, scheduled, appointment, no_show[, age])."""
    data = []
    for i, (patient, scheduled, appointment, no_show, *age) in enumerate(rows):
        data.append(
            {
                "PatientId": float(patient),
                "AppointmentID": i,
                "Gender": "F",
                "ScheduledDay": scheduled,
                "AppointmentDay": appointment,
                "Age": age[0] if age else 30,
                "Neighbourhood": "CENTRO",
                "Scholarship": 0,
                "Hipertension": 0,
                "Diabetes": 0,
                "Alcoholism": 0,
                "Handcap": 0,
                "SMS_received": 1,
                "No-show": no_show,
            }
        )
    return pd.DataFrame(data)


def test_target_passa_a_booleano(mlops):
    df = mlops.pipeline.transform_data(
        raw_rows(
            (1, "2016-04-29T10:00:00Z", "2016-04-29T00:00:00Z", "Yes"),
            (2, "2016-04-29T10:00:00Z", "2016-04-29T00:00:00Z", "No"),
        )
    )
    assert df["No-show"].tolist() == [True, False]


def test_waiting_days_conta_dias_de_calendario(mlops):
    # Marcada às 23:59 do dia 28 para o dia 29: 1 dia de espera, apesar de serem minutos
    df = mlops.pipeline.transform_data(raw_rows((1, "2016-04-28T23:59:00Z", "2016-04-29T00:00:00Z", "No")))
    assert df["WaitingDays"].iloc[0] == 1


def test_remove_tempos_de_espera_negativos(mlops):
    df = mlops.pipeline.transform_data(
        raw_rows(
            (1, "2016-04-29T10:00:00Z", "2016-04-28T00:00:00Z", "No"),
            (2, "2016-04-29T10:00:00Z", "2016-04-29T00:00:00Z", "No"),
        )
    )
    assert df["PatientId"].tolist() == [2.0]


def test_cria_features_temporais_e_remove_appointment_id(mlops):
    df = mlops.pipeline.transform_data(raw_rows((1, "2016-04-29T18:38:08Z", "2016-05-02T00:00:00Z", "No")))
    row = df.iloc[0]
    assert (row["ScheduledHour"], row["ScheduledDayOfWeek"], row["AppointmentDayOfWeek"], row["AppointmentMonth"]) == (
        18,
        4,
        0,
        5,
    )
    assert "AppointmentID" not in df.columns


def test_remove_idades_negativas(mlops):
    # Age=-1 existe no dataset; o database/load_data.py também remove estas linhas
    df = mlops.pipeline.transform_data(raw_rows((1, "2016-04-29T10:00:00Z", "2016-04-29T00:00:00Z", "No", -1)))
    assert df.empty
