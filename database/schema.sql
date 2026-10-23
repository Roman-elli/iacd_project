-- Esquema base para o projeto de previsão de faltas (no-show) a consultas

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

-- Vista para o frontend: consulta + paciente + previsão numa só linha.
-- security_invoker faz com que a vista respeite o RLS das tabelas.
CREATE OR REPLACE VIEW appointment_overview WITH (security_invoker = true) AS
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

-- Row Level Security: só utilizadores com login acedem aos dados.
-- O job de previsão usa a service_role key, que ignora o RLS.
ALTER TABLE profiles     ENABLE ROW LEVEL SECURITY;
ALTER TABLE patients     ENABLE ROW LEVEL SECURITY;
ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;
ALTER TABLE predictions  ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Ler o próprio perfil" ON profiles
    FOR SELECT TO authenticated USING (id = auth.uid());

CREATE POLICY "Ler pacientes" ON patients
    FOR SELECT TO authenticated USING (true);
CREATE POLICY "Criar pacientes" ON patients
    FOR INSERT TO authenticated WITH CHECK (true);

CREATE POLICY "Ler consultas" ON appointments
    FOR SELECT TO authenticated USING (true);
CREATE POLICY "Criar consultas" ON appointments
    FOR INSERT TO authenticated WITH CHECK (created_by = auth.uid());

CREATE POLICY "Ler previsões" ON predictions
    FOR SELECT TO authenticated USING (true);
