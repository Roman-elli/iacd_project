from flask import Blueprint, current_app, jsonify

from api.auth import require_auth, require_role
from api.query import parse_query
from core.audit import record_read
from core.observability import log_fields
from domain.schemas import AuditQuery

audit_bp = Blueprint('audit', __name__)


@audit_bp.route('/audit', methods=['GET'])
@require_auth
@require_role("admin")
def list_audit():
    """
    Últimos registos do audit_log (os mais recentes primeiro), opcionalmente só os de um paciente: "quem viu o
    paciente Y?". Só o admin. Cada registo vem com o nome e o papel do funcionário; esta consulta também fica
    registada (view_audit).
    """
    q, error = parse_query(AuditQuery)
    if error:
        return error

    db = current_app.extensions["supabase"]
    try:
        query = db.table("audit_log").select("*").order("audit_id", desc=True).limit(q.limit)
        if q.patient_id is not None:
            query = query.contains("patient_ids", [q.patient_id])
        rows = query.execute().data

        user_ids = sorted({r["user_id"] for r in rows})
        staff = {}
        if user_ids:
            profiles = db.table("profiles").select("id, name, role").in_("id", user_ids).execute().data
            staff = {p["id"]: p for p in profiles}
        for row in rows:
            profile = staff.get(row["user_id"], {})
            row["user_name"], row["user_role"] = profile.get("name"), profile.get("role")

        record_read("view_audit", [], details={"patient_id": q.patient_id, "rows": len(rows)})
    except Exception:
        current_app.logger.exception("Erro ao ler a auditoria")
        return jsonify({"error": "Erro interno ao ler a auditoria"}), 500

    log_fields(rows=len(rows))
    return jsonify({"rows": rows})
