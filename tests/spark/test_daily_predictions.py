"""Job Spark diário do FR-01 (spark/jobs/daily_predictions.py), com um Spark local e tabelas em memória em vez do
Supabase. A pontuação tem de ser a mesma que o backend daria com o que se sabe hoje (MLEngine + build_features).

Precisa do PySpark e do Java: sem eles, faz skip. Para correr dentro da imagem do Spark (a partir da raiz):
    docker run --rm --user 0 -v "$PWD:/repo" -w /repo --entrypoint sh noshow-spark:0.4 \\
        -c "pip install -q pytest && python -m pytest --noconftest -p no:cacheprovider tests/spark/test_daily_predictions.py"
Usa o modelo de mlops/results/models (faz skip se não estiver treinado).
"""

import shutil
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "spark" / "jobs"))
sys.path.insert(0, str(ROOT / "backend" / "src"))

pytest.importorskip("pyspark")
if not shutil.which("java"):
    pytest.skip("o Spark precisa do Java", allow_module_level=True)

MODELS_DIR = ROOT / "mlops" / "results" / "models"
if not (MODELS_DIR / "model.pkl").exists():
    pytest.skip("falta o modelo treinado em mlops/results/models", allow_module_level=True)

from pyspark.sql import SparkSession  # noqa: E402

import daily_predictions as job  # noqa: E402
import monitoring as mon  # noqa: E402
from core.ml_engine import MLEngine  # noqa: E402
from noshow_shared.features import build_features  # noqa: E402

TODAY = date(2026, 12, 14)
BOOKED = datetime(2026, 12, 10, 9, 30)  # UTC
PATIENTS = {
    10: dict(
        gender="F",
        age=40,
        neighbourhood=" Jardim da Penha",
        scholarship=False,
        hipertension=True,
        diabetes=False,
        alcoholism=False,
        handcap=0,
    ),
    11: dict(
        gender="M",
        age=30,
        neighbourhood="CENTRO",
        scholarship=True,
        hipertension=False,
        diabetes=False,
        alcoholism=False,
        handcap=0,
    ),
    12: dict(
        gender="F",
        age=20,
        neighbourhood="BAIRRO NOVO",
        scholarship=False,
        hipertension=False,
        diabetes=True,
        alcoholism=False,
        handcap=1,
    ),
}
# (appointment_id, patient_id, appointment_day, no_show)
APPOINTMENTS = [
    (1, 10, date(2026, 12, 1), True),
    (2, 10, date(2026, 12, 5), False),
    (3, 11, date(2026, 12, 3), True),
    (4, 11, date(2026, 12, 4), False),
    (5, 11, date(2026, 12, 6), False),
    (10, 10, date(2026, 12, 20), None),  # futura: a pontuar
    (11, 12, TODAY, None),  # hoje: a pontuar
    (12, 11, date(2026, 12, 13), None),  # já passou, sem resultado: não se pontua
]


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


def tables(spark, appointments=APPOINTMENTS, predictions=((10, 0.11, "LightGBM_antigo"),)):
    return {
        "appointments": spark.createDataFrame(
            [(i, p, BOOKED, day, True, no_show) for i, p, day, no_show in appointments],
            "appointment_id BIGINT, patient_id BIGINT, scheduled_at TIMESTAMP, appointment_day DATE, "
            "sms_received BOOLEAN, no_show BOOLEAN",
        ),
        "patients": spark.createDataFrame(
            [(i, *p.values()) for i, p in PATIENTS.items()],
            "patient_id BIGINT, gender STRING, age SMALLINT, neighbourhood STRING, scholarship BOOLEAN, "
            "hipertension BOOLEAN, diabetes BOOLEAN, alcoholism BOOLEAN, handcap SMALLINT",
        ),
        "predictions": spark.createDataFrame(
            list(predictions), "appointment_id BIGINT, probability DOUBLE, model_name STRING"
        ),
    }


def run(spark, **kwargs):
    return {
        r.appointment_id: r
        for r in job.run(spark, tables(spark, **kwargs), models_dir=str(MODELS_DIR), today=TODAY).collect()
    }


def backend_probability(appointment_id, stats):
    """O que o backend (api/v1_appointments.py) daria a esta consulta hoje."""
    ml = MLEngine(str(MODELS_DIR))
    _, patient_id, day, _ = next(a for a in APPOINTMENTS if a[0] == appointment_id)
    past = [ns for _, p, _, ns in APPOINTMENTS if p == patient_id and ns is not None]
    patient = PATIENTS[patient_id]
    risk = ml.get_neighbourhood_risk(patient["neighbourhood"], stats)
    features = build_features(
        patient=patient,
        appointment_day=day,
        sms_received=True,
        scheduled_at=BOOKED.replace(tzinfo=None),
        past_no_shows=past,
        neighbourhood_risk=risk,
    )
    return ml.predict(features), risk


# A vista neighbourhood_stats com estes dados
STATS = [
    {"neighbourhood": "JARDIM DA PENHA", "appointments": 2, "no_shows": 1},
    {"neighbourhood": "CENTRO", "appointments": 3, "no_shows": 1},
]


def test_pontua_so_as_consultas_de_hoje_em_diante_sem_resultado(spark):
    assert sorted(run(spark)) == [10, 11]


def test_mesma_pontuacao_que_o_backend(spark):
    rows = run(spark)
    for appointment_id in (10, 11):
        probability, risk = backend_probability(appointment_id, STATS)
        assert rows[appointment_id].neighbourhood_risk == pytest.approx(risk)
        assert rows[appointment_id].probability == pytest.approx(probability, abs=1e-9)
    assert (rows[10].past_appointments, rows[10].past_noshows) == (2, 1)
    assert (rows[11].past_appointments, rows[11].past_noshows) == (0, 0)
    assert rows[11].neighbourhood_risk == pytest.approx(2 / 5)  # bairro sem resultados: a taxa global


def test_compara_com_a_previsao_gravada(spark):
    rows = run(spark)
    model = mon.load_model(MODELS_DIR)
    assert (rows[10].previous_probability, rows[10].previous_model) == (0.11, "LightGBM_antigo")
    assert rows[10].change == pytest.approx(rows[10].probability - 0.11)
    assert rows[11].previous_probability is None and rows[11].change is None
    for row in rows.values():
        assert row.model_name == model.name
        assert row.predicted_no_show == (row.probability >= model.threshold)


def test_sem_resultados_na_bd_usa_a_taxa_global_do_treino(spark):
    """Como o treino e o backend antes do primeiro resultado: DEFAULT_RISK em todos os bairros (#36)."""
    model = mon.load_model(MODELS_DIR)
    pending = [(i, p, day, None) for i, p, day, _ in APPOINTMENTS]
    rows = run(spark, appointments=pending)
    for row in rows.values():
        assert row.neighbourhood_risk == pytest.approx(model.neighbourhood_risk["DEFAULT_RISK"])
    assert rows[10].past_appointments == 0
