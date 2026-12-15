from datetime import date

import pandas as pd
import streamlit as st

from api_client import BackendError
from roles import FRONT_DESK

if "user_id" not in st.session_state:
    st.switch_page("app.py")

api = st.session_state.api

st.header("Registar presença")
# O backend recusa (403) quem não tem um destes papéis; aqui só se evita mostrar um formulário que ia falhar
if st.session_state.get("user_role") not in FRONT_DESK:
    st.warning("Só a receção e os administradores podem registar presenças.")
    st.stop()

st.caption(
    "Marca os pacientes que faltaram; os restantes ficam registados como presentes. "
    "Estes registos alimentam o histórico dos pacientes e o risco dos bairros usados nas previsões."
)

# Mensagem do último registo (sobrevive ao st.rerun)
saved = st.session_state.pop("attendance_saved", None)
if saved is not None:
    saved_count, total = saved
    st.success(f"{saved_count} consultas registadas.")
    if saved_count < total:
        st.warning(f"{total - saved_count} não foram gravadas: só é possível registar consultas que já aconteceram.")

day = st.date_input("Dia das consultas", value=date.today(), max_value=date.today())
# Cada clique na tabela volta a correr a página, e cada leitura no backend fica no audit_log. A lista do dia fica
# guardada na sessão: só se pede outra vez ao mudar de dia, ao carregar em Atualizar ou depois de gravar.
if st.button("Atualizar lista", key="refresh_attendance"):
    st.session_state.pop("pending_attendance", None)
try:
    cached = st.session_state.get("pending_attendance")
    if cached is None or cached[0] != day:
        st.session_state.pending_attendance = cached = (day, api.get_pending_attendance(day))
    rows = cached[1]
except BackendError as e:
    st.error(e.message)
    st.stop()

if not rows:
    st.info("Não há consultas por registar neste dia.")
    st.stop()

df = pd.DataFrame(rows)  # uma linha por consulta (o backend tira as repetidas)
df.insert(0, "no_show", False)

edited = st.data_editor(
    df,
    hide_index=True,
    width="stretch",
    disabled=[col for col in df.columns if col != "no_show"],
    column_config={
        "no_show": st.column_config.CheckboxColumn("Faltou"),
        "appointment_id": st.column_config.NumberColumn("Consulta", format="%d"),
        "patient_id": st.column_config.NumberColumn("Paciente", format="%d"),
        "probability": st.column_config.ProgressColumn("Risco previsto", format="%.2f", min_value=0, max_value=1),
    },
)

no_shows = {
    int(appointment_id): bool(no_show)
    for appointment_id, no_show in zip(edited["appointment_id"], edited["no_show"], strict=True)
}
missed = sum(no_shows.values())
if st.button(f"Guardar ({len(no_shows) - missed} presenças, {missed} faltas)", type="primary", key="save_attendance"):
    try:
        with st.spinner("A guardar..."):
            st.session_state.attendance_saved = (api.register_attendance(no_shows), len(no_shows))
    except BackendError as e:
        st.error(e.message)
        st.stop()
    st.session_state.pop("pending_attendance", None)  # as gravadas saem da lista
    st.rerun()
