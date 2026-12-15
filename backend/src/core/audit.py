"""Auditoria (FR-04): uma linha no audit_log por cada acesso a dados de pacientes.

As escritas gravam a auditoria na mesma transação (funções create_appointment_with_prediction e record_attendance
em database/schema.sql). As leituras chamam record_read() antes de devolver os dados: se a auditoria falhar, a rota
responde 500 e não mostra nada, para não haver leituras sem registo.
"""

from collections.abc import Iterable

from flask import current_app, g


def record_read(action: str, rows: Iterable[dict], details: dict | None = None) -> None:
    """Regista quem leu que consultas e pacientes (de rows), com os filtros do pedido em details."""
    rows = list(rows)
    appointment_ids = sorted({r["appointment_id"] for r in rows if r.get("appointment_id") is not None})
    patient_ids = sorted({r["patient_id"] for r in rows if r.get("patient_id") is not None})
    current_app.extensions["supabase"].table("audit_log").insert(
        {
            "user_id": g.user_id,
            "action": action,
            "appointment_ids": appointment_ids,
            "patient_ids": patient_ids,
            "details": details or {},
            "request_id": g.get("request_id"),
        }
    ).execute()
