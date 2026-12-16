-- Repõe os dados da demo (docs/demo/README.md). Correr no SQL Editor do Supabase antes de cada ensaio e da defesa;
-- pode correr-se várias vezes.
--
-- Paciente de demo 9 100 000 000 000 000: acima de todos os do dataset (o maior é 999 981 631 772 427) e fora do
-- intervalo das medições, que o scripts/limpar_medicao.sql apaga. Apagá-lo apaga também, em cascata, as consultas e
-- as previsões dele, incluindo as marcadas na demo anterior.
--
-- Fica com uma consulta ontem por registar, para o passo "Registar presença". A previsão dela é um valor fixo deste
-- script (acima do threshold de 0,58), não do modelo: só serve para a consulta aparecer com pontuação.
-- O audit_log não se apaga: as linhas das demos anteriores ficam lá.

BEGIN;

DELETE FROM patients WHERE patient_id = 9100000000000000;

INSERT INTO patients (patient_id, gender, age, neighbourhood)
VALUES (9100000000000000, 'F', 27, 'JARDIM CAMBURI');

WITH appointment AS (
    INSERT INTO appointments (patient_id, scheduled_at, appointment_day, sms_received)
    VALUES (9100000000000000, (CURRENT_DATE - 15)::timestamptz + interval '10 hours', CURRENT_DATE - 1, TRUE)
    RETURNING appointment_id
)
INSERT INTO predictions (appointment_id, model_name, probability, predicted_no_show,
                         initial_probability, initial_model_name, scored_by)
SELECT appointment_id, 'LightGBM_20261215', 0.62, TRUE, 0.62, 'LightGBM_20261215', 'app'
FROM appointment;

COMMIT;

-- Tem de dar 1 paciente, 1 consulta por registar ontem e 1 previsão
SELECT
    (SELECT count(*) FROM patients WHERE patient_id = 9100000000000000) AS pacientes,
    (SELECT count(*) FROM appointments
        WHERE patient_id = 9100000000000000 AND appointment_day = CURRENT_DATE - 1 AND no_show IS NULL) AS por_registar,
    (SELECT count(*) FROM predictions p JOIN appointments a USING (appointment_id)
        WHERE a.patient_id = 9100000000000000) AS previsoes;
