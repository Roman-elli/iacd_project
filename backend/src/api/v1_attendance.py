from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request
from pydantic import ValidationError
from supabase import PostgrestAPIError

from api.auth import FRONT_DESK, require_auth, require_role
from core.observability import log_fields
from domain.schemas import AttendanceRequest
from noshow_shared.events import TOPIC_OUTCOMES, AppointmentOutcome

attendance_bp = Blueprint('attendance', __name__)


def publish_outcomes(appointment_ids: list[int], no_show: bool, recorded_at: datetime) -> None:
    """Um AppointmentOutcome por consulta gravada, com a chave do hospital (como as marcações)."""
    hospital_id = current_app.config["HOSPITAL_ID"]
    publisher = current_app.extensions["events"]
    for appointment_id in appointment_ids:
        event = AppointmentOutcome(appointment_id=appointment_id, no_show=no_show, recorded_at=recorded_at)
        publisher.publish(TOPIC_OUTCOMES, str(hospital_id), event)


@attendance_bp.route('/attendance', methods=['POST'])
@require_auth
@require_role(*FRONT_DESK)
def register_attendance():
    """
    Regista se cada paciente faltou (no_show=True) ou veio (False) e publica o resultado no Kafka.
    Só grava consultas que já aconteceram (dia <= hoje, em UTC); as outras vêm em "ignored".
    O backend escreve com a secret key, por isso é ele que aplica esta regra (o frontend já não tem UPDATE).
    """
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "O corpo do pedido tem de ser um objeto JSON"}), 400
    try:
        req = AttendanceRequest(**body)
    except ValidationError as e:
        return jsonify({"error": "Dados inválidos", "details": e.errors(include_url=False, include_context=False)}), 400

    db = current_app.extensions["supabase"]
    recorded_at = datetime.now(timezone.utc)
    today = recorded_at.date().isoformat()
    saved: list[int] = []
    try:
        # Dois updates (faltas e presenças). Cada um publica logo o que gravou: se o segundo falhar,
        # os eventos do primeiro não se perdem
        for value in (True, False):
            ids = [o.appointment_id for o in req.outcomes if o.no_show is value]
            if not ids:
                continue
            rows = (
                db.table("appointments")
                .update({"no_show": value})
                .in_("appointment_id", ids)
                .lte("appointment_day", today)
                .execute()
                .data
            )
            updated = [r["appointment_id"] for r in rows]
            saved += updated
            publish_outcomes(updated, value, recorded_at)
    except PostgrestAPIError:
        current_app.logger.exception("Erro da base de dados ao registar presenças")
        log_fields(outcomes=len(req.outcomes), saved=len(saved))
        return jsonify({"error": "Erro interno ao guardar as presenças", "saved": len(saved)}), 500
    except Exception:
        current_app.logger.exception("Erro ao registar presenças")
        log_fields(outcomes=len(req.outcomes), saved=len(saved))
        return jsonify({"error": "Erro interno ao processar o pedido", "saved": len(saved)}), 500

    saved_ids = set(saved)
    ignored = [o.appointment_id for o in req.outcomes if o.appointment_id not in saved_ids]
    log_fields(outcomes=len(req.outcomes), saved=len(saved), ignored=len(ignored))
    return jsonify({"saved": len(saved), "ignored": ignored}), 200
