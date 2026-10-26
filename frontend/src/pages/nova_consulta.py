import streamlit as st
from datetime import date, datetime, timezone
from supabase import PostgrestAPIError

if "user_id" not in st.session_state:
    st.switch_page("app.py")

api = st.session_state.api

st.header("Nova consulta")
st.caption("A previsão é calculada na próxima execução do job de previsão.")

is_new_patient = st.toggle("Paciente novo")

with st.form("new_appointment", clear_on_submit=True):
    # strip() uma única vez: o mesmo valor é usado no paciente e na consulta
    patient_id = st.text_input("Número do paciente").strip()

    # Dicionário vazio se não for paciente novo
    patient_data = {}
    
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
        
        patient_data = {
            "patient_id": int(patient_id) if patient_id.isdigit() else 0,
            "gender": gender,
            "age": age,
            "neighbourhood": neighbourhood.strip().upper(),
            "scholarship": scholarship,
            "hipertension": hipertension,
            "diabetes": diabetes,
            "alcoholism": alcoholism,
            "handcap": handcap,
        }

    st.subheader("Consulta")
    c1, c2 = st.columns(2)
    appointment_day = c1.date_input("Dia da consulta", min_value=date.today())
    sms_received = c2.checkbox("SMS de lembrete enviado")

    submitted = st.form_submit_button("Criar consulta")

if submitted:
    if not patient_id.isdigit():
        st.error("O número do paciente tem de ser um número inteiro.")
        st.stop()
        
    if is_new_patient and not patient_data.get("neighbourhood"):
        st.error("Indica o bairro do paciente.")
        st.stop()

    appointment_data = {
        "patient_id": int(patient_id),
        "scheduled_at": datetime.now(timezone.utc).isoformat(),
        "appointment_day": appointment_day.isoformat(),
        "sms_received": sms_received,
        "created_by": st.session_state.user_id,
    }

    try:
        # AQUI MUDAMOS! Chamamos a API em vez de fazer insert direto.
        api.create_appointment(patient_data, appointment_data, is_new_patient)
        st.success("Consulta criada.")
        
    except PostgrestAPIError as e:
        if e.code == "23505":
            st.error("Já existe um paciente com esse número.")
        elif e.code == "23503":
            st.error("Esse paciente não existe. Ativa \"Paciente novo\" para o registar.")
        else:
            st.error(f"Erro ao guardar: {e.message}")