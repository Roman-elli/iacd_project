"""Ligação do job diário ao Supabase (spark/jobs/supabase_db.py). A gravação é testada num Postgres real em
test_database_schema.py (test_job_grava_com_o_database_url)."""
import pytest

pytest.importorskip("psycopg")
from supabase_db import jdbc_options  # noqa: E402


def test_jdbc_com_o_utilizador_e_a_password_a_parte():
    options = jdbc_options("postgresql://postgres.abc:p%40ss%3Aw@aws-0-eu-west-1.pooler.supabase.com:5432/postgres")
    assert options == {
        "url": "jdbc:postgresql://aws-0-eu-west-1.pooler.supabase.com:5432/postgres",
        "user": "postgres.abc",
        "password": "p@ss:w",   # a password vem codificada no URL
        "driver": "org.postgresql.Driver",
    }


def test_jdbc_mantem_os_parametros_e_aceita_postgres():
    options = jdbc_options("postgres://u:p@localhost/db?sslmode=require")
    assert options["url"] == "jdbc:postgresql://localhost/db?sslmode=require"


@pytest.mark.parametrize("url", ["https://abc.supabase.co", "", "postgresql:///sem-host"])
def test_jdbc_recusa_o_que_nao_e_uma_connection_string(url):
    with pytest.raises(ValueError, match="DATABASE_URL"):
        jdbc_options(url)
