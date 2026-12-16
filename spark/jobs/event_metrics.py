"""Job Spark em lote sobre os eventos do Kafka (FR-07, NFR-05).

Lê os tópicos appointments e appointment-outcomes do início ao fim (o Kafka guarda 30 dias), junta cada marcação
ao seu resultado, pontua as marcações que chegaram sem previsão (as do gerador) e calcula as métricas do modelo
e o drift das entradas. Cada corrida reescreve tudo, em Parquet:

    <output>/predictions     uma linha por consulta: previsão (da app ou do Spark) e resultado, se já houver
    <output>/metrics_daily   por dia do resultado, modelo e origem: matriz de confusão, precisão, recall, F1, ROC-AUC
    <output>/metrics_window  últimos --window-days dias, por modelo e origem (e por hospital), contra o teste do modelo
    <output>/drift           PSI de cada variável de entrada (marcações chegadas nos últimos --window-days dias) face ao dataset do treino

Uso (dentro da imagem noshow-spark; no Kubernetes, ver infra/k8s/spark-event-metrics.yaml):
    spark-submit --master local[2] /opt/app/event_metrics.py --bootstrap-servers kafka:9092
"""

import argparse
import logging
import math
import os
from datetime import UTC, date, datetime, timedelta

import pandas as pd
from pyspark.sql import Column, DataFrame, SparkSession, Window
from pyspark.sql import functions as F

import monitoring as mon
from noshow_shared.events import TOPIC_APPOINTMENTS, TOPIC_OUTCOMES
from noshow_shared.features import AGE_BINS, AGE_LABELS, BATCH_INPUT_COLUMNS, WAITING_DAYS_BINS, WAITING_DAYS_LABELS

logger = logging.getLogger("event_metrics")

# Os mesmos campos de noshow_shared.events (AppointmentScheduled e AppointmentOutcome). As datas vêm como texto
# e são convertidas à parte: um valor inválido fica nulo em vez de fazer falhar o job.
APPOINTMENT_SCHEMA = (
    "event_id STRING, source STRING, hospital_id BIGINT, appointment_id BIGINT, patient_id BIGINT, "
    "patient STRUCT<gender: STRING, age: INT, neighbourhood: STRING, scholarship: BOOLEAN, hipertension: BOOLEAN, "
    "diabetes: BOOLEAN, alcoholism: BOOLEAN, handcap: INT>, scheduled_at STRING, appointment_day STRING, "
    "sms_received BOOLEAN, probability DOUBLE, model_name STRING, predicted_no_show BOOLEAN"
)
OUTCOME_SCHEMA = "event_id STRING, appointment_id BIGINT, no_show BOOLEAN, recorded_at STRING"

PREDICTION_COLUMNS = [
    "appointment_id",
    "hospital_id",
    "source",
    "patient_id",
    "gender",
    "age",
    "neighbourhood",
    "sms_received",
    "scheduled_at",
    "appointment_day",
    "probability",
    "model_name",
    "predicted_no_show",
    "scored_by",
]
DRIFT_FEATURES = [
    "gender",
    "age_group",
    "waiting_days_group",
    "sms_received",
    "scheduled_hour",
    "scheduled_weekday",
    "appointment_weekday",
]


# --- leitura ---


def read_topic(spark: SparkSession, bootstrap_servers: str, topic: str) -> DataFrame:
    """Todas as mensagens que o tópico ainda guarda: o texto JSON e quando chegaram ao Kafka (received_at)."""
    return (
        spark.read.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap_servers)
        .option("subscribe", topic)
        .option("startingOffsets", "earliest")
        .option("endingOffsets", "latest")
        .load()
        .select(F.col("value").cast("string").alias("json"), F.col("timestamp").alias("received_at"))
    )


def parse_appointments(raw: DataFrame) -> DataFrame:
    """Uma linha por consulta. Mensagens que não são uma marcação válida ficam de fora."""
    events = raw.select(F.from_json("json", APPOINTMENT_SCHEMA).alias("e"), "received_at").select("e.*", "received_at")
    return (
        events.select(
            "appointment_id",
            "hospital_id",
            "source",
            "patient_id",
            "patient.*",
            F.try_to_timestamp(F.col("scheduled_at")).alias("scheduled_at"),
            F.to_date(F.try_to_timestamp(F.col("appointment_day"))).alias("appointment_day"),
            "sms_received",
            "probability",
            "model_name",
            "predicted_no_show",
            "received_at",
        )
        .where(
            F.col("appointment_id").isNotNull()
            & F.col("scheduled_at").isNotNull()
            & F.col("appointment_day").isNotNull()
        )
        .dropDuplicates(["appointment_id"])
    )


def parse_outcomes(raw: DataFrame) -> DataFrame:
    """Um resultado por consulta: o último registado (uma presença pode ser corrigida na app)."""
    events = raw.select(F.from_json("json", OUTCOME_SCHEMA).alias("e")).select("e.*")
    outcomes = events.select(
        "appointment_id", "no_show", F.try_to_timestamp(F.col("recorded_at")).alias("recorded_at")
    ).where(F.col("appointment_id").isNotNull() & F.col("no_show").isNotNull() & F.col("recorded_at").isNotNull())
    latest = Window.partitionBy("appointment_id").orderBy(F.col("recorded_at").desc())
    return outcomes.withColumn("_n", F.row_number().over(latest)).where(F.col("_n") == 1).drop("_n")


# --- previsões ---


def add_history(targets: DataFrame, appointments: DataFrame, outcomes: DataFrame) -> DataFrame:
    """Histórico do paciente no mesmo hospital, só com resultados já conhecidos no momento da marcação.

    É o que o backend faz com a BD e o treino com o dataset: nada do futuro entra nas features.
    """
    known = appointments.join(outcomes, "appointment_id").select(
        "hospital_id",
        "patient_id",
        F.col("recorded_at").alias("_known_at"),
        F.col("no_show").cast("int").alias("_no_show"),
    )
    history = (
        targets.select("appointment_id", "hospital_id", "patient_id", "scheduled_at")
        .join(known, ["hospital_id", "patient_id"])
        .where(F.col("_known_at") < F.col("scheduled_at"))
        .groupBy("appointment_id")
        .agg(F.count(F.lit(1)).alias("past_appointments"), F.sum("_no_show").alias("past_noshows"))
    )
    return targets.join(history, "appointment_id", "left").fillna(0, subset=["past_appointments", "past_noshows"])


def add_neighbourhood_risk(spark: SparkSession, df: DataFrame, model: mon.Model) -> DataFrame:
    """Risco do bairro do treino (neighbourhood_risk.json). Para as consultas do gerador, que não têm BD."""
    risks = [(name, float(risk)) for name, risk in model.neighbourhood_risk.items() if name != "DEFAULT_RISK"]
    table = spark.createDataFrame(risks, "neighbourhood STRING, neighbourhood_risk DOUBLE")
    return df.join(F.broadcast(table), "neighbourhood", "left").fillna(
        {"neighbourhood_risk": float(model.neighbourhood_risk["DEFAULT_RISK"])}
    )


def score(df: DataFrame, models_dir: str) -> DataFrame:
    """Probabilidade de falta com o modelo do volume, em pandas dentro de cada executor (mapInPandas)."""

    def predict(batches):
        for pdf in batches:
            yield mon.score_batch(models_dir, pdf)

    return df.select("appointment_id", *BATCH_INPUT_COLUMNS).mapInPandas(
        predict, "appointment_id BIGINT, probability DOUBLE"
    )


def build_predictions(
    spark: SparkSession, appointments: DataFrame, outcomes: DataFrame, model: mon.Model, models_dir: str
) -> DataFrame:
    """Previsão de cada consulta e o seu resultado (nulo enquanto não houver).

    As da app já trazem a previsão feita na marcação; as que chegam sem ela (gerador) são pontuadas aqui.
    """
    unscored = appointments.where(F.col("probability").isNull())
    inputs = add_neighbourhood_risk(spark, add_history(unscored, appointments, outcomes), model)
    scored_here = (
        unscored.drop("probability", "model_name", "predicted_no_show")
        .join(score(inputs, models_dir), "appointment_id")
        .withColumn("model_name", F.lit(model.name))
        .withColumn("predicted_no_show", F.col("probability") >= F.lit(model.threshold))
        .withColumn("scored_by", F.lit("spark"))
    )
    scored_by_app = appointments.where(F.col("probability").isNotNull()).withColumn("scored_by", F.lit("app"))
    predictions = scored_by_app.select(PREDICTION_COLUMNS).unionByName(scored_here.select(PREDICTION_COLUMNS))
    return predictions.join(outcomes, "appointment_id", "left")


# --- métricas ---


def confusion_metrics(labeled: DataFrame, keys: list[str]) -> DataFrame:
    y, p = F.col("no_show"), F.col("predicted_no_show")
    count = lambda cond: F.sum(cond.cast("int"))  # noqa: E731
    metrics = labeled.groupBy(*keys).agg(
        F.count(F.lit(1)).alias("n"),
        count(y).alias("no_shows"),
        count(p & y).alias("tp"),
        count(p & ~y).alias("fp"),
        count(~p & y).alias("fn"),
        count(~p & ~y).alias("tn"),
    )
    return (
        metrics.withColumn("no_show_rate", F.try_divide("no_shows", "n"))
        .withColumn("precision", F.try_divide("tp", F.col("tp") + F.col("fp")))
        .withColumn("recall", F.try_divide("tp", F.col("tp") + F.col("fn")))
        .withColumn("f1", F.try_divide(2 * F.col("precision") * F.col("recall"), F.col("precision") + F.col("recall")))
    )


def roc_auc_by(labeled: DataFrame, keys: list[str]) -> DataFrame:
    """ROC-AUC de cada grupo (precisa de ordenar as probabilidades: calculado em pandas, um grupo de cada vez)."""
    schema = ", ".join(f"{k} {labeled.schema[k].dataType.simpleString()}" for k in keys) + ", roc_auc DOUBLE"

    def compute(pdf: pd.DataFrame) -> pd.DataFrame:
        out = pdf[keys].iloc[:1].reset_index(drop=True)
        out["roc_auc"] = pd.array([mon.roc_auc(pdf["no_show"], pdf["probability"])], dtype="Float64")
        return out

    return labeled.select(*keys, "no_show", "probability").groupBy(*keys).applyInPandas(compute, schema)


def model_metrics(labeled: DataFrame, keys: list[str]) -> DataFrame:
    return confusion_metrics(labeled, keys).join(roc_auc_by(labeled, keys), keys, "left")


def window_metrics(
    spark: SparkSession, labeled: DataFrame, model: mon.Model, *, since: date, min_labeled: int, tolerance: float
) -> DataFrame:
    """Últimos dias por modelo e origem (hospital_id nulo = todos) e por hospital, com o veredicto da NFR-05."""
    recent = labeled.where(F.col("day") >= F.lit(since))
    by_source = model_metrics(recent, ["model_name", "source"]).withColumn("hospital_id", F.lit(None).cast("bigint"))
    by_hospital = model_metrics(recent, ["model_name", "source", "hospital_id"])
    rows = [r.asDict() for r in by_source.unionByName(by_hospital).collect()]  # poucas linhas: decide-se aqui
    for row in rows:
        reference = model.reference if row["model_name"] == model.name else None
        row["reference_recall"] = (reference or {}).get("recall")
        row["reference_roc_auc"] = (reference or {}).get("roc_auc")
        row["status"] = mon.degradation_status(
            row["n"], row["recall"], row["roc_auc"], reference, min_labeled=min_labeled, tolerance=tolerance
        )
    schema = (
        "model_name STRING, source STRING, hospital_id BIGINT, n BIGINT, no_shows BIGINT, tp BIGINT, "
        "fp BIGINT, fn BIGINT, tn BIGINT, no_show_rate DOUBLE, precision DOUBLE, recall DOUBLE, f1 DOUBLE, "
        "roc_auc DOUBLE, reference_recall DOUBLE, reference_roc_auc DOUBLE, status STRING"
    )
    columns = [c.split()[0] for c in schema.split(", ")]
    return spark.createDataFrame([tuple(row.get(c) for c in columns) for row in rows], schema)


# --- drift ---


def bucket(column: Column, bins: list, labels: list) -> Column:
    """Igual ao pd.cut do treino: intervalos (a, b]."""
    expr = None
    for low, high, label in zip(bins[:-1], bins[1:], labels, strict=True):
        cond = column > low if math.isinf(high) else (column > low) & (column <= high)
        expr = F.when(cond, label) if expr is None else expr.when(cond, label)
    return expr


def input_profile(df: DataFrame) -> DataFrame:
    """As variáveis de entrada que não dependem do histórico, nas categorias do treino."""
    waiting_days = F.greatest(F.datediff("appointment_day", F.to_date("scheduled_at")), F.lit(0))
    return df.select(
        "*",
        bucket(F.col("age"), AGE_BINS, AGE_LABELS).alias("age_group"),
        bucket(waiting_days, WAITING_DAYS_BINS, WAITING_DAYS_LABELS).alias("waiting_days_group"),
        F.hour("scheduled_at").alias("scheduled_hour"),
        F.dayofweek("scheduled_at").alias("scheduled_weekday"),
        F.dayofweek("appointment_day").alias("appointment_weekday"),
    )


def category_counts(profile: DataFrame, by: list[str]) -> dict:
    """{(grupo..., variável): {categoria: n}} numa só passagem pelos dados."""
    pairs = F.array(
        *[F.struct(F.lit(name).alias("feature"), F.col(name).cast("string").alias("value")) for name in DRIFT_FEATURES]
    )
    rows = profile.select(*by, F.explode(pairs).alias("p")).groupBy(*by, "p.feature", "p.value").count().collect()
    counts: dict = {}
    for row in rows:
        key = tuple(row[b] for b in by) + (row["feature"],)
        counts.setdefault(key, {})[row["value"]] = row["count"]
    return counts


def read_reference(spark: SparkSession, path: str) -> DataFrame:
    """O dataset do treino (CSV original), com as mesmas colunas que as consultas dos eventos."""
    csv = spark.read.option("header", True).csv(path)
    return csv.select(
        F.col("Gender").alias("gender"),
        F.col("Age").cast("int").alias("age"),
        (F.col("SMS_received").cast("int") == 1).alias("sms_received"),
        F.try_to_timestamp(F.col("ScheduledDay")).alias("scheduled_at"),
        F.to_date(F.try_to_timestamp(F.col("AppointmentDay"))).alias("appointment_day"),
    ).where((F.col("age") >= 0) & F.col("scheduled_at").isNotNull())


def drift(spark: SparkSession, appointments: DataFrame, reference: DataFrame, *, since: date) -> DataFrame:
    """PSI de cada variável, por origem, entre as marcações recentes e o dataset do treino.

    Recentes = chegaram ao Kafka desde since. Não se usa o scheduled_at: o gerador data as marcações até 7 dias
    atrás, e cortar por essa data tirava alguns dias da semana da amostra (drift falso).
    """
    recent = appointments.where(F.to_date("received_at") >= F.lit(since))
    ref_counts = category_counts(input_profile(reference), [])
    cur_counts = category_counts(input_profile(recent), ["source"])
    rows = []
    for (source, feature), current in sorted(cur_counts.items()):
        ref = ref_counts.get((feature,), {})
        value = mon.psi(ref, current)
        rows.append(
            (
                source,
                feature,
                None if math.isnan(value) else value,
                mon.drift_status(value),
                sum(ref.values()),
                sum(current.values()),
            )
        )
    return spark.createDataFrame(
        rows, "source STRING, feature STRING, psi DOUBLE, status STRING, " "n_reference BIGINT, n_current BIGINT"
    )


# --- tudo junto ---


def run(
    spark: SparkSession,
    appointments_raw: DataFrame,
    outcomes_raw: DataFrame,
    *,
    models_dir: str,
    reference_path: str,
    output: str,
    window_days: int,
    min_labeled: int,
    tolerance: float,
    today: date | None = None,
) -> dict[str, DataFrame]:
    today = today or datetime.now(UTC).date()
    since = today - timedelta(days=window_days - 1)
    model = mon.load_model(models_dir)
    computed_at = F.lit(datetime.now(UTC)).cast("timestamp")

    appointments = parse_appointments(appointments_raw).cache()
    outcomes = parse_outcomes(outcomes_raw).cache()
    predictions = build_predictions(spark, appointments, outcomes, model, models_dir).cache()
    labeled = predictions.where(F.col("no_show").isNotNull()).withColumn("day", F.to_date("recorded_at"))

    results = {
        "predictions": predictions,
        "metrics_daily": model_metrics(labeled, ["day", "model_name", "source"]),
        "metrics_window": window_metrics(
            spark, labeled, model, since=since, min_labeled=min_labeled, tolerance=tolerance
        ),
        "drift": drift(spark, appointments, read_reference(spark, reference_path), since=since),
    }
    for name, df in results.items():
        df.withColumn("computed_at", computed_at).write.mode("overwrite").parquet(f"{output}/{name}")
    return results


def report(results: dict[str, DataFrame], window_days: int) -> None:
    """O que aparece no log do driver (kubectl logs): o veredicto da NFR-05 e o drift."""
    window = results["metrics_window"].where(F.col("hospital_id").isNull()).orderBy("source", "model_name")
    logger.info("Métricas dos últimos %d dias (status: ok / degradado / poucos dados / sem referência):", window_days)
    window.select(
        "source",
        "model_name",
        "n",
        "no_show_rate",
        "precision",
        "recall",
        "reference_recall",
        "roc_auc",
        "reference_roc_auc",
        "status",
    ).show(truncate=False)
    logger.info("Drift das entradas face ao dataset do treino (PSI: < 0,1 estável, >= 0,2 drift):")
    results["drift"].orderBy("source", F.col("psi").desc()).show(50, truncate=False)


def parse_args(argv=None) -> argparse.Namespace:
    env = os.environ.get
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bootstrap-servers", default=env("KAFKA_BOOTSTRAP_SERVERS"), help="Kafka")
    parser.add_argument("--models-dir", default=env("MODELS_DIR", "/models"), help="artefactos do modelo")
    parser.add_argument(
        "--reference",
        default=env("REFERENCE_DATASET", "/opt/app/data/appointments_dataset.csv"),
        help="dataset do treino, referência do drift",
    )
    parser.add_argument("--output", default=env("OUTPUT_DIR", "/data/event-metrics"), help="pasta dos Parquet")
    parser.add_argument("--window-days", type=int, default=7, help="dias das métricas recentes e do drift (7)")
    parser.add_argument(
        "--min-labeled", type=int, default=200, help="consultas com resultado precisas para um veredicto (200)"
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=0.05,
        help='queda máxima do recall e do ROC-AUC face ao teste antes de "degradado" (0,05)',
    )
    args = parser.parse_args(argv)
    if not args.bootstrap_servers:
        parser.error("falta o Kafka: --bootstrap-servers ou KAFKA_BOOTSTRAP_SERVERS")
    return args


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args(argv)
    spark = (
        SparkSession.builder.appName("noshow-event-metrics")
        .config("spark.sql.session.timeZone", "UTC")  # como o treino e a API: horas e dias em UTC
        .config("spark.sql.shuffle.partitions", "8")  # poucos dados: 200 partições seriam só ficheiros vazios
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    results = run(
        spark,
        read_topic(spark, args.bootstrap_servers, TOPIC_APPOINTMENTS),
        read_topic(spark, args.bootstrap_servers, TOPIC_OUTCOMES),
        models_dir=args.models_dir,
        reference_path=args.reference,
        output=args.output,
        window_days=args.window_days,
        min_labeled=args.min_labeled,
        tolerance=args.tolerance,
    )
    report(results, args.window_days)
    logger.info("Parquet escritos em %s", args.output)
    spark.stop()


if __name__ == "__main__":
    main()
