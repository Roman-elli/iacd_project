import os
from datetime import date, datetime, timezone

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from supabase import AuthApiError, Client, PostgrestAPIError, create_client

load_dotenv()

st.set_page_config(page_title="Previsão de Faltas", page_icon="🏥", layout="wide")

HIGH_RISK_THRESHOLD = 0.5  # probabilidade a partir da qual uma consulta é "risco alto"
MAX_ROWS = 500             # máximo de linhas mostradas na tabela


def new_client() -> Client:
    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])


# --- Login -------------------------------------------------------------------

def login_page():
    st.title("🏥 Previsão de Faltas a Consultas")

    with st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Entrar")

    if submitted:
        # Um cliente por sessão do browser: cada utilizador fica com o seu próprio JWT
        client = new_client()
        try:
            res = client.auth.sign_in_with_password({"email": email, "password": password})
        except AuthApiError:
            st.error("Email ou password errados.")
            return

        profile = client.table("profiles").select("name, role").eq("id", res.user.id).execute().data
        st.session_state.client = client
        st.session_state.user_id = res.user.id
        st.session_state.user_name = profile[0]["name"] if profile else res.user.email
        st.session_state.user_role = profile[0]["role"] if profile else None
        st.rerun()


def logout():
    st.session_state.client.auth.sign_out()
    st.session_state.clear()


# --- Previsões ---------------------------------------------------------------

def date_bounds(client: Client) -> tuple[date, date]:
    """Primeiro e último dia com consultas, para o filtro de datas."""
    first = client.table("appointments").select("appointment_day").order("appointment_day").limit(1).execute().data
    last = client.table("appointments").select("appointment_day").order("appointment_day", desc=True).limit(1).execute().data
    if not first:
        return date.today(), date.today()
    return date.fromisoformat(first[0]["appointment_day"]), date.fromisoformat(last[0]["appointment_day"])


def predictions_page(client: Client):
    st.header("Previsões")

    first_day, last_day = date_bounds(client)
    col1, col2, col3 = st.columns([2, 2, 1])
    period = col1.date_input("Período", value=(first_day, last_day))
    min_prob = col2.slider("Probabilidade mínima de falta", 0.0, 1.0, 0.0, 0.05)
    only_pending = col3.checkbox("Só consultas futuras", help="Consultas que ainda não aconteceram")

    if len(period) != 2:
        st.info("Escolhe a data de fim do período.")
        st.stop()
    start, end = period

    def overview(columns="*", count=None, head=None):
        query = (
            client.table("appointment_overview")
            .select(columns, count=count, head=head)
            .gte("appointment_day", start.isoformat())
            .lte("appointment_day", end.isoformat())
        )
        if only_pending:
            query = query.is_("no_show", "null")
        return query

    total = overview("appointment_id", count="exact", head=True).execute().count or 0
    predicted = overview("appointment_id", count="exact", head=True).gte("probability", 0).execute().count or 0
    high_risk = overview("appointment_id", count="exact", head=True).gte("probability", HIGH_RISK_THRESHOLD).execute().count or 0

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Consultas", total)
    m2.metric("Com previsão", predicted)
    m3.metric("Sem previsão", total - predicted)
    m4.metric(f"Risco alto (≥ {HIGH_RISK_THRESHOLD:.0%})", high_risk)

    # gte exclui as consultas sem previsão (probability NULL)
    rows = (
        overview()
        .gte("probability", min_prob)
        .order("probability", desc=True)
        .limit(MAX_ROWS)
        .execute()
        .data
    )
    if not rows:
        st.info("Não há previsões para estes filtros.")
        return

    df = pd.DataFrame(rows)[[
        "appointment_day", "patient_id", "gender", "age", "neighbourhood",
        "sms_received", "probability", "model_name", "no_show",
    ]]
    st.dataframe(
        df,
        hide_index=True,
        width="stretch",
        column_config={
            "appointment_day": st.column_config.DateColumn("Dia da consulta"),
            "patient_id": st.column_config.NumberColumn("Paciente", format="%d"),
            "gender": "Género",
            "age": "Idade",
            "neighbourhood": "Bairro",
            "sms_received": st.column_config.CheckboxColumn("SMS"),
            "probability": st.column_config.ProgressColumn("Prob. de faltar", format="percent", min_value=0, max_value=1),
            "model_name": "Modelo",
            "no_show": st.column_config.CheckboxColumn("Faltou"),
        },
    )
    if len(rows) == MAX_ROWS:
        st.caption(f"A mostrar as {MAX_ROWS} consultas com maior risco. Usa os filtros para afinar.")

    st.download_button("Descarregar CSV", df.to_csv(index=False), "previsoes.csv", "text/csv")


# --- Nova consulta -----------------------------------------------------------

def new_appointment_page(client: Client):
    st.header("Nova consulta")
    st.caption("A previsão é calculada na próxima execução do job de previsão.")

    # Fora do form para o formulário mudar logo ao ativar
    is_new_patient = st.toggle("Paciente novo")

    with st.form("new_appointment", clear_on_submit=True):
        patient_id = st.text_input("Número do paciente")

        if is_new_patient:
            st.subheader("Dados do paciente")
            c1, c2, c3 = st.columns(3)
            gender = c1.selectbox("Género", ["F", "M"])
            age = c2.number_input("Idade", min_value=0, max_value=120, value=30)
            neighbourhood = c3.text_input("Bairro")
            c1, c2, c3, c4, c5 = st.columns(5)
            scholarship = c1.checkbox("Bolsa Família")
            hipertension = c2.checkbox("Hipertensão")
            diabetes = c3.checkbox("Diabetes")
            alcoholism = c4.checkbox("Alcoolismo")
            handcap = c5.number_input("Deficiência (0-4)", min_value=0, max_value=4, value=0)

        st.subheader("Consulta")
        c1, c2 = st.columns(2)
        appointment_day = c1.date_input("Dia da consulta", min_value=date.today())
        sms_received = c2.checkbox("SMS de lembrete enviado")

        submitted = st.form_submit_button("Criar consulta")

    if not submitted:
        return
    if not patient_id.strip().isdigit():
        st.error("O número do paciente tem de ser um número inteiro.")
        return
    if is_new_patient and not neighbourhood.strip():
        st.error("Indica o bairro do paciente.")
        return

    try:
        if is_new_patient:
            client.table("patients").insert({
                "patient_id": int(patient_id),
                "gender": gender,
                "age": age,
                "neighbourhood": neighbourhood.strip().upper(),
                "scholarship": scholarship,
                "hipertension": hipertension,
                "diabetes": diabetes,
                "alcoholism": alcoholism,
                "handcap": handcap,
            }).execute()

        client.table("appointments").insert({
            "patient_id": int(patient_id),
            "scheduled_at": datetime.now(timezone.utc).isoformat(),
            "appointment_day": appointment_day.isoformat(),
            "sms_received": sms_received,
            "created_by": st.session_state.user_id,
        }).execute()
    except PostgrestAPIError as e:
        if e.code == "23505":
            st.error("Já existe um paciente com esse número.")
        elif e.code == "23503":
            st.error("Esse paciente não existe. Ativa \"Paciente novo\" para o registar.")
        else:
            st.error(f"Erro ao guardar: {e.message}")
        return

    st.success("Consulta criada.")


# --- Navegação ---------------------------------------------------------------

if "client" not in st.session_state:
    login_page()
    st.stop()

with st.sidebar:
    st.markdown(f"**{st.session_state.user_name}**")
    if st.session_state.user_role:
        st.caption(st.session_state.user_role)
    page = st.radio("Página", ["Previsões", "Nova consulta"], label_visibility="collapsed")
    st.button("Sair", on_click=logout)

if page == "Previsões":
    predictions_page(st.session_state.client)
else:
    new_appointment_page(st.session_state.client)
