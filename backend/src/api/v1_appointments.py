from datetime import UTC, datetime

from flask import Blueprint, current_app, g, jsonify, request
from pydantic import ValidationError
from supabase import PostgrestAPIError

from api.auth import FRONT_DESK, require_auth, require_role
from core.ml_engine import MLEngine
from core.observability import log_fields
from domain.schemas import NewAppointmentRequest
from noshow_shared.events import TOPIC_APPOINTMENTS, AppointmentScheduled, PatientData
from noshow_shared.features import build_features

appointments_bp = Blueprint("appointments", __name__)

# Códigos de erro do Postgres que são culpa do pedido e não do servidor
DB_CONFLICTS = {
    "23505": "Já existe um paciente com esse número",
    "23503": "O paciente ou o perfil do utilizador não existe",
}


def publish_scheduled(*, patient: dict, **fields) -> None:
    """Publica um AppointmentScheduled (source="app") com a chave do hospital: os eventos de um hospital ficam
    na mesma partição, por ordem."""
    hospital_id = current_app.config["HOSPITAL_ID"]
    try:
        event = AppointmentScheduled(
            source="app", hospital_id=hospital_id, patient=PatientData.model_validate(patient), **fields
        )
    except ValidationError:
        current_app.logger.exception("Evento da consulta %s inválido; não publicado", fields.get("appointment_id"))
        return
    current_app.extensions["events"].publish(TOPIC_APPOINTMENTS, str(hospital_id), event)


@appointments_bp.route("/predict-and-save", methods=["POST"])
@require_auth
@require_role(*FRONT_DESK)
def predict_and_save():
    # 1. Validar estrutura dos dados (Pydantic)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "O corpo do pedido tem de ser um objeto JSON"}), 400
    try:
        req = NewAppointmentRequest(**body)
    except ValidationError as e:
        return jsonify({"error": "Dados inválidos", "details": e.errors(include_url=False, include_context=False)}), 400
    log_fields(patient_id=req.patient_id, new_patient=req.is_new_patient)

    # O backend utiliza a SECRET KEY (criado em app.py)
    db = current_app.extensions["supabase"]
    try:
        # 2. Obter o Paciente (ou confirmar que o número está livre, se for novo)
        existing = db.table("patients").select("*").eq("patient_id", req.patient_id).execute().data
        if req.is_new_patient:
            if existing:
                return jsonify({"error": DB_CONFLICTS["23505"]}), 409
            patient_db = req.patient_data.model_dump()
        else:
            if not existing:
                return jsonify({"error": "Paciente não encontrado"}), 404
            patient_db = existing[0]

        # 3. Histórico Seguro: só consultas que já aconteceram (no_show preenchido)
        historico = (
            db.table("appointments")
            .select("no_show")
            .eq("patient_id", req.patient_id)
            .not_.is_("no_show", "null")
            .execute()
            .data
        )
        past_no_shows = [c.get("no_show") is True for c in historico]

        # 4. Risco do Bairro em tempo real, a partir das faltas registadas na BD
        ml = MLEngine(models_dir="")  # O caminho já foi carregado no app.py
        stats = db.table("neighbourhood_stats").select("*").execute().data
        bairro_risco = ml.get_neighbourhood_risk(patient_db["neighbourhood"], stats)

        # 5. Criar as features (as mesmas do treino) e Prever
        scheduled_at = datetime.now(UTC)
        features = build_features(
            patient=patient_db,
            appointment_day=req.appointment_data.appointment_day,
            sms_received=req.appointment_data.sms_received,
            scheduled_at=scheduled_at,
            past_no_shows=past_no_shows,
            neighbourhood_risk=bairro_risco,
        )
        probability = ml.predict(features)
        predicted_no_show = probability >= ml.threshold
        log_fields(probability=probability, predicted_no_show=predicted_no_show, model=ml.model_name)

        # 6. Guardar Paciente (se novo), Consulta, Previsão e auditoria numa só transação (database/schema.sql)
        appointment_id = (
            db.rpc(
                "create_appointment_with_prediction",
                {
                    "p_patient_id": req.patient_id,
                    "p_patient": patient_db if req.is_new_patient else None,
                    "p_scheduled_at": scheduled_at.isoformat(),
                    "p_appointment_day": req.appointment_data.appointment_day.isoformat(),
                    "p_sms_received": req.appointment_data.sms_received,
                    "p_created_by": g.user_id,
                    "p_model_name": ml.model_name,
                    "p_probability": probability,
                    "p_predicted_no_show": predicted_no_show,
                    "p_request_id": g.get("request_id"),  # a mesma transação grava o audit_log (FR-04, NFR-04)
                },
            )
            .execute()
            .data
        )
        log_fields(appointment_id=appointment_id)

    except PostgrestAPIError as e:
        if e.code in DB_CONFLICTS:
            return jsonify({"error": DB_CONFLICTS[e.code]}), 409
        current_app.logger.exception("Erro da base de dados ao criar consulta")
        return jsonify({"error": "Erro interno ao guardar a consulta"}), 500
    except Exception:
        # O detalhe fica no log do servidor; o cliente não deve ver mensagens internas
        current_app.logger.exception("Erro ao criar consulta")
        return jsonify({"error": "Erro interno ao processar o pedido"}), 500

    # 7. Publicar a marcação no Kafka (depois de gravada; uma falha aqui não desfaz nem falha o pedido)
    publish_scheduled(
        appointment_id=appointment_id,
        patient_id=req.patient_id,
        patient=patient_db,
        scheduled_at=scheduled_at,
        appointment_day=req.appointment_data.appointment_day,
        sms_received=req.appointment_data.sms_received,
        probability=probability,
        model_name=ml.model_name,
        predicted_no_show=predicted_no_show,
    )

    # 8. Retornar Sucesso ao Frontend
    return (
        jsonify(
            {
                "message": "Consulta e Previsão registadas",
                "appointment_id": appointment_id,
                "probability": probability,
                "predicted_no_show": predicted_no_show,
            }
        ),
        201,
    )
