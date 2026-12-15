"""Publicador de eventos do backend (backend/src/core/events.py), com um produtor Kafka falso."""

import json
import logging
from datetime import UTC, date, datetime

import pytest

from core.events import KafkaPublisher, NullPublisher, create_publisher
from noshow_shared.events import AppointmentScheduled

EVENT = AppointmentScheduled(
    source="app",
    hospital_id=0,
    appointment_id=10,
    patient_id=7,
    patient=dict(
        gender="F",
        age=30,
        neighbourhood="CENTRO",
        scholarship=False,
        hipertension=False,
        diabetes=False,
        alcoholism=False,
        handcap=0,
    ),
    scheduled_at=datetime(2027, 1, 4, 9, 0, tzinfo=UTC),
    appointment_day=date(2027, 1, 11),
    sms_received=True,
    probability=0.61,
    model_name="LightGBM_20261214",
    predicted_no_show=True,
)


class FakeProducer:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.produced = []
        self.polls = 0
        self.flushed = None

    def produce(self, topic, key=None, value=None, on_delivery=None):
        if self.error:
            raise self.error
        self.produced.append((topic, key, value, on_delivery))

    def poll(self, timeout):
        self.polls += 1

    def flush(self, timeout):
        self.flushed = timeout


class FakeMessage:
    def topic(self):
        return "appointments"


def test_publica_o_evento_em_json_com_a_chave():
    producer = FakeProducer()
    KafkaPublisher(producer).publish("appointments", "0", EVENT)
    [(topic, key, value, _)] = producer.produced
    assert (topic, key) == ("appointments", b"0")
    assert AppointmentScheduled.model_validate_json(value) == EVENT
    assert json.loads(value)["model_name"] == "LightGBM_20261214"
    assert producer.polls == 1  # trata as confirmações sem bloquear


@pytest.mark.parametrize("error", [BufferError("fila cheia"), RuntimeError("KafkaException")])
def test_falha_do_produtor_nao_propaga(error, caplog):
    with caplog.at_level(logging.ERROR):
        KafkaPublisher(FakeProducer(error)).publish("appointments", "0", EVENT)
    assert "não publicado" in caplog.text


def test_entrega_falhada_fica_no_log(caplog):
    producer = FakeProducer()
    KafkaPublisher(producer).publish("appointments", "0", EVENT)
    on_delivery = producer.produced[0][3]
    with caplog.at_level(logging.WARNING):
        on_delivery("broker em baixo", FakeMessage())
        on_delivery(None, FakeMessage())  # entregue: não regista nada
    assert caplog.text.count("Evento perdido") == 1


def test_close_envia_o_que_esta_na_fila():
    producer = FakeProducer()
    KafkaPublisher(producer).close(timeout=2)
    assert producer.flushed == 2


@pytest.mark.parametrize("servers", [None, ""])
def test_sem_servidores_nao_publica(servers):
    publisher = create_publisher(servers)
    assert isinstance(publisher, NullPublisher) and publisher.enabled is False
    publisher.publish("appointments", "0", EVENT)
