from flask import Blueprint, current_app, jsonify

from api.auth import FRONT_DESK, require_auth, require_role
from core.audit import record_read
from core.observability import log_fields

patients_bp = Blueprint("patients", __name__)

# O que a receção precisa para confirmar que o número é do paciente certo, antes de marcar
SUMMARY_COLUMNS = "patient_id, gender, age, neighbourhood"


@patients_bp.route("/patients/<int:patient_id>", methods=["GET"])
@require_auth
@require_role(*FRONT_DESK)
def get_patient(patient_id: int):
    """
    Resumo de um paciente (género, idade e bairro), ou 404. Só quem marca consultas: serve para confirmar o número
    antes de marcar (melhoria 10). A consulta fica no audit_log (view_patient), também quando o paciente não existe.
    """
    db = current_app.extensions["supabase"]
    try:
        rows = db.table("patients").select(SUMMARY_COLUMNS).eq("patient_id", patient_id).limit(1).execute().data
        record_read("view_patient", [{"patient_id": patient_id}], details={"found": bool(rows)})
    except Exception:
        current_app.logger.exception("Erro ao ler o paciente")
        return jsonify({"error": "Erro interno ao ler o paciente"}), 500

    log_fields(patient_id=patient_id, found=bool(rows))
    if not rows:
        return jsonify({"error": "Paciente não encontrado"}), 404
    return jsonify(rows[0])
