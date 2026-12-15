"""Eventos do Kafka (noshow_shared.events): o que o backend e o gerador publicam."""

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from noshow_shared.events import AppointmentOutcome, AppointmentScheduled, PatientData

PATIENT = dict(
    gender="F",
    age=62,
    neighbourhood=" jardim da penha ",
    scholarship=False,
    hipertension=True,
    diabetes=False,
    alcoholism=False,
    handcap=0,
)
SCHEDULED = dict(
    source="generator",
    hospital_id=7,
    appointment_id=900123,
    patient_id=4411,
    patient=PATIENT,
    scheduled_at=datetime(2027, 3, 2, 9, 14, tzinfo=UTC),
    appointment_day=date(2027, 3, 9),
    sms_received=True,
)


def test_ida_e_volta_em_json():
    event = AppointmentScheduled(**SCHEDULED)
    assert AppointmentScheduled.model_validate_json(event.model_dump_json()) == event
    outcome = AppointmentOutcome(appointment_id=900123, no_show=False, recorded_at=datetime.now(UTC))
    assert AppointmentOutcome.model_validate_json(outcome.model_dump_json()) == outcome


def test_gerador_publica_sem_previsao_e_bairro_normalizado():
    event = AppointmentScheduled(**SCHEDULED)
    assert event.probability is None
    assert event.patient.neighbourhood == "JARDIM DA PENHA"


def test_cada_evento_tem_id_proprio():
    assert AppointmentScheduled(**SCHEDULED).event_id != AppointmentScheduled(**SCHEDULED).event_id


def test_api_usa_o_mesmo_paciente_que_os_eventos():
    from domain.schemas import PatientData as ApiPatientData

    assert ApiPatientData is PatientData


@pytest.mark.parametrize(
    "change",
    [
        {"source": "outro"},
        {"probability": 1.5},
        {"scheduled_at": datetime(2027, 3, 2, 9, 14)},  # sem fuso horário
        {"patient": dict(PATIENT, age=-1)},
        {"patient_id": 0},
    ],
)
def test_eventos_invalidos_sao_rejeitados(change):
    with pytest.raises(ValidationError):
        AppointmentScheduled(**{**SCHEDULED, **change})
