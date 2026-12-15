import streamlit as st
from datetime import date

from api_client import BackendError
from roles import FRONT_DESK

if "user_id" not in st.session_state:
    st.switch_page("app.py")

api = st.session_state.api

st.header("Nova consulta")
# O backend recusa (403) quem não tem um destes papéis; aqui só se evita mostrar um formulário que ia falhar
if st.session_state.get("user_role") not in FRONT_DESK:
    st.warning("Só a receção e os administradores podem marcar consultas.")
    st.stop()

st.caption("A pontuação de risco de falta é calculada pelo modelo no momento da marcação.")

is_new_patient = st.toggle("Paciente novo")

with st.form("new_appointment", clear_on_submit=True):
    patient_id = st.text_input("Número do paciente").strip()

    patient_data = None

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

    if is_new_patient and not patient_data["neighbourhood"]:
        st.error("Indica o bairro do paciente.")
        st.stop()

    try:
        with st.spinner("A calcular a previsão..."):
            result = api.create_appointment(int(patient_id), appointment_day, sms_received, patient_data)
    except BackendError as e:
        if e.status == 404:
            st.error("Esse paciente não existe. Ativa \"Paciente novo\" para o registar.")
        else:
            st.error(e.message)
        st.stop()

    st.success(f"Consulta n.º {result['appointment_id']} criada.")
    st.metric("Pontuação de risco", f"{result['probability']:.2f}")
    if result["predicted_no_show"]:
        st.warning("Risco alto de falta: considera ligar ao paciente a confirmar a consulta.")
