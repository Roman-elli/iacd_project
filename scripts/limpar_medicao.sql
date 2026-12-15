-- Apaga os pacientes criados pelas medições (scripts/medir_latencia.py), com as consultas e as previsões.
-- Correr no SQL Editor do Supabase depois de cada medição. O intervalo [9 000 000 000 000 000, 9 100 000 000 000 000[
-- fica acima de todos os pacientes do dataset (o maior é 999 981 631 772 427) e abaixo do paciente da demo
-- (9 100 000 000 000 000, scripts/demo_seed.sql): nenhum dos dois é apagado.
-- O audit_log não se apaga: só cresce (nem o dono das tabelas o deve limpar), e as linhas das medições ficam lá,
-- com o request_id "medir-...".

BEGIN;

DELETE FROM predictions
WHERE appointment_id IN (SELECT appointment_id FROM appointments WHERE patient_id BETWEEN 9000000000000000 AND 9099999999999999);

DELETE FROM appointments WHERE patient_id BETWEEN 9000000000000000 AND 9099999999999999;

DELETE FROM patients WHERE patient_id BETWEEN 9000000000000000 AND 9099999999999999;

COMMIT;

-- Tem de dar 0 nas três
SELECT
    (SELECT count(*) FROM patients WHERE patient_id BETWEEN 9000000000000000 AND 9099999999999999) AS pacientes,
    (SELECT count(*) FROM appointments WHERE patient_id BETWEEN 9000000000000000 AND 9099999999999999) AS consultas,
    (SELECT count(*) FROM predictions p JOIN appointments a USING (appointment_id)
        WHERE a.patient_id BETWEEN 9000000000000000 AND 9099999999999999) AS previsoes;
