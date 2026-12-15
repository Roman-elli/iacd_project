"""Gerador de consultas: reproduz o dataset real no Kafka como se viesse de outros hospitais.

Cada linha do CSV passa a ser uma marcação publicada agora no tópico appointments (source="generator", hospital
1..N), com a mesma antecedência entre marcação e consulta que tinha em 2016. A marcação fica datada no instante mais
recente com o dia da semana e a hora da original (nos últimos 7 dias): assim a hora e os dias da semana seguem a
distribuição do treino, e o drift (PSI) do job de métricas não acusa uma mudança que não existe (issue #39). O resultado real da linha (falta ou
presença) sai no tópico appointment-outcomes quando a consulta "acontece": com o tempo comprimido, cada dia de
antecedência dura --seconds-per-day segundos. As linhas saem por ordem aleatória; acabado o CSV, recomeça.

Uso (as opções também vêm de variáveis de ambiente, ver --help):
    python generator.py                                              # contínuo
    python generator.py --rate 0 --limit 5000 --seconds-per-day 0    # carga rápida: 5000 consultas e resultados, e sai
"""

import argparse
import heapq
import logging
import os
import signal
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from noshow_shared.events import (
    TOPIC_APPOINTMENTS,
    TOPIC_OUTCOMES,
    AppointmentOutcome,
    AppointmentScheduled,
    PatientData,
)

logger = logging.getLogger("generator")

# No repositório: mlops/assets. Na imagem, DATASET_PATH aponta para a cópia em /app/data.
REPO_DATASET = Path(__file__).resolve().parent.parent.parent / "mlops" / "assets" / "appointments_dataset.csv"

# Ids das consultas do gerador: hospital × 10^16 + (instante de arranque em ms × 1000) + contador.
# Ficam acima de 10^16, longe dos ids da BD (hospital 0), e um reinício não repete ids (desde que se publiquem
# menos de 1000 consultas por milissegundo).
ID_OFFSET = 10**16


def scheduled_at_for(now: datetime, weekday: int, time_of_day) -> datetime:
    """
    O instante mais recente, até now, com este dia da semana (0 = segunda) e esta hora (UTC, como no dataset).
    Fica nos últimos 7 dias e nunca no futuro: o job de métricas só usa no histórico os resultados conhecidos antes
    da marcação.
    """
    days_back = (now.weekday() - weekday) % 7
    at = datetime.combine(now.date() - timedelta(days=days_back), time_of_day, tzinfo=UTC)
    return at if at <= now else at - timedelta(days=7)


def load_dataset(path) -> list:
    """Linhas do CSV prontas a publicar. Tira as que os eventos (e o treino) não aceitam."""
    df = pd.read_csv(path)
    scheduled = pd.to_datetime(df["ScheduledDay"], utc=True)
    appointment = pd.to_datetime(df["AppointmentDay"], utc=True)
    lead_days = (appointment.dt.normalize() - scheduled.dt.normalize()).dt.days
    valid = (
        (df["PatientId"] % 1 == 0)
        & (df["PatientId"] > 0)
        & df["Age"].between(0, 120)
        & df["Handcap"].between(0, 4)
        & df["Gender"].isin(["F", "M"])
        & (lead_days >= 0)
    )
    logger.info(
        "Dataset: %d linhas, %d ignoradas (id não inteiro, idade inválida ou consulta antes da marcação)",
        len(df),
        (~valid).sum(),
    )
    rows = pd.DataFrame(
        {
            "patient_id": df["PatientId"].astype("int64"),
            "gender": df["Gender"],
            "age": df["Age"],
            "neighbourhood": df["Neighbourhood"],
            "scholarship": df["Scholarship"].astype(bool),
            "hipertension": df["Hipertension"].astype(bool),
            "diabetes": df["Diabetes"].astype(bool),
            "alcoholism": df["Alcoholism"].astype(bool),
            "handcap": df["Handcap"],
            "sms_received": df["SMS_received"].astype(bool),
            "lead_days": lead_days,
            "scheduled_weekday": scheduled.dt.weekday,
            "scheduled_time": scheduled.dt.time,
            "no_show": df["No-show"] == "Yes",
        }
    )[valid]
    # astype(object): tipos Python em vez de numpy, que o pydantic valida sem conversões
    return list(rows.astype(object).itertuples(index=False))


def utc_now() -> datetime:
    return datetime.now(UTC)


class Replayer:
    """Publica marcações e, quando chega a altura de cada uma, o seu resultado. Não sabe nada do Kafka nem do relógio."""

    def __init__(
        self,
        rows: list,
        publish,
        *,
        hospitals: int,
        seconds_per_day: float,
        seed: int | None = None,
        now=utc_now,
        start_ms: int | None = None,
    ):
        if not rows:
            raise ValueError("O dataset não tem linhas válidas")
        self._rows = rows
        self._publish = publish
        self._hospitals = hospitals
        self._seconds_per_day = seconds_per_day
        self._rng = np.random.default_rng(seed)
        self._now = now
        self._id_base = (start_ms if start_ms is not None else int(time.time() * 1000)) * 1000
        self._seq = 0
        self._order = iter(())
        self._pending = []  # heap de (quando sai, appointment_id, hospital_id, no_show)
        self.scheduled = 0
        self.outcomes = 0

    @property
    def pending(self) -> int:
        return len(self._pending)

    def next_due(self) -> float | None:
        return self._pending[0][0] if self._pending else None

    def _next_row(self):
        index = next(self._order, None)
        if index is None:  # acabou uma volta ao dataset (ou é a primeira): nova ordem aleatória
            self._order = iter(self._rng.permutation(len(self._rows)).tolist())
            index = next(self._order)
        return self._rows[index]

    def schedule_next(self, t: float) -> AppointmentScheduled:
        """Publica a próxima marcação (no instante t do relógio) e agenda o seu resultado."""
        row = self._next_row()
        hospital_id = int(self._rng.integers(1, self._hospitals + 1))
        appointment_id = hospital_id * ID_OFFSET + self._id_base + self._seq
        self._seq += 1
        scheduled_at = scheduled_at_for(self._now(), row.scheduled_weekday, row.scheduled_time)
        event = AppointmentScheduled(
            source="generator",
            hospital_id=hospital_id,
            appointment_id=appointment_id,
            patient_id=row.patient_id,
            patient=PatientData(
                gender=row.gender,
                age=row.age,
                neighbourhood=row.neighbourhood,
                scholarship=row.scholarship,
                hipertension=row.hipertension,
                diabetes=row.diabetes,
                alcoholism=row.alcoholism,
                handcap=row.handcap,
            ),
            scheduled_at=scheduled_at,
            appointment_day=scheduled_at.date() + timedelta(days=row.lead_days),
            sms_received=row.sms_received,
        )
        self._publish(TOPIC_APPOINTMENTS, str(hospital_id), event)
        heapq.heappush(
            self._pending, (t + row.lead_days * self._seconds_per_day, appointment_id, hospital_id, row.no_show)
        )
        self.scheduled += 1
        return event

    def publish_due(self, t: float) -> int:
        """Publica os resultados das consultas que já "aconteceram" no instante t."""
        count = 0
        while self._pending and self._pending[0][0] <= t:
            _, appointment_id, hospital_id, no_show = heapq.heappop(self._pending)
            self._publish(
                TOPIC_OUTCOMES,
                str(hospital_id),
                AppointmentOutcome(appointment_id=appointment_id, no_show=no_show, recorded_at=self._now()),
            )
            count += 1
        self.outcomes += count
        return count


def run(
    replayer: Replayer,
    *,
    rate: float,
    limit: int | None = None,
    should_stop=lambda: False,
    poll=lambda: None,
    clock=time.monotonic,
    sleep=time.sleep,
    log_every: float = 60.0,
) -> None:
    """Ciclo principal: `rate` marcações por segundo (0 = sem pausa) até `limit` (None = sem fim).

    Com limit, espera pelos resultados pendentes antes de sair. Pára quando should_stop() for verdadeiro
    (SIGTERM do Kubernetes); os resultados ainda pendentes perdem-se, como consultas que ninguém registou.
    """
    interval = 1 / rate if rate > 0 else 0.0
    next_at = last_log = clock()
    while not should_stop():
        t = clock()
        replayer.publish_due(t)
        finished = limit is not None and replayer.scheduled >= limit
        if finished and not replayer.pending:
            break
        if not finished and t >= next_at:
            replayer.schedule_next(t)
            next_at += interval
            if next_at < t - 1:  # atrasado mais de 1 s (Kafka lento): retomar o ritmo, sem rajada para compensar
                next_at = t + interval
        poll()
        if t - last_log >= log_every:
            logger.info(
                "%d marcações e %d resultados publicados, %d resultados à espera",
                replayer.scheduled,
                replayer.outcomes,
                replayer.pending,
            )
            last_log = t
        wake = [w for w in (None if finished else next_at, replayer.next_due()) if w is not None]
        delay = min(wake) - clock() if wake else 1.0
        if delay > 0:
            sleep(min(delay, 1.0))  # no máximo 1 s, para ver o pedido de paragem a tempo
    logger.info(
        "Fim: %d marcações e %d resultados publicados, %d resultados não publicados",
        replayer.scheduled,
        replayer.outcomes,
        replayer.pending,
    )


class KafkaSink:
    """Publica no Kafka. Ao contrário do backend, não deita eventos fora: se a fila encher, espera."""

    def __init__(self, producer):
        self.producer = producer
        self.failed = 0

    def publish(self, topic: str, key: str, event) -> None:
        value = event.model_dump_json().encode()
        while True:
            try:
                self.producer.produce(topic, key=key.encode(), value=value, on_delivery=self._on_delivery)
                break
            except BufferError:  # fila local cheia (Kafka lento ou em baixo): esvaziar um pouco e tentar outra vez
                self.producer.poll(1)
        self.producer.poll(0)

    def poll(self) -> None:
        self.producer.poll(0)

    def _on_delivery(self, err, msg) -> None:
        if err is not None:
            self.failed += 1
            logger.warning("Evento perdido no tópico %s: %s", msg.topic(), err)

    def close(self, timeout: float = 30.0) -> int:
        """Envia o que está na fila. Devolve quantas mensagens ficaram por enviar."""
        return self.producer.flush(timeout)


def create_sink(bootstrap_servers: str) -> KafkaSink:
    from confluent_kafka import Producer

    return KafkaSink(
        Producer(
            {
                "bootstrap.servers": bootstrap_servers,
                "client.id": "noshow-generator",
                "acks": "all",
                "enable.idempotence": True,
                "linger.ms": 50,  # junta mensagens em lotes...
                "compression.type": "lz4",  # ...e comprime-os: o JSON ocupa bem menos no disco do broker
            }
        )
    )


def parse_args(argv=None) -> argparse.Namespace:
    env = os.environ.get
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--bootstrap-servers", default=env("KAFKA_BOOTSTRAP_SERVERS"), help="Kafka (KAFKA_BOOTSTRAP_SERVERS)"
    )
    parser.add_argument("--dataset", default=env("DATASET_PATH") or str(REPO_DATASET), help="CSV (DATASET_PATH)")
    parser.add_argument(
        "--hospitals",
        type=int,
        default=int(env("GENERATOR_HOSPITALS", "7")),
        help="hospitais simulados, com ids 1..N; o 0 é o da app (GENERATOR_HOSPITALS, 7)",
    )
    parser.add_argument(
        "--rate",
        type=float,
        default=float(env("GENERATOR_RATE", "2")),
        help="marcações por segundo, 0 = sem pausa (GENERATOR_RATE, 2)",
    )
    parser.add_argument(
        "--seconds-per-day",
        type=float,
        default=float(env("GENERATOR_SECONDS_PER_DAY", "10")),
        help="segundos reais por dia de antecedência até sair o resultado " "(GENERATOR_SECONDS_PER_DAY, 10)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=int(env("GENERATOR_LIMIT")) if env("GENERATOR_LIMIT") else None,
        help="parar depois de N marcações (GENERATOR_LIMIT; sem ele, não pára)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=int(env("GENERATOR_SEED")) if env("GENERATOR_SEED") else None,
        help="semente da ordem das linhas e dos hospitais (GENERATOR_SEED)",
    )
    args = parser.parse_args(argv)
    if not args.bootstrap_servers:
        parser.error("falta o Kafka: --bootstrap-servers ou KAFKA_BOOTSTRAP_SERVERS")
    if not 1 <= args.hospitals <= 99:
        parser.error("--hospitals tem de estar entre 1 e 99")
    if args.rate < 0 or args.seconds_per_day < 0 or (args.limit is not None and args.limit < 1):
        parser.error("--rate e --seconds-per-day não podem ser negativos; --limit tem de ser pelo menos 1")
    return args


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args(argv)

    stop = False

    def request_stop(signum, frame):
        nonlocal stop
        logger.info("Sinal %s recebido: a parar", signum)
        stop = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    rows = load_dataset(args.dataset)
    sink = create_sink(args.bootstrap_servers)
    replayer = Replayer(
        rows, sink.publish, hospitals=args.hospitals, seconds_per_day=args.seconds_per_day, seed=args.seed
    )
    logger.info(
        "A publicar em %s: %s, %d hospitais, %g s por dia de antecedência, limite %s",
        args.bootstrap_servers,
        f"{args.rate:g} marcações/s" if args.rate else "sem pausa",
        args.hospitals,
        args.seconds_per_day,
        args.limit or "nenhum",
    )
    run(replayer, rate=args.rate, limit=args.limit, should_stop=lambda: stop, poll=sink.poll)
    left = sink.close()
    if left or sink.failed:
        logger.warning("%d eventos por enviar e %d perdidos", left, sink.failed)


if __name__ == "__main__":
    main()
