-- Perfis dos funcionários que fazem login.
-- Email e password ficam em auth.users, geridos pelo Supabase Auth.
CREATE TABLE IF NOT EXISTS profiles (
    id              UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    name            VARCHAR(100) NOT NULL,
    role            VARCHAR(20)  NOT NULL DEFAULT 'receptionist'
                    CHECK (role IN ('admin', 'doctor', 'receptionist')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Pacientes (dados demográficos e clínicos)
CREATE TABLE IF NOT EXISTS patients (
    patient_id      BIGINT PRIMARY KEY,
    gender          CHAR(1)  NOT NULL CHECK (gender IN ('F', 'M')),
    age             SMALLINT NOT NULL CHECK (age >= 0),
    neighbourhood   VARCHAR(100) NOT NULL,
    scholarship     BOOLEAN  NOT NULL DEFAULT FALSE,
    hipertension    BOOLEAN  NOT NULL DEFAULT FALSE,
    diabetes        BOOLEAN  NOT NULL DEFAULT FALSE,
    alcoholism      BOOLEAN  NOT NULL DEFAULT FALSE,
    handcap         SMALLINT NOT NULL DEFAULT 0 CHECK (handcap BETWEEN 0 AND 4),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Consultas
CREATE TABLE IF NOT EXISTS appointments (
    appointment_id  BIGSERIAL PRIMARY KEY,
    patient_id      BIGINT NOT NULL REFERENCES patients(patient_id) ON DELETE CASCADE,
    scheduled_at    TIMESTAMPTZ NOT NULL,           -- ScheduledDay
    appointment_day DATE NOT NULL,                  -- AppointmentDay
    sms_received    BOOLEAN NOT NULL DEFAULT FALSE,
    no_show         BOOLEAN,                        -- NULL enquanto a consulta não acontecer
    created_by      UUID REFERENCES profiles(id) ON DELETE SET NULL,  -- NULL nos dados importados do CSV
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (appointment_day >= scheduled_at::date)
);

CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments(patient_id);
CREATE INDEX IF NOT EXISTS idx_appointments_day     ON appointments(appointment_day);

-- Previsões feitas pelos modelos
CREATE TABLE IF NOT EXISTS predictions (
    prediction_id   BIGSERIAL PRIMARY KEY,
    appointment_id  BIGINT NOT NULL REFERENCES appointments(appointment_id) ON DELETE CASCADE,
    model_name      VARCHAR(50) NOT NULL,           -- ex.: 'XGBoost', 'LightGBM'
    probability     REAL NOT NULL CHECK (probability BETWEEN 0 AND 1),
    predicted_no_show BOOLEAN NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (appointment_id, model_name)             -- uma previsão por consulta e por modelo
);

-- Auditoria (FR-04): quem fez o quê, a que consultas e pacientes, e quando. Só o backend escreve, e ninguém
-- altera nem apaga (ver os REVOKE no fim). Sem chaves estrangeiras: o registo fica mesmo que o paciente, a
-- consulta ou o perfil sejam apagados.
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id        BIGSERIAL PRIMARY KEY,
    user_id         UUID NOT NULL,                  -- funcionário que fez o pedido (auth.users / profiles)
    action          VARCHAR(40) NOT NULL CHECK (action IN (
                        'create_appointment', 'register_attendance',
                        'view_predictions', 'view_pending_attendance', 'view_audit')),
    appointment_ids BIGINT[] NOT NULL DEFAULT '{}', -- consultas criadas, alteradas ou mostradas
    patient_ids     BIGINT[] NOT NULL DEFAULT '{}', -- pacientes dessas consultas
    details         JSONB NOT NULL DEFAULT '{}',    -- filtros de uma leitura, contagens de um registo
    request_id      VARCHAR(64),                    -- o mesmo da linha de log do backend (X-Request-ID)
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- "Quem viu o paciente Y?" pesquisa dentro do array; as consultas recentes vêm por data
CREATE INDEX IF NOT EXISTS idx_audit_log_patients ON audit_log USING gin (patient_ids);
CREATE INDEX IF NOT EXISTS idx_audit_log_created  ON audit_log (created_at DESC);

-- As vistas são apagadas e recriadas (não guardam dados): CREATE OR REPLACE VIEW não consegue
-- mudar a ordem nem o nome das colunas de uma versão anterior.
DROP VIEW IF EXISTS appointment_overview;
DROP VIEW IF EXISTS neighbourhood_stats;

-- Vista para o frontend: consulta + paciente + previsão numa só linha.
-- security_invoker faz com que a vista respeite o RLS das tabelas.
CREATE VIEW appointment_overview WITH (security_invoker = true) AS
SELECT
    a.appointment_id,
    a.appointment_day,
    a.scheduled_at,
    a.sms_received,
    a.no_show,
    p.patient_id,
    p.gender,
    p.age,
    p.neighbourhood,
    pr.model_name,
    pr.probability,
    pr.predicted_no_show
FROM appointments a
JOIN patients p          ON p.patient_id      = a.patient_id
LEFT JOIN predictions pr ON pr.appointment_id = a.appointment_id;

-- Faltas por bairro, só com consultas que já aconteceram (no_show preenchido).
-- O backend usa-a para calcular o risco do bairro em tempo real, com a mesma suavização do treino.
CREATE VIEW neighbourhood_stats WITH (security_invoker = true) AS
SELECT
    upper(trim(p.neighbourhood))         AS neighbourhood,
    count(*)                             AS appointments,
    count(*) FILTER (WHERE a.no_show)    AS no_shows
FROM appointments a
JOIN patients p ON p.patient_id = a.patient_id
WHERE a.no_show IS NOT NULL
GROUP BY upper(trim(p.neighbourhood));

-- Cria (se for novo) o paciente, a consulta, a previsão e o registo de auditoria numa só transação: ou fica
-- tudo, ou nada (NFR-04). p_patient é NULL quando o paciente já existe. Devolve o appointment_id criado.
-- A versão anterior não tinha p_request_id; apaga-se porque uma assinatura diferente criaria outra função.
DROP FUNCTION IF EXISTS create_appointment_with_prediction(BIGINT, JSONB, TIMESTAMPTZ, DATE, BOOLEAN, UUID, TEXT, REAL, BOOLEAN);
CREATE OR REPLACE FUNCTION create_appointment_with_prediction(
    p_patient_id        BIGINT,
    p_patient           JSONB,
    p_scheduled_at      TIMESTAMPTZ,
    p_appointment_day   DATE,
    p_sms_received      BOOLEAN,
    p_created_by        UUID,
    p_model_name        TEXT,
    p_probability       REAL,
    p_predicted_no_show BOOLEAN,
    p_request_id        TEXT DEFAULT NULL           -- NULL: chamada de um backend anterior a este campo
) RETURNS BIGINT
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
    v_appointment_id BIGINT;
BEGIN
    IF p_patient IS NOT NULL THEN
        INSERT INTO patients (patient_id, gender, age, neighbourhood, scholarship,
                              hipertension, diabetes, alcoholism, handcap)
        SELECT p_patient_id, r.gender, r.age, r.neighbourhood, r.scholarship,
               r.hipertension, r.diabetes, r.alcoholism, r.handcap
        FROM jsonb_populate_record(NULL::patients, p_patient) AS r;
    END IF;

    INSERT INTO appointments (patient_id, scheduled_at, appointment_day, sms_received, created_by)
    VALUES (p_patient_id, p_scheduled_at, p_appointment_day, p_sms_received, p_created_by)
    RETURNING appointment_id INTO v_appointment_id;

    INSERT INTO predictions (appointment_id, model_name, probability, predicted_no_show)
    VALUES (v_appointment_id, p_model_name, p_probability, p_predicted_no_show);

    INSERT INTO audit_log (user_id, action, appointment_ids, patient_ids, details, request_id)
    VALUES (p_created_by, 'create_appointment', ARRAY[v_appointment_id], ARRAY[p_patient_id],
            jsonb_build_object('new_patient', p_patient IS NOT NULL), p_request_id);

    RETURN v_appointment_id;
END;
$$;

-- Grava as presenças (no_show = false) e faltas (true) de consultas que já aconteceram (dia <= p_today) e o
-- registo de auditoria, numa só transação. p_outcomes: [{"appointment_id": 10, "no_show": true}, ...].
-- Devolve as consultas gravadas; as outras (futuras ou inexistentes) ficam como estavam.
CREATE OR REPLACE FUNCTION record_attendance(
    p_outcomes   JSONB,
    p_today      DATE,
    p_user_id    UUID,
    p_request_id TEXT DEFAULT NULL
) RETURNS TABLE (appointment_id BIGINT, no_show BOOLEAN)
LANGUAGE sql
SET search_path = public
AS $$
    WITH input AS (
        SELECT (o->>'appointment_id')::BIGINT AS id, (o->>'no_show')::BOOLEAN AS value
        FROM jsonb_array_elements(p_outcomes) AS o
    ), updated AS (
        UPDATE appointments a SET no_show = i.value
        FROM input i
        WHERE a.appointment_id = i.id AND a.appointment_day <= p_today
        RETURNING a.appointment_id, a.patient_id, a.no_show
    ), audit AS (
        INSERT INTO audit_log (user_id, action, appointment_ids, patient_ids, details, request_id)
        SELECT p_user_id, 'register_attendance',
               array_agg(u.appointment_id ORDER BY u.appointment_id),
               array_agg(DISTINCT u.patient_id),
               jsonb_build_object('no_shows', count(*) FILTER (WHERE u.no_show), 'requested', jsonb_array_length(p_outcomes)),
               p_request_id
        FROM updated u
        HAVING count(*) > 0
    )
    SELECT u.appointment_id, u.no_show FROM updated u ORDER BY u.appointment_id;
$$;

-- Só o backend (secret key = service_role) pode chamar as funções
REVOKE EXECUTE ON FUNCTION create_appointment_with_prediction(BIGINT, JSONB, TIMESTAMPTZ, DATE, BOOLEAN, UUID, TEXT, REAL, BOOLEAN, TEXT)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION create_appointment_with_prediction(BIGINT, JSONB, TIMESTAMPTZ, DATE, BOOLEAN, UUID, TEXT, REAL, BOOLEAN, TEXT)
    TO service_role;
REVOKE EXECUTE ON FUNCTION record_attendance(JSONB, DATE, UUID, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION record_attendance(JSONB, DATE, UUID, TEXT) TO service_role;

-- Acesso pela API do Supabase: o frontend (publishable key + token do utilizador) só lê o próprio perfil, no
-- login. Tudo o resto passa pelo backend, que exige login e papel (api/auth.py) e regista cada acesso no
-- audit_log: uma leitura direta não ficaria registada, porque o Postgres não tem triggers em SELECT.
-- O backend usa a secret key (service_role), que ignora o RLS.
ALTER TABLE profiles     ENABLE ROW LEVEL SECURITY;
ALTER TABLE patients     ENABLE ROW LEVEL SECURITY;
ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;
ALTER TABLE predictions  ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log    ENABLE ROW LEVEL SECURITY;

-- CREATE POLICY não tem IF NOT EXISTS: apaga-se antes para o ficheiro poder correr outra vez.
-- profiles não tem política de escrita: ninguém cria o próprio perfil nem muda o próprio papel.
DROP POLICY IF EXISTS "Ler o próprio perfil" ON profiles;
CREATE POLICY "Ler o próprio perfil" ON profiles
    FOR SELECT TO authenticated USING (id = auth.uid());

-- Políticas de versões anteriores: leitura direta pelos funcionários (staff_role), inserts e presenças
-- feitos pelo frontend. Já não existem; apagam-se para uma BD antiga ficar igual a uma nova.
DROP POLICY IF EXISTS "Ler pacientes" ON patients;
DROP POLICY IF EXISTS "Ler consultas" ON appointments;
DROP POLICY IF EXISTS "Ler previsões" ON predictions;
DROP POLICY IF EXISTS "Criar pacientes" ON patients;
DROP POLICY IF EXISTS "Criar consultas" ON appointments;
DROP POLICY IF EXISTS "Registar presença" ON appointments;
DROP FUNCTION IF EXISTS staff_role();

-- O Supabase dá todos os privilégios nas tabelas novas aos papéis da API; tiram-se ao anon e ao authenticated
-- (incluindo o GRANT de coluna de uma versão anterior). Sem eles, uma leitura direta dá erro de permissão em
-- vez de uma lista vazia.
REVOKE ALL ON patients, appointments, predictions, audit_log, appointment_overview, neighbourhood_stats
    FROM anon, authenticated;
REVOKE UPDATE (no_show) ON appointments FROM authenticated;

-- audit_log só cresce: nem o backend altera ou apaga registos (só o dono das tabelas, no SQL Editor)
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM service_role;
