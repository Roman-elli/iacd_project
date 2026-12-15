import streamlit as st
from dotenv import load_dotenv
from supabase import AuthApiError

from api_client import APIClient

load_dotenv()

st.set_page_config(page_title="Previsão de Faltas", layout="wide")

if "user_id" not in st.session_state:
    st.markdown(
        """
        <style>
            /* Força a barra e o botão de expandir a não renderizarem desde o milissegundo 0 */
            [data-testid="stSidebar"] { display: none !important; }
            [data-testid="collapsedControl"] { display: none !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )

if "api" not in st.session_state:
    st.session_state.api = APIClient()


def login_page():
    st.title("Previsão de Faltas a Consultas")

    with st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Entrar")

    if submitted:
        try:
            res = st.session_state.api.login(email, password)
            profile = st.session_state.api.get_user_profile(res.user.id)
        except AuthApiError:
            st.error("Email ou password errados.")
            return
        except Exception:
            st.error("Não foi possível contactar o servidor de autenticação. Tenta novamente.")
            return

        # Só os funcionários (linha em profiles) entram; o RLS e o backend também recusam as outras contas
        if not profile:
            st.session_state.api.logout()
            st.error("Esta conta não tem perfil de funcionário. Fala com o administrador.")
            return

        st.session_state.user_id = res.user.id
        st.session_state.user_name = profile[0].get("name") or email.split("@")[0].capitalize()
        st.session_state.user_role = profile[0]["role"]
        st.rerun()


if "user_id" not in st.session_state:
    login_page()
    st.stop()


# --- CABEÇALHO SUPERIOR ---
# Os papéis possíveis são os do CHECK de profiles.role em database/schema.sql
cargos_bonitos = {
    "admin": "Administrador",
    "doctor": "Médico(a)",
    "receptionist": "Rececionista",
}
cargo_display = cargos_bonitos.get(st.session_state.user_role, "Utilizador")

col1, col2, col3 = st.columns([6, 3, 1])

with col1:
    st.subheader(f"Bem-vindo(a), {st.session_state.user_name}!")

with col2:
    st.markdown(
        f"<div style='text-align: right; padding-top: 15px; color: gray;'>Cargo: <b>{cargo_display}</b></div>",
        unsafe_allow_html=True,
    )

with col3:
    if st.button("Sair", use_container_width=True):
        st.session_state.api.logout()
        st.session_state.clear()
        st.rerun()

st.markdown("---")
st.write(
    "Escolha uma opção no menu lateral (Previsões, Nova Consulta, Registar Presença ou, para administradores, "
    "Auditoria) para começar a trabalhar."
)
