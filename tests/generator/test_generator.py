"""Gerador (generator/src/generator.py): reproduz o dataset no Kafka como consultas de outros hospitais."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

import generator as gen
from noshow_shared.events import TOPIC_APPOINTMENTS, TOPIC_OUTCOMES, AppointmentOutcome, AppointmentScheduled
from support.helpers import PROJECT_ROOT, make_raw_appointments

NOW = datetime(2026, 12, 14, 10, 30, tzinfo=UTC)


@pytest.fixture
def rows(tmp_path):
    path = tmp_path / "appointments.csv"
    make_raw_appointments(n_rows=50).to_csv(path, index=False)
    return gen.load_dataset(path)


class Recorder:
    def __init__(self):
        self.published = []

    def __call__(self, topic, key, event):
        self.published.append((topic, key, event))

    def of(self, topic):
        return [(key, event) for t, key, event in self.published if t == topic]


def make_replayer(rows, publish, **kwargs):
    options = dict(hospitals=3, seconds_per_day=10, seed=0, now=lambda: NOW, start_ms=1_800_000_000_000)
    return gen.Replayer(rows, publish, **{**options, **kwargs})


class FakeClock:
    def __init__(self):
        self.t = 100.0
        self.slept = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        self.slept += seconds


# --- dataset ---


def test_tira_as_linhas_que_os_eventos_nao_aceitam(tmp_path):
    df = make_raw_appointments(n_rows=10)
    df.loc[0, "PatientId"] = 1234.5  # id não inteiro
    df.loc[1, "Age"] = -1
    df.loc[2, "AppointmentDay"] = "2016-03-01T00:00:00Z"  # consulta antes da marcação
    df.loc[2, "ScheduledDay"] = "2016-03-05T08:00:00Z"
    df.to_csv(tmp_path / "a.csv", index=False)
    assert len(gen.load_dataset(tmp_path / "a.csv")) == 7


def test_antecedencia_e_falta_vem_do_csv(tmp_path):
    df = make_raw_appointments(n_rows=1)
    df.loc[0, ["ScheduledDay", "AppointmentDay", "No-show"]] = ["2016-04-29T18:38:08Z", "2016-05-03T00:00:00Z", "Yes"]
    df.to_csv(tmp_path / "a.csv", index=False)
    [row] = gen.load_dataset(tmp_path / "a.csv")
    assert row.lead_days == 4
    assert row.no_show is True


def test_todas_as_linhas_do_dataset_real_dao_eventos_validos():
    rows = gen.load_dataset(PROJECT_ROOT / "mlops" / "assets" / "appointments_dataset.csv")
    assert len(rows) > 110_000
    recorder = Recorder()
    replayer = make_replayer(rows, recorder)
    for i in range(len(rows)):  # uma volta completa: cada linha uma vez
        replayer.schedule_next(float(i))
    assert len({e.patient_id for _, e in recorder.of(TOPIC_APPOINTMENTS)}) == len({r.patient_id for r in rows})


# --- marcações ---


def test_marcacao_e_do_gerador_e_de_outro_hospital(rows):
    recorder = Recorder()
    event = make_replayer(rows, recorder).schedule_next(0.0)
    [(key, published)] = recorder.of(TOPIC_APPOINTMENTS)
    assert published is event
    assert event.source == "generator"
    assert 1 <= event.hospital_id <= 3
    assert key == str(event.hospital_id)
    assert event.probability is None and event.model_name is None
    assert NOW - timedelta(days=7) < event.scheduled_at <= NOW
    assert AppointmentScheduled.model_validate_json(event.model_dump_json()) == event


def test_dia_da_consulta_mantem_a_antecedencia_do_dataset(tmp_path):
    df = make_raw_appointments(n_rows=3)
    df["PatientId"] = [1e6, 2e6, 3e6]
    df["ScheduledDay"] = "2016-04-29T18:38:08Z"
    df["AppointmentDay"] = ["2016-04-29T00:00:00Z", "2016-05-03T00:00:00Z", "2016-05-29T00:00:00Z"]
    df.to_csv(tmp_path / "a.csv", index=False)
    replayer = make_replayer(gen.load_dataset(tmp_path / "a.csv"), Recorder())
    events = [replayer.schedule_next(float(i)) for i in range(3)]
    # Marcação original sexta às 18:38 -> a sexta mais recente antes de NOW (segunda, 14/12) à mesma hora
    assert {e.scheduled_at for e in events} == {datetime(2026, 12, 11, 18, 38, 8, tzinfo=UTC)}
    # Antecedência de 0, 4 e 30 dias: o dia da semana da consulta também é o original (sexta, terça e domingo)
    assert {e.patient_id: e.appointment_day for e in events} == {
        1_000_000: date(2026, 12, 11),
        2_000_000: date(2026, 12, 15),
        3_000_000: date(2027, 1, 10),
    }


@pytest.mark.parametrize(
    ("weekday", "hour", "expected"),
    [
        (0, time(9, 0), datetime(2026, 12, 14, 9, 0, tzinfo=UTC)),  # hoje, mais cedo: hoje
        (0, time(11, 0), datetime(2026, 12, 7, 11, 0, tzinfo=UTC)),  # hoje, mais tarde: há uma semana
        (6, time(8, 0), datetime(2026, 12, 13, 8, 0, tzinfo=UTC)),  # domingo: ontem
        (1, time(8, 0), datetime(2026, 12, 8, 8, 0, tzinfo=UTC)),  # terça: há 6 dias
    ],
)
def test_marcacao_no_ultimo_dia_com_o_mesmo_dia_da_semana_e_hora(weekday, hour, expected):
    assert gen.scheduled_at_for(NOW, weekday, hour) == expected


def test_hora_e_dias_da_semana_seguem_o_dataset(tmp_path):
    """Sem isto o PSI da hora e dos dias da semana acusava drift em todas as corridas (issue #39)."""
    df = make_raw_appointments(n_rows=200)
    df.to_csv(tmp_path / "a.csv", index=False)
    rows = gen.load_dataset(tmp_path / "a.csv")
    replayer = make_replayer(rows, Recorder())
    events = [replayer.schedule_next(float(i)) for i in range(len(rows))]

    original = [(r.scheduled_weekday, r.scheduled_time.hour, (r.scheduled_weekday + r.lead_days) % 7) for r in rows]
    generated = [(e.scheduled_at.weekday(), e.scheduled_at.hour, e.appointment_day.weekday()) for e in events]
    assert sorted(generated) == sorted(original)


def test_usa_varios_hospitais(rows):
    recorder = Recorder()
    replayer = make_replayer(rows, recorder, hospitals=4)
    for i in range(40):
        replayer.schedule_next(float(i))
    assert {e.hospital_id for _, e in recorder.of(TOPIC_APPOINTMENTS)} == {1, 2, 3, 4}


def test_cada_volta_ao_dataset_usa_cada_linha_uma_vez(tmp_path):
    df = make_raw_appointments(n_rows=5)
    df["PatientId"] = [1e6, 2e6, 3e6, 4e6, 5e6]
    df.to_csv(tmp_path / "a.csv", index=False)
    recorder = Recorder()
    replayer = make_replayer(gen.load_dataset(tmp_path / "a.csv"), recorder)
    for i in range(10):
        replayer.schedule_next(float(i))
    patients = [e.patient_id for _, e in recorder.of(TOPIC_APPOINTMENTS)]
    assert sorted(patients[:5]) == sorted(patients[5:]) == [1_000_000, 2_000_000, 3_000_000, 4_000_000, 5_000_000]


def test_ids_nao_chocam_com_a_bd_nem_entre_arranques(rows):
    first, second = Recorder(), Recorder()
    a = make_replayer(rows, first, start_ms=1_800_000_000_000)
    b = make_replayer(rows, second, start_ms=1_800_000_000_001)  # reinício 1 ms depois
    for i in range(500):
        a.schedule_next(float(i))
    b.schedule_next(0.0)
    ids = [e.appointment_id for _, e in first.of(TOPIC_APPOINTMENTS) + second.of(TOPIC_APPOINTMENTS)]
    assert len(set(ids)) == len(ids)
    assert min(ids) >= gen.ID_OFFSET
    assert max(ids) <= 2**63 - 1
    assert all(
        i // gen.ID_OFFSET == e.hospital_id for i, (_, e) in zip(ids, first.of(TOPIC_APPOINTMENTS), strict=False)
    )


def test_mesma_semente_mesma_sequencia(rows):
    first, second = Recorder(), Recorder()
    for recorder in (first, second):
        replayer = make_replayer(rows, recorder, seed=42)
        for i in range(10):
            replayer.schedule_next(float(i))
    assert [(e.patient_id, e.hospital_id) for _, e in first.of(TOPIC_APPOINTMENTS)] == [
        (e.patient_id, e.hospital_id) for _, e in second.of(TOPIC_APPOINTMENTS)
    ]


def test_dataset_vazio_e_recusado():
    with pytest.raises(ValueError):
        gen.Replayer([], Recorder(), hospitals=1, seconds_per_day=1)


# --- resultados ---


def test_resultado_sai_quando_a_consulta_acontece(rows):
    recorder = Recorder()
    replayer = make_replayer(rows, recorder, seconds_per_day=10)
    event = replayer.schedule_next(0.0)
    lead = (event.appointment_day - event.scheduled_at.date()).days
    due = lead * 10

    if due > 0:
        assert replayer.publish_due(due - 0.01) == 0
    assert replayer.publish_due(due) == 1

    [(key, outcome)] = recorder.of(TOPIC_OUTCOMES)
    assert key == str(event.hospital_id)
    assert outcome.appointment_id == event.appointment_id
    assert outcome.recorded_at == NOW
    assert AppointmentOutcome.model_validate_json(outcome.model_dump_json()) == outcome
    assert replayer.pending == 0


def test_resultado_e_a_falta_real_da_linha(tmp_path):
    df = make_raw_appointments(n_rows=2)
    df["No-show"] = ["Yes", "No"]
    df["PatientId"] = [1e6, 2e6]
    df.to_csv(tmp_path / "a.csv", index=False)
    recorder = Recorder()
    replayer = make_replayer(gen.load_dataset(tmp_path / "a.csv"), recorder, seconds_per_day=0)
    scheduled = [replayer.schedule_next(0.0), replayer.schedule_next(0.0)]
    replayer.publish_due(0.0)
    no_show_by_id = {o.appointment_id: o.no_show for _, o in recorder.of(TOPIC_OUTCOMES)}
    assert {e.patient_id: no_show_by_id[e.appointment_id] for e in scheduled} == {1_000_000: True, 2_000_000: False}


def test_resultados_saem_por_ordem_do_dia_da_consulta(rows):
    recorder = Recorder()
    replayer = make_replayer(rows, recorder, seconds_per_day=10)
    # marcação i publicada no instante i: o resultado sai em i + antecedência × 10
    due = {replayer.schedule_next(float(i)).appointment_id: i for i in range(30)}
    for _, e in recorder.of(TOPIC_APPOINTMENTS):
        due[e.appointment_id] += (e.appointment_day - e.scheduled_at.date()).days * 10
    replayer.publish_due(10_000.0)
    order = [due[o.appointment_id] for _, o in recorder.of(TOPIC_OUTCOMES)]
    assert len(order) == 30
    assert order == sorted(order)


# --- ciclo principal ---


def test_run_respeita_o_ritmo_e_o_limite(rows):
    clock, recorder = FakeClock(), Recorder()
    replayer = make_replayer(rows, recorder, seconds_per_day=0)
    gen.run(replayer, rate=2, limit=4, clock=clock, sleep=clock.sleep)
    assert len(recorder.of(TOPIC_APPOINTMENTS)) == 4
    assert len(recorder.of(TOPIC_OUTCOMES)) == 4
    assert clock.slept == pytest.approx(1.5)  # 4 marcações a 2/s: em 0, 0,5, 1 e 1,5 s


def test_run_com_limite_espera_pelos_resultados(rows):
    clock, recorder = FakeClock(), Recorder()
    replayer = make_replayer(rows, recorder, seconds_per_day=10)
    gen.run(replayer, rate=0, limit=20, clock=clock, sleep=clock.sleep)
    assert len(recorder.of(TOPIC_OUTCOMES)) == 20
    longest = max((e.appointment_day - e.scheduled_at.date()).days for _, e in recorder.of(TOPIC_APPOINTMENTS))
    assert clock.slept == pytest.approx(longest * 10)


def test_run_para_quando_pedido(rows, caplog):
    clock, recorder = FakeClock(), Recorder()
    replayer = make_replayer(rows, recorder, seconds_per_day=1000)
    calls = iter(range(100))
    with caplog.at_level("INFO"):
        gen.run(replayer, rate=1, should_stop=lambda: next(calls) >= 3, clock=clock, sleep=clock.sleep)
    assert len(recorder.of(TOPIC_APPOINTMENTS)) == 3
    assert "Fim: 3 marcações" in caplog.text


def test_run_atrasado_retoma_o_ritmo_sem_rajada(rows):
    clock, recorder = FakeClock(), Recorder()
    replayer = make_replayer(rows, recorder, seconds_per_day=0)
    times = []

    def publish(topic, key, event):
        recorder(topic, key, event)
        if topic == TOPIC_APPOINTMENTS:
            times.append(clock.t)
            if len(times) == 1:
                clock.t += 5  # a primeira marcação demora 5 s a sair (Kafka lento)

    replayer._publish = publish
    gen.run(replayer, rate=10, limit=20, clock=clock, sleep=clock.sleep)
    gaps = [b - a for a, b in zip(times[1:], times[2:], strict=False)]
    assert gaps == pytest.approx([0.1] * 18)  # depois do atraso, continua a 10/s em vez de despejar 50 de seguida


# --- Kafka ---


class FakeMessage:
    def topic(self):
        return TOPIC_APPOINTMENTS


class FakeProducer:
    def __init__(self, full_times=0):
        self.messages = []
        self.polls = []
        self.full_times = full_times

    def produce(self, topic, key, value, on_delivery):
        if self.full_times:
            self.full_times -= 1
            raise BufferError("Local: Queue full")
        self.messages.append((topic, key, value))
        self.on_delivery = on_delivery

    def poll(self, timeout):
        self.polls.append(timeout)

    def flush(self, timeout):
        return 0


def test_sink_publica_json_com_a_chave_do_hospital(rows):
    producer = FakeProducer()
    sink = gen.KafkaSink(producer)
    event = make_replayer(rows, sink.publish).schedule_next(0.0)
    [(topic, key, value)] = producer.messages
    assert topic == TOPIC_APPOINTMENTS
    assert key == str(event.hospital_id).encode()
    assert AppointmentScheduled.model_validate_json(value) == event


def test_sink_espera_quando_a_fila_esta_cheia(rows):
    producer = FakeProducer(full_times=2)
    sink = gen.KafkaSink(producer)
    make_replayer(rows, sink.publish).schedule_next(0.0)
    assert len(producer.messages) == 1  # nada perdido
    assert producer.polls[:2] == [1, 1]  # esvaziou a fila duas vezes antes de conseguir


def test_sink_conta_os_eventos_perdidos(rows, caplog):
    producer = FakeProducer()
    sink = gen.KafkaSink(producer)
    make_replayer(rows, sink.publish).schedule_next(0.0)
    producer.on_delivery("Message timed out", FakeMessage())
    producer.on_delivery(None, FakeMessage())
    assert sink.failed == 1
    assert "Evento perdido" in caplog.text


# --- opções ---


def test_opcoes_vem_das_variaveis_de_ambiente(monkeypatch):
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
    monkeypatch.setenv("GENERATOR_HOSPITALS", "5")
    monkeypatch.setenv("GENERATOR_RATE", "0.5")
    monkeypatch.setenv("GENERATOR_LIMIT", "100")
    args = gen.parse_args([])
    assert (args.bootstrap_servers, args.hospitals, args.rate, args.limit) == ("kafka:9092", 5, 0.5, 100)
    assert args.seconds_per_day == 10 and args.seed is None


@pytest.mark.parametrize(
    "argv",
    [
        [],  # sem Kafka
        ["--bootstrap-servers", "k:9092", "--hospitals", "0"],
        ["--bootstrap-servers", "k:9092", "--rate", "-1"],
        ["--bootstrap-servers", "k:9092", "--limit", "0"],
    ],
)
def test_opcoes_invalidas(argv, monkeypatch):
    monkeypatch.delenv("KAFKA_BOOTSTRAP_SERVERS", raising=False)
    with pytest.raises(SystemExit):
        gen.parse_args(argv)
