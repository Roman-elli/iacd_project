"""Publicação de eventos no Kafka (noshow_shared.events).

A BD é a fonte de verdade: o evento é publicado depois de a transação acabar e nunca faz falhar o pedido.
Se o Kafka estiver em baixo, o produtor guarda as mensagens em memória e tenta durante message.timeout.ms;
as que não chegarem ficam no log (o Spark perde esses eventos, a consulta não).
"""

import atexit
import logging

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class NullPublisher:
    """Sem KAFKA_BOOTSTRAP_SERVERS (desenvolvimento local, docker compose, testes): não publica nada."""

    enabled = False

    def publish(self, topic: str, key: str, event: BaseModel) -> None:
        pass


class KafkaPublisher:
    enabled = True

    def __init__(self, producer):
        self.producer = producer

    def publish(self, topic: str, key: str, event: BaseModel) -> None:
        try:
            # Assíncrono: produce() só põe a mensagem na fila; poll(0) trata as confirmações já recebidas
            self.producer.produce(
                topic, key=key.encode(), value=event.model_dump_json().encode(), on_delivery=self._on_delivery
            )
            self.producer.poll(0)
        except Exception:
            # BufferError (fila cheia) ou KafkaException: o pedido já foi gravado na BD, por isso só se regista
            logger.exception("Evento não publicado no tópico %s", topic)

    @staticmethod
    def _on_delivery(err, msg) -> None:
        if err is not None:
            logger.warning("Evento perdido no tópico %s: %s", msg.topic(), err)

    def close(self, timeout: float = 5.0) -> None:
        self.producer.flush(timeout)


def create_publisher(bootstrap_servers: str | None) -> NullPublisher | KafkaPublisher:
    if not bootstrap_servers:
        return NullPublisher()

    from confluent_kafka import Producer  # só é preciso quando há Kafka

    publisher = KafkaPublisher(
        Producer(
            {
                "bootstrap.servers": bootstrap_servers,
                "client.id": "noshow-backend",
                "acks": "all",  # confirmado pelo broker antes de contar como entregue
                "enable.idempotence": True,  # as novas tentativas não duplicam mensagens
                "message.timeout.ms": 30000,  # depois disto, a mensagem é dada como perdida (fica no log)
                "linger.ms": 5,
            }
        )
    )
    atexit.register(publisher.close)  # gunicorn a parar: envia o que ainda está na fila
    return publisher
