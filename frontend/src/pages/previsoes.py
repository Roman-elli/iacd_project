import streamlit as st
import pandas as pd

# Redirecionar se aceder diretamente à página sem login
if "user_id" not in st.session_state:
    st.switch_page("app.py")

api = st.session_state.api
MAX_ROWS = 500

st.header("Previsões")

first_day, last_day = api.get_date_bounds()
col1, col2, col3 = st.columns([2, 2, 1])
period = col1.date_input("Período", value=(first_day, last_day))
min_prob = col2.slider("Probabilidade mínima de falta", 0.0, 1.0, 0.0, 0.05)
only_pending = col3.checkbox("Só consultas futuras")

if len(period) != 2:
    st.info("Escolhe a data de fim do período.")
    st.stop()
start, end = period

counts = api.get_prediction_counts(start.isoformat(), end.isoformat(), only_pending)

m1, m2, m3, m4 = st.columns(4)
m1.metric("Consultas", counts["total"])
m2.metric("Com previsão", counts["predicted"])
m3.metric("Sem previsão", counts["total"] - counts["predicted"])
# Mesmo critério do aviso em "Nova consulta": o threshold do modelo, gravado com cada previsão
m4.metric("Risco alto", counts["high_risk"])

rows = (
    api.get_predictions(start.isoformat(), end.isoformat(), only_pending)
    .gte("probability", min_prob)
    .order("probability", desc=True)
    .limit(MAX_ROWS)
    .execute()
    .data
)

if not rows:
    st.info("Não há previsões para estes filtros.")
    st.stop()

df = pd.DataFrame(rows)[["appointment_day", "patient_id", "gender", "age", "neighbourhood", "sms_received", "probability", "model_name", "no_show"]]
st.dataframe(
    df,
    hide_index=True,
    width="stretch",
    column_config={
        "appointment_day": st.column_config.DateColumn("Dia da consulta"),
        "patient_id": st.column_config.NumberColumn("Paciente", format="%d"),
        "probability": st.column_config.ProgressColumn("Prob. de faltar", format="percent", min_value=0, max_value=1),
        "sms_received": st.column_config.CheckboxColumn("SMS"),
        "no_show": st.column_config.CheckboxColumn("Faltou"),
    },
)

st.download_button("Descarregar CSV", df.to_csv(index=False), "previsoes.csv", "text/csv")