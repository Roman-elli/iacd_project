from datetime import UTC, datetime

from flask import Blueprint, current_app, g, jsonify, request
from pydantic import ValidationError

from api.auth import FRONT_DESK, require_auth, require_role
from api.query import parse_query
from core.audit import record_read
from core.observability import log_fields
from domain.schemas import MAX_ROWS, AttendanceRequest, PendingAttendanceQuery
from noshow_shared.events import TOPIC_OUTCOMES, AppointmentOutcome

attendance_bp = Blueprint("attendance", __name__)

PENDING_COLUMNS = "appointment_id, patient_id, gender, age, neighbourhood, probability"


def publish_outcomes(saved: list[dict], recorded_at: datetime) -> None:
    """Um AppointmentOutcome por consulta gravada, com a chave do hospital (como as marcações)."""
    hospital_id = current_app.config["HOSPITAL_ID"]
    publisher = current_app.extensions["events"]
    for row in saved:
        event = AppointmentOutcome(
            appointment_id=row["appointment_id"], no_show=row["no_show"], recorded_at=recorded_at
        )
        publisher.publish(TOPIC_OUTCOMES, str(hospital_id), event)


@attendance_bp.route("/attendance/pending", methods=["GET"])
@require_auth
@require_role(*FRONT_DESK)
def pending_attendance():
    """
    Consultas de um dia sem presença registada, por número de paciente (até MAX_ROWS). Só quem regista
    presenças. A leitura fica no audit_log com as consultas e os pacientes mostrados.
    """
    q, error = parse_query(PendingAttendanceQuery)
    if error:
        return error

    db = current_app.extensions["supabase"]
    try:
        rows = (
            db.table("appointment_overview")
            .select(PENDING_COLUMNS)
            .eq("appointment_day", q.day.isoformat())
            .is_("no_show", "null")
            .order("patient_id")
            .limit(MAX_ROWS)
            .execute()
            .data
        )
        # A vista tem uma linha por previsão; aqui interessa uma por consulta (a primeira, pela ordem)
        unique = list({r["appointment_id"]: r for r in reversed(rows)}.values())[::-1]
        record_read("view_pending_attendance", unique, details={"day": q.day.isoformat(), "rows": len(unique)})
    except Exception:
        current_app.logger.exception("Erro ao ler as consultas por registar")
        return jsonify({"error": "Erro interno ao ler as consultas"}), 500

    log_fields(rows=len(unique))
    return jsonify({"rows": unique})


@attendance_bp.route("/attendance", methods=["POST"])
@require_auth
@require_role(*FRONT_DESK)
def register_attendance():
    """
    Regista se cada paciente faltou (no_show=True) ou veio (False) e publica o resultado no Kafka.
    Só grava consultas que já aconteceram (dia <= hoje, em UTC); as outras vêm em "ignored".
    A função record_attendance (database/schema.sql) grava as presenças e o audit_log numa só transação.
    """
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "O corpo do pedido tem de ser um objeto JSON"}), 400
    try:
        req = AttendanceRequest(**body)
    except ValidationError as e:
        return jsonify({"error": "Dados inválidos", "details": e.errors(include_url=False, include_context=False)}), 400

    db = current_app.extensions["supabase"]
    recorded_at = datetime.now(UTC)
    try:
        saved = (
            db.rpc(
                "record_attendance",
                {
                    "p_outcomes": [o.model_dump() for o in req.outcomes],
                    "p_today": recorded_at.date().isoformat(),
                    "p_user_id": g.user_id,
                    "p_request_id": g.get("request_id"),
                },
            )
            .execute()
            .data
        )
    except Exception:
        # Uma só transação: se falhar, não ficou nada gravado nem publicado
        current_app.logger.exception("Erro ao registar presenças")
        log_fields(outcomes=len(req.outcomes), saved=0)
        return jsonify({"error": "Erro interno ao guardar as presenças", "saved": 0}), 500

    # Publicar depois de gravar; uma falha do Kafka não desfaz as presenças (core/events.py)
    publish_outcomes(saved, recorded_at)

    saved_ids = {row["appointment_id"] for row in saved}
    ignored = [o.appointment_id for o in req.outcomes if o.appointment_id not in saved_ids]
    log_fields(outcomes=len(req.outcomes), saved=len(saved), ignored=len(ignored))
    return jsonify({"saved": len(saved), "ignored": ignored}), 200
