"""Testes do database/schema.sql num Postgres real (pgserver), com o mínimo do Supabase simulado:
schema auth, auth.uid() e os papéis anon / authenticated / service_role.
Fazem skip se o pgserver não estiver instalado.
"""
import uuid

import pytest

from helpers import PROJECT_ROOT

pgserver = pytest.importorskip("pgserver")
psycopg = pytest.importorskip("psycopg")
from psycopg import errors  # noqa: E402

SUPABASE_STUB = """
CREATE SCHEMA IF NOT EXISTS auth;
CREATE TABLE IF NOT EXISTS auth.users (id UUID PRIMARY KEY);
CREATE OR REPLACE FUNCTION auth.uid() RETURNS UUID LANGUAGE sql STABLE AS
    $$ SELECT nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
DO $$ BEGIN
    CREATE ROLE anon NOLOGIN;
    CREATE ROLE authenticated NOLOGIN;
    CREATE ROLE service_role NOLOGIN BYPASSRLS;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
GRANT USAGE ON SCHEMA public, auth TO anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION auth.uid() TO anon, authenticated, service_role;
-- Como no Supabase: os papéis da API recebem todos os privilégios nas tabelas novas
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO anon, authenticated, service_role;
"""
FUNCTION = "create_appointment_with_prediction"
USER_ID = str(uuid.uuid4())
PATIENT = {"gender": "F", "age": 30, "neighbourhood": "CENTRO", "scholarship": False, "hipertension": True,
           "diabetes": False, "alcoholism": False, "handcap": 0}


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    srv = pgserver.get_server(tmp_path_factory.mktemp("pgdata"), cleanup_mode="stop")
    yield srv
    srv.cleanup()


@pytest.fixture(scope="session")
def database_factory(server):
    """Cria uma base de dados nova com o stub do Supabase e o schema.sql aplicado."""
    counter = iter(range(1000))

    def create():
        name = f"test_{next(counter)}"
        with psycopg.connect(server.get_uri(), autocommit=True) as admin:
            admin.execute(f"CREATE DATABASE {name}")
        uri = server.get_uri(name)
        with psycopg.connect(uri, autocommit=True) as conn:
            conn.execute(SUPABASE_STUB)
            conn.execute((PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8"))
        return uri

    return create


@pytest.fixture(scope="session")
def schema_uri(database_factory):
    return database_factory()


@pytest.fixture
def db(schema_uri):
    """Ligação como superuser numa transação que é sempre desfeita no fim do teste."""
    with psycopg.connect(schema_uri) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("INSERT INTO auth.users (id) VALUES (%s)", [USER_ID])
            conn.execute("INSERT INTO profiles (id, name) VALUES (%s, 'Ana')", [USER_ID])
            conn.execute("INSERT INTO patients (patient_id, gender, age, neighbourhood) VALUES (7, 'M', 40, 'CENTRO')")
            yield conn


def call(conn, patient_id=7, patient=None, probability=0.42, day="2030-01-15"):
    """Chama a função com argumentos nomeados, como o PostgREST faz em db.rpc(...)."""
    return conn.execute(
        f"""SELECT {FUNCTION}(
                p_patient_id => %s::bigint, p_patient => %s::jsonb, p_scheduled_at => now(),
                p_appointment_day => %s::date, p_sms_received => true, p_created_by => %s::uuid,
                p_model_name => 'LightGBM_20261026', p_probability => %s::real, p_predicted_no_show => %s)""",
        [patient_id, psycopg.types.json.Jsonb(patient) if patient else None, day, USER_ID,
         probability, probability >= 0.5],
    ).fetchone()[0]


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def as_role(conn, role, user=USER_ID):
    """Como o PostgREST: muda para o papel da API e põe o id do utilizador do JWT (auth.uid())."""
    conn.execute(f"SET LOCAL ROLE {role}")
    conn.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", [user])


# ---------------------------------------------------------------- schema

def test_schema_pode_correr_duas_vezes(database_factory):
    uri = database_factory()
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute((PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8"))


def test_schema_atualiza_vista_de_uma_versao_anterior(database_factory):
    """Uma BD com a appointment_overview antiga (outras colunas) dava erro 42P16 com CREATE OR REPLACE VIEW."""
    uri = database_factory()
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute("DROP VIEW appointment_overview")
        conn.execute("CREATE VIEW appointment_overview AS "
                     "SELECT appointment_id, appointment_day, sms_received, no_show FROM appointments")
        conn.execute((PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8"))
        columns = conn.execute("SELECT * FROM appointment_overview LIMIT 0").description
    assert [c.name for c in columns][:3] == ["appointment_id", "appointment_day", "scheduled_at"]


# ---------------------------------------------------------------- create_appointment_with_prediction

def test_funcao_cria_consulta_e_previsao_para_paciente_existente(db):
    appointment_id = call(db)
    appt = db.execute("SELECT patient_id, appointment_day::text, created_by::text FROM appointments "
                      "WHERE appointment_id = %s", [appointment_id]).fetchone()
    assert appt == (7, "2030-01-15", USER_ID)
    pred = db.execute("SELECT model_name, predicted_no_show FROM predictions WHERE appointment_id = %s",
                      [appointment_id]).fetchone()
    assert pred == ("LightGBM_20261026", False)


def test_funcao_cria_paciente_novo(db):
    call(db, patient_id=50, patient=PATIENT)
    row = db.execute("SELECT gender, age, neighbourhood, hipertension FROM patients WHERE patient_id = 50").fetchone()
    assert row == ("F", 30, "CENTRO", True)


def test_paciente_duplicado_nao_deixa_nada_a_meio(db):
    before = count(db, "appointments")
    with pytest.raises(errors.UniqueViolation), db.transaction():
        call(db, patient_id=7, patient=PATIENT)
    assert count(db, "appointments") == before


def test_erro_na_previsao_desfaz_paciente_e_consulta(db):
    with pytest.raises(errors.CheckViolation), db.transaction():
        call(db, patient_id=51, patient=PATIENT, probability=1.5)
    assert db.execute("SELECT count(*) FROM patients WHERE patient_id = 51").fetchone()[0] == 0
    assert count(db, "predictions") == 0 and count(db, "appointments") == 0


def test_so_o_service_role_pode_chamar_a_funcao(db):
    with pytest.raises(errors.InsufficientPrivilege), db.transaction():
        as_role(db, "authenticated")
        call(db)
    with db.transaction():
        as_role(db, "service_role")
        assert call(db) > 0


# ---------------------------------------------------------------- neighbourhood_stats

def test_neighbourhood_stats_so_conta_consultas_que_ja_aconteceram(db):
    db.execute("INSERT INTO patients (patient_id, gender, age, neighbourhood) VALUES (8, 'F', 20, ' centro ')")
    db.execute("""INSERT INTO appointments (patient_id, scheduled_at, appointment_day, no_show) VALUES
                  (7, '2016-04-01', '2016-04-02', true), (8, '2016-04-01', '2016-04-03', false),
                  (8, '2016-04-01', '2030-01-01', NULL)""")
    rows = db.execute("SELECT neighbourhood, appointments, no_shows FROM neighbourhood_stats").fetchall()
    assert rows == [("CENTRO", 2, 1)]


# ---------------------------------------------------------------- registar presença (só pelo backend)

@pytest.mark.parametrize("sql", [
    "UPDATE appointments SET no_show = true WHERE appointment_id = 901",
    "UPDATE appointments SET appointment_day = '2016-05-01' WHERE appointment_id = 901",
])
def test_frontend_nao_altera_consultas(db, sql):
    """Presenças e faltas entram pelo backend (POST /api/v1/attendance), que publica o resultado no Kafka."""
    db.execute("INSERT INTO appointments (appointment_id, patient_id, scheduled_at, appointment_day) "
               "VALUES (901, 7, '2016-04-01', '2016-04-02')")
    with pytest.raises(errors.InsufficientPrivilege), db.transaction():
        as_role(db, "authenticated")
        db.execute(sql)


def test_schema_tira_o_update_de_uma_versao_anterior(database_factory):
    """Numa BD com o GRANT de coluna antigo, correr o schema outra vez tira-o."""
    uri = database_factory()
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute("GRANT UPDATE (no_show) ON appointments TO authenticated")
        conn.execute((PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8"))
        privilege = conn.execute(
            "SELECT has_column_privilege('authenticated', 'appointments', 'no_show', 'UPDATE')").fetchone()[0]
    assert privilege is False


@pytest.mark.parametrize("sql", [
    "INSERT INTO patients (patient_id, gender, age, neighbourhood) VALUES (60, 'F', 30, 'CENTRO')",
    "INSERT INTO appointments (patient_id, scheduled_at, appointment_day) VALUES (7, now(), current_date + 1)",
])
def test_frontend_nao_insere_diretamente(db, sql):
    """Pacientes e consultas só entram pela função do backend (com validação e previsão)."""
    with pytest.raises(errors.InsufficientPrivilege), db.transaction():
        as_role(db, "authenticated")
        db.execute(sql)


# ---------------------------------------------------------------- RLS: só funcionários leem

READ_TABLES = ["patients", "appointments", "predictions", "appointment_overview"]
OUTSIDER_ID = str(uuid.uuid4())


@pytest.fixture
def with_data(db):
    """Uma consulta com previsão (do paciente 7) e uma conta do Supabase Auth sem linha em profiles."""
    call(db)
    db.execute("INSERT INTO auth.users (id) VALUES (%s)", [OUTSIDER_ID])
    return db


@pytest.mark.parametrize("role", ["admin", "doctor", "receptionist"])
def test_funcionarios_leem_tudo(with_data, role):
    with_data.execute("UPDATE profiles SET role = %s WHERE id = %s", [role, USER_ID])
    with with_data.transaction():
        as_role(with_data, "authenticated")
        assert all(count(with_data, table) >= 1 for table in READ_TABLES)


def test_conta_sem_perfil_nao_le_nada(with_data):
    """Signup aberto por engano: a conta existe no Auth mas não é funcionário."""
    with with_data.transaction():
        as_role(with_data, "authenticated", user=OUTSIDER_ID)
        assert {table: count(with_data, table) for table in READ_TABLES} == dict.fromkeys(READ_TABLES, 0)


def test_anon_nao_le_nada_nem_chama_staff_role(with_data):
    with with_data.transaction():
        as_role(with_data, "anon", user="")
        assert {table: count(with_data, table) for table in READ_TABLES} == dict.fromkeys(READ_TABLES, 0)
    with pytest.raises(errors.InsufficientPrivilege), with_data.transaction():
        as_role(with_data, "anon", user="")
        with_data.execute("SELECT staff_role()")


def test_staff_role_devolve_o_proprio_papel(with_data):
    with with_data.transaction():
        as_role(with_data, "authenticated")
        assert with_data.execute("SELECT staff_role()").fetchone()[0] == "receptionist"
        as_role(with_data, "authenticated", user=OUTSIDER_ID)
        assert with_data.execute("SELECT staff_role()").fetchone()[0] is None


def test_ninguem_muda_o_proprio_papel(with_data):
    with with_data.transaction():
        as_role(with_data, "authenticated")
        with_data.execute("UPDATE profiles SET role = 'admin' WHERE id = %s", [USER_ID])
    assert with_data.execute("SELECT role FROM profiles WHERE id = %s", [USER_ID]).fetchone()[0] == "receptionist"


def test_conta_sem_perfil_nao_cria_o_proprio_perfil(with_data):
    with pytest.raises(errors.InsufficientPrivilege), with_data.transaction():
        as_role(with_data, "authenticated", user=OUTSIDER_ID)
        with_data.execute("INSERT INTO profiles (id, name, role) VALUES (%s, 'Eu', 'admin')", [OUTSIDER_ID])
