import streamlit as st
from dotenv import load_dotenv
from api_client import APIClient
from supabase import AuthApiError

load_dotenv()

# 1. CONFIGURAÇÃO DA PÁGINA (Sempre o primeiro comando)
st.set_page_config(page_title="Previsão de Faltas", page_icon="🏥", layout="wide")

# 2. ESCONDER A BARRA LATERAL IMEDIATAMENTE (Sem piscar!)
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

# 3. INICIALIZAR A API
if "api" not in st.session_state:
    st.session_state.api = APIClient()

def login_page():
    st.title("🏥 Previsão de Faltas a Consultas")

    with st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Entrar")

    if submitted:
        try:
            res = st.session_state.api.login(email, password)
            profile = st.session_state.api.get_user_profile(res.user.id)
            
            st.session_state.user_id = res.user.id
            
            if profile and profile[0].get("name"):
                st.session_state.user_name = profile[0]["name"]
            else:
                st.session_state.user_name = email.split("@")[0].capitalize()
                
            # 'receptionist' é o papel por omissão na tabela profiles
            st.session_state.user_role = profile[0]["role"] if profile else "receptionist"
            st.rerun()
            
        except AuthApiError:
            st.error("Email ou password errados.")
        except Exception:
            # Ex.: sem internet ou Supabase em baixo (o st.rerun() não é apanhado: não é um Exception)
            st.error("Não foi possível contactar o servidor de autenticação. Tenta novamente.")

# Se NÃO estiver logado, corre o login e pára (o CSS lá em cima já garantiu que não há barra)
if "user_id" not in st.session_state:
    login_page()
    st.stop()


# --- CABEÇALHO SUPERIOR (Quando já está logado) ---
# Os papéis possíveis são os do CHECK de profiles.role em database/schema.sql
cargos_bonitos = {
    "admin": "Administrador",
    "doctor": "Médico(a)",
    "receptionist": "Rececionista",
}
cargo_display = cargos_bonitos.get(st.session_state.user_role, "Utilizador")

col1, col2, col3 = st.columns([6, 3, 1])

with col1:
    st.subheader(f"👋 Bem-vindo(a), {st.session_state.user_name}!")

with col2:
    st.markdown(f"<div style='text-align: right; padding-top: 15px; color: gray;'>Cargo: <b>{cargo_display}</b></div>", unsafe_allow_html=True)

with col3:
    if st.button("Sair 🚪", use_container_width=True):
        st.session_state.api.logout()
        st.session_state.clear()
        st.rerun()

st.markdown("---")
st.write("👈 Escolha uma opção no menu lateral (Previsões, Nova Consulta ou Registar Presença) para começar a trabalhar.")