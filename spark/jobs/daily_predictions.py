"""Job Spark diário (FR-01): volta a pontuar as consultas futuras com o que se sabe hoje.

Depois da marcação, a pontuação de uma consulta pode mudar por três razões: o paciente faltou ou veio a outras
consultas, as faltas do bairro mudaram, ou o modelo foi retreinado. A espera, a hora da marcação e o SMS não mudam.
Todos os dias o job:

1. Lê do Supabase (JDBC) as consultas, os pacientes e as previsões atuais.
2. Calcula em Spark o histórico de cada paciente (consultas com resultado) e o risco de cada bairro, com a mesma
   suavização do backend (vista neighbourhood_stats + MLEngine.get_neighbourhood_risk).
3. Pontua as consultas de hoje em diante ainda sem resultado, com o modelo do volume (o mesmo do backend), em
   pandas dentro dos executores (mapInPandas).
4. Grava tudo numa só transação (função apply_daily_predictions): probability, predicted_no_show, model_name,
   scored_by = 'spark' e updated_at. A pontuação da marcação fica em initial_probability.

Uso (dentro da imagem noshow-spark; no Kubernetes, ver infra/k8s/spark-daily-predictions.yaml):
    spark-submit --master local[2] /opt/app/daily_predictions.py            # DATABASE_URL no ambiente
    spark-submit --master local[2] /opt/app/daily_predictions.py --dry-run  # calcula e mostra, não grava
"""

import argparse
import logging
import os
from datetime import UTC, date, datetime

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

import monitoring as mon
import supabase_db
from event_metrics import score
from noshow_shared.features import smoothed_risk

logger = logging.getLogger("daily_predictions")

# Só as colunas que as features usam (database/schema.sql)
QUERIES = {
    "appointments": "SELECT appointment_id, patient_id, scheduled_at, appointment_day, sms_received, no_show "
    "FROM appointments",
    "patients": "SELECT patient_id, gender, age, neighbourhood, scholarship, hipertension, diabetes, alcoholism, "
    "handcap FROM patients",
    "predictions": "SELECT appointment_id, probability, model_name FROM predictions",
}


def read_tables(spark: SparkSession, database_url: str) -> dict[str, DataFrame]:
    options = supabase_db.jdbc_options(database_url)
    return {
        name: spark.read.format("jdbc").options(**options).option("query", query).load()
        for name, query in QUERIES.items()
    }


def neighbourhood_risk(known: DataFrame, patients: DataFrame, model: mon.Model) -> tuple[DataFrame | None, float]:
    """Risco de cada bairro com as faltas já registadas, suavizado para a taxa global (smoothed_risk), como o
    backend. Devolve (None, nan) se ainda não houver nenhum resultado na BD."""
    stats = (
        known.join(patients.select("patient_id", "neighbourhood"), "patient_id")
        .groupBy("neighbourhood")
        .agg(F.count(F.lit(1)).alias("appointments"), F.sum(F.col("no_show").cast("int")).alias("no_shows"))
    )
    totals = stats.agg(F.sum("appointments").alias("n"), F.sum("no_shows").alias("no_shows")).first()
    if not totals["n"]:
        return None, float("nan")
    global_rate = totals["no_shows"] / totals["n"]
    m = model.meta["neighbourhood_smoothing"]
    risk = stats.select(
        "neighbourhood",
        smoothed_risk(F.col("no_shows"), F.col("appointments"), global_rate, m).alias("neighbourhood_risk"),
    )
    return risk, global_rate


def build_inputs(
    spark: SparkSession, appointments: DataFrame, patients: DataFrame, model: mon.Model, today: date
) -> DataFrame:
    """Uma linha por consulta a pontuar (de hoje em diante, sem resultado) com as colunas de BATCH_INPUT_COLUMNS."""
    # Os bairros comparam-se em maiúsculas e sem espaços nas pontas, como na vista neighbourhood_stats
    patients = patients.withColumn("neighbourhood", F.upper(F.trim("neighbourhood")))
    known = appointments.where(F.col("no_show").isNotNull())
    targets = appointments.where(F.col("no_show").isNull() & (F.col("appointment_day") >= F.lit(today)))

    # Histórico do paciente: todas as consultas com resultado, como o backend faz na marcação
    history = known.groupBy("patient_id").agg(
        F.count(F.lit(1)).alias("past_appointments"), F.sum(F.col("no_show").cast("int")).alias("past_noshows")
    )
    inputs = (
        targets.drop("no_show")
        .join(patients, "patient_id")
        .join(history, "patient_id", "left")
        .fillna(0, subset=["past_appointments", "past_noshows"])
    )

    risk, global_rate = neighbourhood_risk(known, patients, model)
    if risk is None:  # BD sem resultados: a taxa global do dataset em todos os bairros, como o treino e o backend
        return inputs.withColumn("neighbourhood_risk", F.lit(float(model.neighbourhood_risk["DEFAULT_RISK"])))
    # Um bairro sem consultas com resultado fica com a taxa global (smoothed_risk com 0 consultas)
    return inputs.join(F.broadcast(risk), "neighbourhood", "left").fillna({"neighbourhood_risk": global_rate})


def run(spark: SparkSession, tables: dict[str, DataFrame], *, models_dir: str, today: date) -> DataFrame:
    """Pontuação nova de cada consulta futura, ao lado da que está gravada."""
    model = mon.load_model(models_dir)
    inputs = build_inputs(spark, tables["appointments"], tables["patients"], model, today).cache()
    previous = tables["predictions"].select(
        "appointment_id",
        F.col("probability").alias("previous_probability"),
        F.col("model_name").alias("previous_model"),
    )
    return (
        inputs.select(
            "appointment_id", "patient_id", "appointment_day", "past_appointments", "past_noshows", "neighbourhood_risk"
        )
        .join(score(inputs, models_dir), "appointment_id")
        .join(previous, "appointment_id", "left")
        .withColumn("model_name", F.lit(model.name))
        .withColumn("predicted_no_show", F.col("probability") >= F.lit(model.threshold))
        .withColumn("change", F.col("probability") - F.col("previous_probability"))
    )


def report(results: DataFrame) -> None:
    """O que aparece no log do driver (kubectl logs)."""
    summary = results.agg(
        F.count(F.lit(1)).alias("consultas"),
        F.sum((F.abs("change") >= 0.01).cast("int")).alias("mudaram_0_01"),
        F.round(F.avg(F.abs("change")), 4).alias("mudanca_media"),
        F.sum((F.col("previous_model") != F.col("model_name")).cast("int")).alias("modelo_novo"),
        F.sum(F.col("previous_probability").isNull().cast("int")).alias("sem_previsao"),
    )
    logger.info("Consultas futuras pontuadas:")
    summary.show(truncate=False)
    logger.info("Maiores mudanças:")
    (
        results.orderBy(F.abs(F.coalesce("change", F.lit(1.0))).desc())
        .select(
            "appointment_id",
            "appointment_day",
            "past_appointments",
            "past_noshows",
            F.round("neighbourhood_risk", 4).alias("neighbourhood_risk"),
            F.round("previous_probability", 4).alias("antes"),
            F.round("probability", 4).alias("agora"),
            "previous_model",
            "model_name",
            "predicted_no_show",
        )
        .show(20, truncate=False)
    )


def parse_args(argv=None) -> argparse.Namespace:
    env = os.environ.get
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--database-url", default=env("DATABASE_URL"), help="connection string do Postgres do Supabase (Session pooler)"
    )
    parser.add_argument("--models-dir", default=env("MODELS_DIR", "/models"), help="artefactos do modelo")
    parser.add_argument("--dry-run", action="store_true", help="calcula e mostra as pontuações, sem gravar")
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("falta a BD: --database-url ou DATABASE_URL")
    return args


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args(argv)
    spark = (
        SparkSession.builder.appName("noshow-daily-predictions")
        .config("spark.sql.session.timeZone", "UTC")  # como o treino e a API: horas e dias em UTC
        .config("spark.sql.shuffle.partitions", "8")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    today = datetime.now(UTC).date()
    results = run(spark, read_tables(spark, args.database_url), models_dir=args.models_dir, today=today).cache()
    report(results)

    # As consultas futuras são poucas (as marcadas e ainda por acontecer): vão para o driver e são gravadas numa
    # só transação
    rows = [
        {
            "appointment_id": r["appointment_id"],
            "probability": float(r["probability"]),
            "predicted_no_show": bool(r["predicted_no_show"]),
        }
        for r in results.select("appointment_id", "probability", "predicted_no_show").collect()
    ]
    model_name = mon.load_model(args.models_dir).name
    if args.dry_run:
        logger.info("--dry-run: %d pontuações calculadas, nada gravado", len(rows))
    else:
        saved = supabase_db.save_daily_predictions(args.database_url, rows, model_name)
        logger.info(
            "%d previsões gravadas com o modelo %s (%d consultas entretanto com resultado ficaram de fora)",
            saved,
            model_name,
            len(rows) - saved,
        )
    spark.stop()


if __name__ == "__main__":
    main()
