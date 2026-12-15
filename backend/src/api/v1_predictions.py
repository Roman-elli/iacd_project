from flask import Blueprint, current_app, jsonify

from api.auth import require_auth
from api.query import parse_query
from core.audit import record_read
from core.observability import log_fields
from domain.schemas import PredictionsQuery

predictions_bp = Blueprint("predictions", __name__)

# Colunas da vista appointment_overview que a página Previsões mostra
OVERVIEW_COLUMNS = (
    "appointment_id, appointment_day, patient_id, gender, age, neighbourhood, sms_received, "
    "probability, model_name, predicted_no_show, initial_probability, scored_by, updated_at, no_show"
)


def _overview(q: PredictionsQuery, columns: str, **select_options):
    query = (
        current_app.extensions["supabase"]
        .table("appointment_overview")
        .select(columns, **select_options)
        .gte("appointment_day", q.start.isoformat())
        .lte("appointment_day", q.end.isoformat())
    )
    return query.is_("no_show", "null") if q.only_pending else query


@predictions_bp.route("/predictions", methods=["GET"])
@require_auth
def list_predictions():
    """
    Previsões de um período, da pontuação mais alta para a mais baixa (no máximo `limit`), e as contagens do
    período inteiro. Os três papéis leem. A leitura fica no audit_log com as consultas e os pacientes mostrados.
    Risco alto = predicted_no_show, a decisão da pontuação atual com o threshold do modelo: a da marcação, ou a do
    job Spark diário (FR-01) para as consultas futuras. initial_probability é a pontuação da marcação.
    """
    q, error = parse_query(PredictionsQuery)
    if error:
        return error

    def count():
        # count="exact" + head=True: a BD conta sem devolver as linhas
        return _overview(q, "appointment_id", count="exact", head=True)

    try:
        counts = {
            "total": count().execute().count or 0,
            "predicted": count().not_.is_("probability", "null").execute().count or 0,
            "high_risk": count().eq("predicted_no_show", True).execute().count or 0,
        }
        rows = (
            _overview(q, OVERVIEW_COLUMNS)
            .gte("probability", q.min_probability)
            .order("probability", desc=True)
            .limit(q.limit)
            .execute()
            .data
        )
        record_read("view_predictions", rows, details={**q.model_dump(mode="json"), "rows": len(rows)})
    except Exception:
        current_app.logger.exception("Erro ao ler as previsões")
        return jsonify({"error": "Erro interno ao ler as previsões"}), 500

    log_fields(rows=len(rows))
    return jsonify({"counts": counts, "rows": rows})


@predictions_bp.route("/appointments/date-range", methods=["GET"])
@require_auth
def appointments_date_range():
    """Primeiro e último dia com consultas (o período por omissão da página Previsões). Não tem dados de
    pacientes, por isso não fica no audit_log."""
    db = current_app.extensions["supabase"]
    try:
        first = db.table("appointments").select("appointment_day").order("appointment_day").limit(1).execute().data
        last = (
            db.table("appointments")
            .select("appointment_day")
            .order("appointment_day", desc=True)
            .limit(1)
            .execute()
            .data
        )
    except Exception:
        current_app.logger.exception("Erro ao ler o intervalo de datas")
        return jsonify({"error": "Erro interno ao ler as datas das consultas"}), 500
    return jsonify(
        {"first": first[0]["appointment_day"] if first else None, "last": last[0]["appointment_day"] if last else None}
    )
