"""Job Spark de métricas (spark/jobs/event_metrics.py), com um Spark local e eventos em memória em vez do Kafka.

Precisa do PySpark e do Java: sem eles, faz skip. Para correr dentro da imagem do Spark (a partir da raiz):
    docker run --rm --user 0 -v "$PWD:/repo" -w /repo --entrypoint sh noshow-spark:0.4 \\
        -c "pip install -q pytest && python -m pytest --noconftest -p no:cacheprovider tests/spark/test_event_metrics.py"
Usa o modelo de mlops/results/models (faz skip se não estiver treinado).
"""

import shutil
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "spark" / "jobs"))

pytest.importorskip("pyspark")
if not shutil.which("java"):
    pytest.skip("o Spark precisa do Java", allow_module_level=True)

MODELS_DIR = ROOT / "mlops" / "results" / "models"
if not (MODELS_DIR / "model.pkl").exists():
    pytest.skip("falta o modelo treinado em mlops/results/models", allow_module_level=True)

from pyspark.sql import SparkSession  # noqa: E402

import event_metrics as job  # noqa: E402
import monitoring as mon  # noqa: E402
from noshow_shared.events import AppointmentOutcome, AppointmentScheduled  # noqa: E402

TODAY = date(2026, 12, 14)
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
PATIENT = dict(
    gender="F",
    age=40,
    neighbourhood="JARDIM DA PENHA",
    scholarship=False,
    hipertension=False,
    diabetes=False,
    alcoholism=False,
    handcap=0,
)


@pytest.fixture(scope="module")
def spark():
    session = (
        SparkSession.builder.master("local[1]")
        .appName("tests")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    yield session
    session.stop()


def scheduled(appointment_id, *, source="generator", hospital_id=1, patient_id=10, scheduled_at=NOW, lead=3, **extra):
    return AppointmentScheduled(
        source=source,
        hospital_id=hospital_id,
        appointment_id=appointment_id,
        patient_id=patient_id,
        patient=PATIENT,
        scheduled_at=scheduled_at,
        appointment_day=scheduled_at.date() + timedelta(days=lead),
        sms_received=True,
        **extra,
    ).model_dump_json()


def outcome(appointment_id, no_show, recorded_at=NOW):
    return AppointmentOutcome(appointment_id=appointment_id, no_show=no_show, recorded_at=recorded_at).model_dump_json()


def raw(spark, messages, received_at=NOW):
    return spark.createDataFrame([(m, received_at) for m in messages], "json STRING, received_at TIMESTAMP")


# --- leitura ---


def test_marcacoes_validas_uma_vez_cada(spark):
    messages = [scheduled(1), scheduled(1), scheduled(2), "não é json", '{"appointment_id": 3}']
    rows = job.parse_appointments(raw(spark, messages)).collect()
    assert sorted(r.appointment_id for r in rows) == [1, 2]
    row = next(r for r in rows if r.appointment_id == 1)
    assert row.scheduled_at == NOW.replace(tzinfo=None)  # UTC, sem fuso (sessão em UTC)
    assert row.appointment_day == date(2026, 12, 17)
    assert row.gender == "F" and row.neighbourhood == "JARDIM DA PENHA"


def test_fica_o_ultimo_resultado_de_cada_consulta(spark):
    later = NOW + timedelta(hours=2)
    rows = job.parse_outcomes(raw(spark, [outcome(1, True), outcome(1, False, later), outcome(2, True)])).collect()
    assert {r.appointment_id: r.no_show for r in rows} == {1: False, 2: True}


# --- previsões ---


def test_historico_so_com_o_que_se_sabia_na_marcacao(spark):
    t = lambda h: NOW + timedelta(hours=h)  # noqa: E731
    appointments = job.parse_appointments(
        raw(
            spark,
            [
                scheduled(1, scheduled_at=t(0)),  # faltou, resultado às 1h
                scheduled(2, scheduled_at=t(0)),  # veio, resultado às 5h
                scheduled(3, scheduled_at=t(3)),  # marcada às 3h: só sabe da consulta 1
                scheduled(4, scheduled_at=t(3), hospital_id=2),  # outro hospital: não sabe de nada
            ],
        )
    )
    outcomes = job.parse_outcomes(raw(spark, [outcome(1, True, t(1)), outcome(2, False, t(5))]))
    rows = job.add_history(appointments, appointments, outcomes).collect()
    history = {r.appointment_id: (r.past_appointments, r.past_noshows) for r in rows}
    assert history[3] == (1, 1)
    assert history[4] == (0, 0)
    assert history[1] == (0, 0)


def test_pontua_so_o_que_chega_sem_previsao(spark):
    model = mon.load_model(MODELS_DIR)
    appointments = job.parse_appointments(
        raw(
            spark,
            [
                scheduled(
                    1,
                    source="app",
                    hospital_id=0,
                    probability=0.9,
                    model_name="LightGBM_antigo",
                    predicted_no_show=True,
                ),
                scheduled(2),
                scheduled(3, lead=40),
            ],
        )
    )
    outcomes = job.parse_outcomes(raw(spark, [outcome(2, True)]))
    rows = {
        r.appointment_id: r
        for r in job.build_predictions(spark, appointments, outcomes, model, str(MODELS_DIR)).collect()
    }

    assert (rows[1].probability, rows[1].model_name, rows[1].scored_by) == (0.9, "LightGBM_antigo", "app")
    for i in (2, 3):
        assert 0 <= rows[i].probability <= 1
        assert rows[i].model_name == model.name and rows[i].scored_by == "spark"
        assert rows[i].predicted_no_show == (rows[i].probability >= model.threshold)
    assert rows[2].no_show is True and rows[3].no_show is None


# --- métricas ---


def labeled_rows(spark, rows):
    return spark.createDataFrame(rows, "source STRING, probability DOUBLE, predicted_no_show BOOLEAN, no_show BOOLEAN")


def test_matriz_de_confusao_e_rocauc(spark):
    rows = [
        ("generator", 0.9, True, True),
        ("generator", 0.8, True, False),
        ("generator", 0.3, False, True),
        ("generator", 0.1, False, False),
        ("generator", 0.2, False, False),
    ]
    [m] = job.model_metrics(labeled_rows(spark, rows), ["source"]).collect()
    assert (m.n, m.no_shows, m.tp, m.fp, m.fn, m.tn) == (5, 2, 1, 1, 1, 2)
    assert (m.precision, m.recall) == (0.5, 0.5)
    assert m.f1 == pytest.approx(0.5)
    assert m.roc_auc == pytest.approx(mon.roc_auc([r[3] for r in rows], [r[1] for r in rows]))


def test_sem_positivos_nao_divide_por_zero(spark):
    [m] = job.model_metrics(labeled_rows(spark, [("app", 0.1, False, False)]), ["source"]).collect()
    assert m.precision is None and m.recall is None and m.roc_auc is None


# --- drift ---


def test_mesma_distribuicao_sem_drift_e_horas_novas_com_drift(spark):
    base = [scheduled(i, scheduled_at=NOW + timedelta(minutes=i)) for i in range(1, 41)]
    reference = job.parse_appointments(raw(spark, base))
    shifted = [scheduled(100 + i, source="app", scheduled_at=NOW + timedelta(hours=10, minutes=i)) for i in range(40)]
    appointments = job.parse_appointments(raw(spark, base + shifted))
    rows = {(r.source, r.feature): r for r in job.drift(spark, appointments, reference, since=TODAY).collect()}
    assert rows[("generator", "scheduled_hour")].status == "estável"
    assert rows[("app", "scheduled_hour")].status == "drift"
    assert rows[("app", "age_group")].psi == pytest.approx(0)


def test_drift_conta_as_marcacoes_pela_chegada_e_nao_pela_data(spark):
    """O gerador data as marcações até 7 dias atrás: todas as que chegaram na janela contam, e só essas."""
    week = [scheduled(i, scheduled_at=NOW - timedelta(days=1 + i % 7)) for i in range(1, 71)]
    since = TODAY - timedelta(days=6)
    reference = job.parse_appointments(raw(spark, week))
    old = raw(spark, [scheduled(100 + i) for i in range(50)], received_at=NOW - timedelta(days=8))
    appointments = job.parse_appointments(raw(spark, week).unionByName(old))
    rows = {r.feature: r for r in job.drift(spark, appointments, reference, since=since).collect()}
    assert rows["scheduled_weekday"].n_current == 70
    assert rows["scheduled_weekday"].psi == pytest.approx(0)
    assert rows["appointment_weekday"].psi == pytest.approx(0)


def test_dataset_de_referencia_tem_as_colunas_do_perfil(spark):
    reference = job.read_reference(spark, str(ROOT / "mlops" / "assets" / "appointments_dataset.csv"))
    assert reference.count() > 110_000
    profile = job.input_profile(reference).select(*job.DRIFT_FEATURES).where("age_group IS NULL").count()
    assert profile == 0


# --- tudo junto ---


def test_run_escreve_os_quatro_parquet(spark, tmp_path):
    messages = [scheduled(i, patient_id=i, lead=i % 5) for i in range(1, 31)]
    outcomes = [outcome(i, i % 3 == 0) for i in range(1, 21)]
    results = job.run(
        spark,
        raw(spark, messages),
        raw(spark, outcomes),
        models_dir=str(MODELS_DIR),
        reference_path=str(ROOT / "mlops" / "assets" / "appointments_dataset.csv"),
        output=str(tmp_path),
        window_days=7,
        min_labeled=10,
        tolerance=0.05,
        today=TODAY,
    )
    for name in ("predictions", "metrics_daily", "metrics_window", "drift"):
        assert spark.read.parquet(str(tmp_path / name)).count() == results[name].count() > 0
    window = {(r.source, r.hospital_id): r for r in results["metrics_window"].collect()}
    total = window[("generator", None)]
    assert total.n == 20 and total.status in {"ok", "degradado"}
    assert total.reference_roc_auc == mon.load_model(MODELS_DIR).reference["roc_auc"]
