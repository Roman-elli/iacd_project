import pandas as pd
import streamlit as st

from api_client import BackendError

if "user_id" not in st.session_state:
    st.switch_page("app.py")

api = st.session_state.api

# Nomes das ações do audit_log (CHECK em database/schema.sql)
ACTIONS = {
    "create_appointment": "Marcou consulta",
    "register_attendance": "Registou presenças",
    "view_predictions": "Viu previsões",
    "view_pending_attendance": "Viu consultas por registar",
    "view_audit": "Viu a auditoria",
    "view_patient": "Verificou paciente",
}

st.header("Auditoria")
# O backend recusa (403) quem não é admin; aqui só se evita mostrar uma página que ia falhar
if st.session_state.get("user_role") != "admin":
    st.warning("Só os administradores podem ver a auditoria.")
    st.stop()

st.caption(
    "Cada marcação, registo de presenças e leitura de dados de pacientes fica registado: quem, o quê, "
    "que consultas e pacientes, e quando. Esta consulta também fica registada."
)

patient = st.text_input("Número do paciente (vazio: todos)").strip()
if patient and not patient.isdigit():
    st.error("O número do paciente só tem algarismos.")
    st.stop()

try:
    rows = api.get_audit(patient_id=int(patient) if patient else None)
except BackendError as e:
    st.error(e.message)
    st.stop()

if not rows:
    st.info("Não há registos para este filtro.")
    st.stop()

df = pd.DataFrame(rows)
df["action"] = df["action"].map(ACTIONS).fillna(df["action"])
df["patients"] = df["patient_ids"].map(lambda ids: ", ".join(map(str, ids[:10])) + (" …" if len(ids) > 10 else ""))
df["appointments"] = df["appointment_ids"].map(len)
df["created_at"] = pd.to_datetime(df["created_at"])
st.dataframe(
    df[["created_at", "user_name", "user_role", "action", "patients", "appointments", "request_id"]],
    hide_index=True,
    width="stretch",
    column_config={
        "created_at": st.column_config.DatetimeColumn("Quando", format="YYYY-MM-DD HH:mm:ss"),
        "user_name": "Funcionário",
        "user_role": "Papel",
        "action": "Ação",
        "patients": "Pacientes",
        "appointments": st.column_config.NumberColumn("Consultas", format="%d"),
        "request_id": "Pedido",
    },
)
