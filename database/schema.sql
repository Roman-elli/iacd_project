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

-- Cria (se for novo) o paciente, a consulta e a previsão numa só transação: ou fica tudo, ou nada.
-- p_patient é NULL quando o paciente já existe. Devolve o appointment_id da consulta criada.
CREATE OR REPLACE FUNCTION create_appointment_with_prediction(
    p_patient_id        BIGINT,
    p_patient           JSONB,
    p_scheduled_at      TIMESTAMPTZ,
    p_appointment_day   DATE,
    p_sms_received      BOOLEAN,
    p_created_by        UUID,
    p_model_name        TEXT,
    p_probability       REAL,
    p_predicted_no_show BOOLEAN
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

    RETURN v_appointment_id;
END;
$$;

-- Só o backend (secret key = service_role) pode chamar a função
REVOKE EXECUTE ON FUNCTION create_appointment_with_prediction(BIGINT, JSONB, TIMESTAMPTZ, DATE, BOOLEAN, UUID, TEXT, REAL, BOOLEAN)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION create_appointment_with_prediction(BIGINT, JSONB, TIMESTAMPTZ, DATE, BOOLEAN, UUID, TEXT, REAL, BOOLEAN)
    TO service_role;

-- Row Level Security: só funcionários (contas com linha em profiles) leem os dados; ninguém escreve pela API.
-- O backend usa a secret key (service_role), que ignora o RLS, e aplica os papéis em api/auth.py.
ALTER TABLE profiles     ENABLE ROW LEVEL SECURITY;
ALTER TABLE patients     ENABLE ROW LEVEL SECURITY;
ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;
ALTER TABLE predictions  ENABLE ROW LEVEL SECURITY;

-- CREATE POLICY não tem IF NOT EXISTS: apaga-se antes para o ficheiro poder correr outra vez
DROP POLICY IF EXISTS "Ler o próprio perfil" ON profiles;
CREATE POLICY "Ler o próprio perfil" ON profiles
    FOR SELECT TO authenticated USING (id = auth.uid());

-- Papel de quem faz o pedido; NULL se a conta não tiver perfil (não é funcionário).
-- SECURITY DEFINER: lê profiles sem passar pelo RLS de profiles. Nas políticas aparece como
-- (SELECT staff_role()), que o Postgres calcula uma vez por query e não uma vez por linha.
CREATE OR REPLACE FUNCTION staff_role() RETURNS TEXT
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public
AS $$ SELECT role FROM profiles WHERE id = auth.uid() $$;
REVOKE EXECUTE ON FUNCTION staff_role() FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION staff_role() TO authenticated;

-- Os três papéis leem tudo; uma conta sem perfil (signup aberto por engano, por exemplo) não lê nada.
-- As vistas têm security_invoker, por isso herdam estas regras. profiles não tem política de UPDATE:
-- ninguém muda o próprio papel pela API.
DROP POLICY IF EXISTS "Ler pacientes" ON patients;
CREATE POLICY "Ler pacientes" ON patients
    FOR SELECT TO authenticated USING ((SELECT staff_role()) IS NOT NULL);

DROP POLICY IF EXISTS "Ler consultas" ON appointments;
CREATE POLICY "Ler consultas" ON appointments
    FOR SELECT TO authenticated USING ((SELECT staff_role()) IS NOT NULL);

-- Pacientes e consultas só são criados pelo backend (com validação e previsão).
-- Apagam-se as políticas antigas que deixavam o frontend inserir diretamente.
DROP POLICY IF EXISTS "Criar pacientes" ON patients;
DROP POLICY IF EXISTS "Criar consultas" ON appointments;

-- Presenças/faltas também só pelo backend (POST /api/v1/attendance): só grava consultas que já aconteceram
-- e publica o resultado no Kafka. O Supabase dá UPDATE à tabela inteira por omissão; tira-se ao frontend.
-- O GRANT de coluna e a política são de uma versão anterior, em que o frontend gravava diretamente.
REVOKE UPDATE ON appointments FROM authenticated;
REVOKE UPDATE (no_show) ON appointments FROM authenticated;
DROP POLICY IF EXISTS "Registar presença" ON appointments;

DROP POLICY IF EXISTS "Ler previsões" ON predictions;
CREATE POLICY "Ler previsões" ON predictions
    FOR SELECT TO authenticated USING ((SELECT staff_role()) IS NOT NULL);
