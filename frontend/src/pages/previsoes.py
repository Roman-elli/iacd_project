import pandas as pd
import streamlit as st

from api_client import BackendError

if "user_id" not in st.session_state:
    st.switch_page("app.py")

api = st.session_state.api
MAX_ROWS = 500

st.header("Previsões")

try:
    first_day, last_day = api.get_date_bounds()
except BackendError as e:
    st.error(e.message)
    st.stop()
col1, col2, col3 = st.columns([2, 2, 1])
period = col1.date_input("Período", value=(first_day, last_day))
min_prob = col2.slider("Pontuação de risco mínima", 0.0, 1.0, 0.0, 0.05)
only_pending = col3.checkbox("Só consultas por registar")

if len(period) != 2:
    st.info("Escolhe a data de fim do período.")
    st.stop()
start, end = period

# O backend devolve as contagens e as linhas numa só leitura, que fica no audit_log
try:
    result = api.get_predictions(start, end, only_pending, min_probability=min_prob, limit=MAX_ROWS)
except BackendError as e:
    st.error(e.message)
    st.stop()
counts, rows = result["counts"], result["rows"]

m1, m2, m3, m4 = st.columns(4)
m1.metric("Consultas", counts["total"])
m2.metric("Com previsão", counts["predicted"])
m3.metric("Sem previsão", counts["total"] - counts["predicted"])
m4.metric("Risco alto", counts["high_risk"])

if not rows:
    st.info("Não há previsões para estes filtros.")
    st.stop()

st.caption(
    "A pontuação das consultas futuras é atualizada todos os dias com o histórico do paciente, as faltas do "
    'bairro e o modelo atual; "Na marcação" é a pontuação do dia em que a consulta foi marcada.'
)
df = pd.DataFrame(rows).reindex(
    columns=[
        "appointment_day",
        "patient_id",
        "gender",
        "age",
        "neighbourhood",
        "sms_received",
        "probability",
        "initial_probability",
        "updated_at",
        "model_name",
        "no_show",
    ]
)
df["updated_at"] = pd.to_datetime(df["updated_at"], utc=True)
st.dataframe(
    df,
    hide_index=True,
    width="stretch",
    column_config={
        "appointment_day": st.column_config.DateColumn("Dia da consulta"),
        "patient_id": st.column_config.NumberColumn("Paciente", format="%d"),
        "probability": st.column_config.ProgressColumn("Pontuação de risco", format="%.2f", min_value=0, max_value=1),
        "initial_probability": st.column_config.NumberColumn("Na marcação", format="%.2f"),
        "updated_at": st.column_config.DatetimeColumn("Atualizada", format="DD/MM/YYYY HH:mm"),
        "model_name": st.column_config.TextColumn("Modelo"),
        "sms_received": st.column_config.CheckboxColumn("SMS"),
        "no_show": st.column_config.CheckboxColumn("Faltou"),
    },
)

st.download_button("Descarregar CSV", df.to_csv(index=False), "previsoes.csv", "text/csv")
