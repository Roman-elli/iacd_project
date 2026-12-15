from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from domain.schemas import AppointmentData, NewAppointmentRequest, PatientData

VALID_PATIENT = dict(
    gender="F",
    age=30,
    neighbourhood="CENTRO",
    scholarship=False,
    hipertension=True,
    diabetes=False,
    alcoholism=False,
    handcap=0,
)
VALID_APPOINTMENT = dict(appointment_day="2030-01-15", sms_received=True)


def test_patient_valido():
    p = PatientData(**VALID_PATIENT)
    assert p.gender == "F" and p.age == 30


@pytest.mark.parametrize(
    "field,value",
    [
        ("gender", "X"),
        ("gender", "f"),
        ("gender", "FM"),
        ("age", -1),
        ("age", 121),
        ("handcap", -1),
        ("handcap", 5),
        ("neighbourhood", "   "),
        ("neighbourhood", "X" * 101),
    ],
)
def test_patient_rejeita_valores_fora_do_dominio(field, value):
    with pytest.raises(ValidationError):
        PatientData(**{**VALID_PATIENT, field: value})


def test_bairro_e_normalizado():
    assert PatientData(**{**VALID_PATIENT, "neighbourhood": "  jardim da penha "}).neighbourhood == "JARDIM DA PENHA"


def test_appointment_converte_data():
    a = AppointmentData(**VALID_APPOINTMENT)
    assert a.appointment_day == date(2030, 1, 15)


def test_consulta_hoje_e_aceite_e_ontem_nao():
    today = datetime.now(UTC).date()
    assert AppointmentData(appointment_day=today, sms_received=False).appointment_day == today
    with pytest.raises(ValidationError, match="passado"):
        AppointmentData(appointment_day=today - timedelta(days=1), sms_received=False)


def test_created_by_do_pedido_e_ignorado():
    a = AppointmentData(**VALID_APPOINTMENT, created_by="qualquer coisa")
    assert not hasattr(a, "created_by")


def test_request_paciente_existente_sem_patient_data():
    req = NewAppointmentRequest(patient_id=1, is_new_patient=False, appointment_data=VALID_APPOINTMENT)
    assert req.patient_data is None


def test_request_paciente_novo_exige_patient_data():
    with pytest.raises(ValidationError, match="patient_data é obrigatório"):
        NewAppointmentRequest(patient_id=1, is_new_patient=True, appointment_data=VALID_APPOINTMENT)


@pytest.mark.parametrize("patient_id", [0, -5, 2**63])
def test_patient_id_dentro_do_bigint_positivo(patient_id):
    with pytest.raises(ValidationError):
        NewAppointmentRequest(patient_id=patient_id, is_new_patient=False, appointment_data=VALID_APPOINTMENT)
