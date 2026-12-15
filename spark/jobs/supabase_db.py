"""Ligação do job diário (daily_predictions.py) ao Supabase, com a connection string do Postgres (DATABASE_URL,
"Session pooler"): as opções JDBC com que o Spark lê as tabelas e a gravação das pontuações. Não precisa do Spark,
por isso testa-se na suite normal (a gravação num Postgres real, em tests/test_database_schema.py).
"""
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg.types.json import Jsonb


def jdbc_options(database_url: str) -> dict:
    """postgresql://user:password@host:port/db?params → opções do spark.read.format("jdbc").

    O JDBC não aceita o utilizador e a password no URL, por isso vão à parte.
    """
    parts = urlsplit(database_url)
    if parts.scheme not in ("postgresql", "postgres") or not parts.hostname:
        raise ValueError("DATABASE_URL tem de ser a connection string do Postgres (postgresql://...)")
    port = f":{parts.port}" if parts.port else ""
    query = f"?{parts.query}" if parts.query else ""
    return {
        "url": f"jdbc:postgresql://{parts.hostname}{port}{parts.path or '/postgres'}{query}",
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "driver": "org.postgresql.Driver",
    }


def save_daily_predictions(database_url: str, rows: list[dict], model_name: str) -> int:
    """Grava as pontuações numa só transação (função apply_daily_predictions do database/schema.sql).

    rows: [{"appointment_id", "probability", "predicted_no_show"}]. Devolve quantas foram gravadas: as consultas
    que entretanto ganharam um resultado ficam de fora.
    """
    if not rows:
        return 0
    with psycopg.connect(database_url) as conn:   # commit no fim do with, rollback se houver erro
        return conn.execute("SELECT apply_daily_predictions(%s::jsonb, %s)",
                            [Jsonb(rows), model_name]).fetchone()[0]
