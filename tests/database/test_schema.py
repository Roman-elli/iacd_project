"""Testes do database/schema.sql num Postgres real (pgserver), com o mínimo do Supabase simulado:
schema auth, auth.uid() e os papéis anon / authenticated / service_role.
Fazem skip se o pgserver não estiver instalado.
"""

import uuid

import pytest

from support.helpers import PROJECT_ROOT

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
PATIENT = {
    "gender": "F",
    "age": 30,
    "neighbourhood": "CENTRO",
    "scholarship": False,
    "hipertension": True,
    "diabetes": False,
    "alcoholism": False,
    "handcap": 0,
}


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


def call(conn, patient_id=7, patient=None, probability=0.42, day="2030-01-15", request_id="req-1"):
    """Chama a função com argumentos nomeados, como o PostgREST faz em db.rpc(...)."""
    return conn.execute(
        f"""SELECT {FUNCTION}(
                p_patient_id => %s::bigint, p_patient => %s::jsonb, p_scheduled_at => now(),
                p_appointment_day => %s::date, p_sms_received => true, p_created_by => %s::uuid,
                p_model_name => 'LightGBM_20261026', p_probability => %s::real, p_predicted_no_show => %s,
                p_request_id => %s)""",
        [
            patient_id,
            psycopg.types.json.Jsonb(patient) if patient else None,
            day,
            USER_ID,
            probability,
            probability >= 0.5,
            request_id,
        ],
    ).fetchone()[0]


def record_attendance(conn, outcomes: dict, today="2016-05-01", request_id="req-2"):
    """Chama record_attendance como o backend: {appointment_id: no_show}. Devolve [(appointment_id, no_show)]."""
    payload = [{"appointment_id": i, "no_show": v} for i, v in outcomes.items()]
    return conn.execute(
        "SELECT * FROM record_attendance(p_outcomes => %s::jsonb, p_today => %s::date, "
        "p_user_id => %s::uuid, p_request_id => %s)",
        [psycopg.types.json.Jsonb(payload), today, USER_ID, request_id],
    ).fetchall()


def audit_rows(conn):
    return conn.execute(
        "SELECT user_id::text, action, appointment_ids, patient_ids, details, request_id "
        "FROM audit_log ORDER BY audit_id"
    ).fetchall()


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
        conn.execute(
            "CREATE VIEW appointment_overview AS "
            "SELECT appointment_id, appointment_day, sms_received, no_show FROM appointments"
        )
        conn.execute((PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8"))
        columns = conn.execute("SELECT * FROM appointment_overview LIMIT 0").description
    assert [c.name for c in columns][:3] == ["appointment_id", "appointment_day", "scheduled_at"]


# ---------------------------------------------------------------- create_appointment_with_prediction


def test_funcao_cria_consulta_e_previsao_para_paciente_existente(db):
    appointment_id = call(db)
    appt = db.execute(
        "SELECT patient_id, appointment_day::text, created_by::text FROM appointments " "WHERE appointment_id = %s",
        [appointment_id],
    ).fetchone()
    assert appt == (7, "2030-01-15", USER_ID)
    pred = db.execute(
        "SELECT model_name, predicted_no_show, initial_probability, initial_model_name, scored_by "
        "FROM predictions WHERE appointment_id = %s",
        [appointment_id],
    ).fetchone()
    assert pred == ("LightGBM_20261026", False, pytest.approx(0.42), "LightGBM_20261026", "app")


def test_funcao_cria_paciente_novo(db):
    call(db, patient_id=50, patient=PATIENT)
    row = db.execute("SELECT gender, age, neighbourhood, hipertension FROM patients WHERE patient_id = 50").fetchone()
    assert row == ("F", 30, "CENTRO", True)


def test_funcao_regista_a_marcacao_no_audit_log(db):
    appointment_id = call(db, patient_id=50, patient=PATIENT, request_id="abc123")
    assert audit_rows(db) == [(USER_ID, "create_appointment", [appointment_id], [50], {"new_patient": True}, "abc123")]


def test_funcao_aceita_a_chamada_sem_request_id(db):
    """Um backend anterior ao p_request_id continua a funcionar durante a atualização."""
    db.execute(
        f"""SELECT {FUNCTION}(p_patient_id => 7, p_patient => NULL, p_scheduled_at => now(),
                   p_appointment_day => '2030-01-15', p_sms_received => true, p_created_by => %s::uuid,
                   p_model_name => 'm', p_probability => 0.1, p_predicted_no_show => false)""",
        [USER_ID],
    )
    assert audit_rows(db)[0][5] is None


def test_paciente_duplicado_nao_deixa_nada_a_meio(db):
    before = count(db, "appointments")
    with pytest.raises(errors.UniqueViolation), db.transaction():
        call(db, patient_id=7, patient=PATIENT)
    assert count(db, "appointments") == before


def test_erro_na_previsao_desfaz_paciente_e_consulta(db):
    with pytest.raises(errors.CheckViolation), db.transaction():
        call(db, patient_id=51, patient=PATIENT, probability=1.5)
    assert db.execute("SELECT count(*) FROM patients WHERE patient_id = 51").fetchone()[0] == 0
    assert count(db, "predictions") == 0 and count(db, "appointments") == 0 and count(db, "audit_log") == 0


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


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE appointments SET no_show = true WHERE appointment_id = 901",
        "UPDATE appointments SET appointment_day = '2016-05-01' WHERE appointment_id = 901",
    ],
)
def test_frontend_nao_altera_consultas(db, sql):
    """Presenças e faltas entram pelo backend (POST /api/v1/attendance), que publica o resultado no Kafka."""
    db.execute(
        "INSERT INTO appointments (appointment_id, patient_id, scheduled_at, appointment_day) "
        "VALUES (901, 7, '2016-04-01', '2016-04-02')"
    )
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
            "SELECT has_column_privilege('authenticated', 'appointments', 'no_show', 'UPDATE')"
        ).fetchone()[0]
    assert privilege is False


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO patients (patient_id, gender, age, neighbourhood) VALUES (60, 'F', 30, 'CENTRO')",
        "INSERT INTO appointments (patient_id, scheduled_at, appointment_day) VALUES (7, now(), current_date + 1)",
    ],
)
def test_frontend_nao_insere_diretamente(db, sql):
    """Pacientes e consultas só entram pela função do backend (com validação e previsão)."""
    with pytest.raises(errors.InsufficientPrivilege), db.transaction():
        as_role(db, "authenticated")
        db.execute(sql)


# ---------------------------------------------------------------- record_attendance


@pytest.fixture
def past_and_future(db):
    db.execute("INSERT INTO patients (patient_id, gender, age, neighbourhood) VALUES (8, 'F', 20, 'CENTRO')")
    db.execute("""INSERT INTO appointments (appointment_id, patient_id, scheduled_at, appointment_day) VALUES
                  (901, 7, '2016-04-01', '2016-04-29'), (902, 8, '2016-04-01', '2016-05-01'),
                  (903, 8, '2016-04-01', '2016-05-02')""")
    return db


def no_show_of(conn):
    return dict(conn.execute("SELECT appointment_id, no_show FROM appointments ORDER BY 1").fetchall())


def test_record_attendance_grava_so_consultas_passadas_e_audita(past_and_future):
    db = past_and_future
    saved = record_attendance(db, {901: True, 902: False, 903: True, 999: False}, today="2016-05-01")
    assert saved == [(901, True), (902, False)]
    assert no_show_of(db) == {901: True, 902: False, 903: None}
    assert audit_rows(db) == [
        (USER_ID, "register_attendance", [901, 902], [7, 8], {"no_shows": 1, "requested": 4}, "req-2")
    ]


def test_record_attendance_sem_nada_gravado_nao_audita(past_and_future):
    assert record_attendance(past_and_future, {903: True}, today="2016-05-01") == []
    assert audit_rows(past_and_future) == []


def test_so_o_service_role_chama_record_attendance(past_and_future):
    with pytest.raises(errors.InsufficientPrivilege), past_and_future.transaction():
        as_role(past_and_future, "authenticated")
        record_attendance(past_and_future, {901: True})


# ---------------------------------------------------------------- apply_daily_predictions (job Spark do FR-01)


@pytest.fixture
def scored(db):
    """Consulta 911 com a previsão da marcação, 912 sem previsão, 913 já com resultado."""
    db.execute("""INSERT INTO appointments (appointment_id, patient_id, scheduled_at, appointment_day, no_show) VALUES
                  (911, 7, '2026-12-01', '2030-01-15', NULL), (912, 7, '2026-12-01', '2030-01-16', NULL),
                  (913, 7, '2026-12-01', '2026-12-02', true)""")
    db.execute("""INSERT INTO predictions (appointment_id, model_name, probability, predicted_no_show,
                                           initial_probability, initial_model_name, created_at, updated_at)
                  VALUES (911, 'LightGBM_20261026', 0.30, false, 0.30, 'LightGBM_20261026',
                          now() - interval '1 day', now() - interval '1 day')""")
    return db


def save_daily(conn, rows, model="LightGBM_20261214"):
    """Como o job: spark/jobs/supabase_db.save_daily_predictions, mas na transação do teste."""
    payload = [{"appointment_id": i, "probability": p, "predicted_no_show": p >= 0.5} for i, p in rows.items()]
    return conn.execute(
        "SELECT apply_daily_predictions(%s::jsonb, %s)", [psycopg.types.json.Jsonb(payload), model]
    ).fetchone()[0]


def predictions_of(conn):
    return {
        r[0]: r[1:]
        for r in conn.execute(
            "SELECT appointment_id, round(probability::numeric, 2)::float, predicted_no_show, model_name, "
            "round(initial_probability::numeric, 2)::float, initial_model_name, scored_by, updated_at > created_at "
            "FROM predictions ORDER BY 1"
        ).fetchall()
    }


def test_daily_atualiza_a_previsao_e_guarda_a_da_marcacao(scored):
    assert save_daily(scored, {911: 0.55}) == 1
    assert predictions_of(scored)[911] == (0.55, True, "LightGBM_20261214", 0.30, "LightGBM_20261026", "spark", True)


def test_daily_cria_a_previsao_de_uma_consulta_sem_previsao(scored):
    assert save_daily(scored, {912: 0.2}) == 1
    assert predictions_of(scored)[912] == (0.2, False, "LightGBM_20261214", 0.2, "LightGBM_20261214", "spark", False)


def test_daily_nao_toca_em_consultas_com_resultado_nem_inexistentes(scored):
    """A presença registada enquanto o job corria ganha: a consulta já não é futura."""
    assert save_daily(scored, {913: 0.9, 999: 0.9}) == 0
    assert 913 not in predictions_of(scored)


def test_daily_e_uma_so_transacao(scored):
    with pytest.raises(errors.CheckViolation), scored.transaction():
        save_daily(scored, {911: 0.55, 912: 1.5})
    assert predictions_of(scored)[911][0] == 0.30 and 912 not in predictions_of(scored)


def test_vista_mostra_a_previsao_atual_e_a_da_marcacao(scored):
    save_daily(scored, {911: 0.55})
    row = scored.execute(
        "SELECT round(probability::numeric, 2)::float, round(initial_probability::numeric, 2)::float, "
        "scored_by FROM appointment_overview WHERE appointment_id = 911"
    ).fetchone()
    assert row == (0.55, 0.30, "spark")


def test_so_o_service_role_chama_apply_daily_predictions(scored):
    with pytest.raises(errors.InsufficientPrivilege), scored.transaction():
        as_role(scored, "authenticated")
        save_daily(scored, {911: 0.55})


def test_job_grava_com_o_database_url(database_factory):
    """spark/jobs/supabase_db.py, com uma ligação própria (como o job): grava e faz commit."""
    from supabase_db import save_daily_predictions

    uri = database_factory()
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute("INSERT INTO patients (patient_id, gender, age, neighbourhood) VALUES (7, 'M', 40, 'CENTRO')")
        conn.execute(
            "INSERT INTO appointments (appointment_id, patient_id, scheduled_at, appointment_day) "
            "VALUES (921, 7, '2026-12-01', '2030-01-16')"
        )
    rows = [{"appointment_id": 921, "probability": 0.7, "predicted_no_show": True}]
    assert save_daily_predictions(uri, rows, "LightGBM_20261214") == 1
    assert save_daily_predictions(uri, [], "LightGBM_20261214") == 0
    with psycopg.connect(uri) as conn:
        assert conn.execute("SELECT scored_by FROM predictions WHERE appointment_id = 921").fetchone() == ("spark",)


def test_schema_migra_as_previsoes_de_uma_versao_anterior(database_factory):
    """A versão anterior não tinha initial_*, scored_by nem updated_at, e tinha UNIQUE (appointment_id, model_name)."""
    uri = database_factory()
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute("DROP VIEW appointment_overview")
        conn.execute("DROP TABLE predictions")
        conn.execute("""CREATE TABLE predictions (
                            prediction_id BIGSERIAL PRIMARY KEY,
                            appointment_id BIGINT NOT NULL REFERENCES appointments(appointment_id) ON DELETE CASCADE,
                            model_name VARCHAR(50) NOT NULL, probability REAL NOT NULL,
                            predicted_no_show BOOLEAN NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                            UNIQUE (appointment_id, model_name))""")
        conn.execute("INSERT INTO patients (patient_id, gender, age, neighbourhood) VALUES (7, 'M', 40, 'CENTRO')")
        conn.execute(
            "INSERT INTO appointments (appointment_id, patient_id, scheduled_at, appointment_day) "
            "VALUES (931, 7, '2026-12-01', '2030-01-16')"
        )
        conn.execute(
            "INSERT INTO predictions (appointment_id, model_name, probability, predicted_no_show) "
            "VALUES (931, 'LightGBM_20261027', 0.25, false)"
        )
        conn.execute((PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8"))
        assert predictions_of(conn)[931] == (0.25, False, "LightGBM_20261027", 0.25, "LightGBM_20261027", "app", False)
        with pytest.raises(errors.UniqueViolation):
            conn.execute(
                "INSERT INTO predictions (appointment_id, model_name, probability, predicted_no_show, "
                "initial_probability, initial_model_name) VALUES (931, 'Outro', 0.5, false, 0.5, 'Outro')"
            )


# ---------------------------------------------------------------- audit_log só cresce


@pytest.mark.parametrize(
    "sql", ["UPDATE audit_log SET action = 'view_audit'", "DELETE FROM audit_log", "TRUNCATE audit_log"]
)
def test_nem_o_backend_altera_ou_apaga_a_auditoria(db, sql):
    call(db)
    with pytest.raises(errors.InsufficientPrivilege), db.transaction():
        as_role(db, "service_role")
        db.execute(sql)
    assert count(db, "audit_log") == 1


def test_o_backend_le_e_escreve_na_auditoria(db):
    with db.transaction():
        as_role(db, "service_role")
        db.execute(
            "INSERT INTO audit_log (user_id, action, patient_ids) VALUES (%s, 'view_predictions', '{7}')", [USER_ID]
        )
        assert db.execute("SELECT count(*) FROM audit_log WHERE 7 = ANY(patient_ids)").fetchone()[0] == 1


def test_ler_um_paciente_e_uma_acao_valida(db):
    db.execute("INSERT INTO audit_log (user_id, action, patient_ids) VALUES (%s, 'view_patient', '{7}')", [USER_ID])
    assert db.execute("SELECT count(*) FROM audit_log WHERE action = 'view_patient'").fetchone()[0] == 1


def test_correr_o_schema_de_novo_acrescenta_as_acoes_novas(database_factory):
    """Um audit_log criado com a lista antiga (sem view_patient) aceita a ação depois de se correr o schema.sql."""
    uri = database_factory()
    schema = (PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute("ALTER TABLE audit_log DROP CONSTRAINT audit_log_action_check")
        conn.execute("ALTER TABLE audit_log ADD CONSTRAINT audit_log_action_check CHECK (action IN ('view_audit'))")
        with pytest.raises(errors.CheckViolation):
            conn.execute("INSERT INTO audit_log (user_id, action) VALUES (%s, 'view_patient')", [USER_ID])
        conn.execute(schema)
        conn.execute("INSERT INTO audit_log (user_id, action) VALUES (%s, 'view_patient')", [USER_ID])


def test_acao_desconhecida_e_recusada(db):
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("INSERT INTO audit_log (user_id, action) VALUES (%s, 'apagar_tudo')", [USER_ID])


# ---------------------------------------------------------------- acesso direto pela API do Supabase

DIRECT_TABLES = ["patients", "appointments", "predictions", "audit_log", "appointment_overview", "neighbourhood_stats"]


@pytest.mark.parametrize("role", ["anon", "authenticated"])
@pytest.mark.parametrize("table", DIRECT_TABLES)
def test_frontend_nao_le_nada_diretamente(db, role, table):
    """Todas as leituras passam pelo backend, que as regista no audit_log; um funcionário com perfil também não lê."""
    call(db)
    with pytest.raises(errors.InsufficientPrivilege), db.transaction():
        as_role(db, role)
        db.execute(f"SELECT * FROM {table}")


def test_funcionario_le_o_proprio_perfil(db):
    with db.transaction():
        as_role(db, "authenticated")
        assert db.execute("SELECT name, role FROM profiles").fetchall() == [("Ana", "receptionist")]


def test_ninguem_muda_o_proprio_papel(db):
    with db.transaction():
        as_role(db, "authenticated")
        db.execute("UPDATE profiles SET role = 'admin' WHERE id = %s", [USER_ID])
    assert db.execute("SELECT role FROM profiles WHERE id = %s", [USER_ID]).fetchone()[0] == "receptionist"


def test_conta_sem_perfil_nao_cria_o_proprio_perfil(db):
    outsider = str(uuid.uuid4())
    db.execute("INSERT INTO auth.users (id) VALUES (%s)", [outsider])
    with pytest.raises(errors.InsufficientPrivilege), db.transaction():
        as_role(db, "authenticated", user=outsider)
        db.execute("INSERT INTO profiles (id, name, role) VALUES (%s, 'Eu', 'admin')", [outsider])


def test_schema_limpa_uma_bd_da_versao_anterior(database_factory):
    """A versão anterior tinha staff_role() nas políticas de leitura e a função de marcação sem p_request_id."""
    uri = database_factory()
    with psycopg.connect(uri, autocommit=True) as conn:
        conn.execute(
            "DROP FUNCTION create_appointment_with_prediction(BIGINT, JSONB, TIMESTAMPTZ, DATE, BOOLEAN, "
            "UUID, TEXT, REAL, BOOLEAN, TEXT)"
        )
        conn.execute(f"""CREATE FUNCTION {FUNCTION}(p_patient_id BIGINT, p_patient JSONB, p_scheduled_at TIMESTAMPTZ,
                         p_appointment_day DATE, p_sms_received BOOLEAN, p_created_by UUID, p_model_name TEXT,
                         p_probability REAL, p_predicted_no_show BOOLEAN) RETURNS BIGINT
                         LANGUAGE sql AS $$ SELECT 1::bigint $$""")
        conn.execute("CREATE FUNCTION staff_role() RETURNS TEXT LANGUAGE sql AS $$ SELECT 'admin' $$")
        conn.execute("GRANT SELECT ON patients TO authenticated")
        conn.execute(
            'CREATE POLICY "Ler pacientes" ON patients FOR SELECT TO authenticated '
            "USING ((SELECT staff_role()) IS NOT NULL)"
        )
        conn.execute((PROJECT_ROOT / "database" / "schema.sql").read_text(encoding="utf-8"))
        functions = conn.execute(
            "SELECT proname, pronargs FROM pg_proc WHERE proname IN (%s, 'staff_role')", [FUNCTION]
        ).fetchall()
        policies = conn.execute("SELECT policyname FROM pg_policies WHERE tablename = 'patients'").fetchall()
        can_read = conn.execute("SELECT has_table_privilege('authenticated', 'patients', 'SELECT')").fetchone()[0]
    assert functions == [(FUNCTION, 10)]
    assert policies == [] and can_read is False


# ---------------------------------------------------------------- scripts/limpar_medicao.sql


def test_limpar_medicao_so_apaga_os_pacientes_da_medicao(database_factory):
    """Apaga o intervalo das medições com as consultas e previsões; os pacientes reais e o da demo ficam."""
    medicao, real, demo = 9_000_000_000_000_000, 999_981_631_772_427, 9_100_000_000_000_000
    with psycopg.connect(database_factory(), autocommit=True) as conn:
        conn.execute("INSERT INTO auth.users (id) VALUES (%s)", [USER_ID])
        conn.execute("INSERT INTO profiles (id, name) VALUES (%s, 'Ana')", [USER_ID])
        for patient_id in (medicao, medicao + 1, real, demo):
            call(conn, patient_id=patient_id, patient=PATIENT)

        conn.execute((PROJECT_ROOT / "scripts" / "limpar_medicao.sql").read_text(encoding="utf-8"))

        def remaining(table):
            if table == "predictions":
                sql = "SELECT a.patient_id FROM predictions p JOIN appointments a USING (appointment_id)"
            else:
                sql = f"SELECT patient_id FROM {table}"
            return sorted(row[0] for row in conn.execute(sql))

        assert remaining("patients") == remaining("appointments") == remaining("predictions") == [real, demo]
