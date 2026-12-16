"""Testes das páginas Streamlit com streamlit.testing (corre os scripts sem browser)."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")
import httpx  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from api_client import APIClient, BackendError  # noqa: E402
from core.ml_engine import MLEngine  # noqa: E402
from support.backend_app import load_backend_app  # noqa: E402
from support.fakes import FakeMLEngine, FakePublisher, FakeSupabase  # noqa: E402
from support.helpers import PROJECT_ROOT  # noqa: E402

FRONTEND = PROJECT_ROOT / "frontend" / "src"
USER_ID = "00000000-0000-0000-0000-000000000001"


class RecordingApi:
    """Substitui o APIClient na página Nova consulta: guarda as chamadas e devolve uma previsão."""

    def __init__(self, probability=0.3, error=None, patients=None):
        self.calls = []
        self.probability = probability
        self.error = error
        self.patients = patients or {}

    def get_patient(self, patient_id):
        self.calls.append(dict(get_patient=patient_id))
        if patient_id not in self.patients:
            raise BackendError("Paciente não encontrado", 404)
        return self.patients[patient_id]

    def create_appointment(self, patient_id, appointment_day, sms_received, patient_data=None):
        self.calls.append(
            dict(
                patient_id=patient_id,
                appointment_day=appointment_day,
                sms_received=sms_received,
                patient_data=patient_data,
            )
        )
        if self.error:
            raise self.error
        return {"appointment_id": 1001, "probability": self.probability, "predicted_no_show": self.probability >= 0.5}


def page(name, api, **state):
    """Corre a página com sessão iniciada; o papel é receptionist, salvo se vier em state."""
    at = AppTest.from_file(str(FRONTEND / name), default_timeout=30)
    at.session_state["user_id"] = USER_ID
    at.session_state["user_role"] = "receptionist"
    at.session_state["api"] = api
    for key, value in state.items():
        at.session_state[key] = value
    return at.run()


def submit_new_appointment(at, patient_id, neighbourhood=None):
    if neighbourhood is not None:
        at.toggle[0].set_value(True).run()
        at.text_input[1].input(neighbourhood)
    at.text_input[0].input(patient_id)
    at.button[0].click().run()
    return at


# ---------------------------------------------------------------- Nova consulta


def test_nova_consulta_paciente_existente_mostra_a_previsao():
    api = RecordingApi(probability=0.3)
    at = submit_new_appointment(page("pages/nova_consulta.py", api), "123")
    assert not at.exception and at.success[0].value == "Consulta n.º 1001 criada."
    assert at.metric[0].value == "0.30"
    assert len(at.warning) == 0
    call = api.calls[0]
    assert (call["patient_id"], call["patient_data"], call["appointment_day"]) == (123, None, date.today())


def test_nova_consulta_risco_alto_mostra_aviso():
    at = submit_new_appointment(page("pages/nova_consulta.py", RecordingApi(probability=0.8)), "123")
    assert at.metric[0].value == "0.80"
    assert "Risco alto" in at.warning[0].value


@pytest.mark.parametrize(
    "error,message",
    [
        (BackendError("Paciente não encontrado", 404), "Esse paciente não existe."),
        (BackendError("Já existe um paciente com esse número", 409), "Já existe um paciente com esse número"),
        (BackendError("Não foi possível contactar o serviço de previsões."), "Não foi possível contactar"),
    ],
)
def test_nova_consulta_mostra_erros_do_backend(error, message):
    at = submit_new_appointment(page("pages/nova_consulta.py", RecordingApi(error=error)), "123")
    assert at.error[0].value.startswith(message)
    assert len(at.success) == 0


def test_nova_consulta_rejeita_numero_invalido():
    api = RecordingApi()
    at = submit_new_appointment(page("pages/nova_consulta.py", api), "12a")
    assert at.error[0].value.startswith("O número do paciente")
    assert api.calls == []


def test_nova_consulta_paciente_novo_exige_bairro():
    api = RecordingApi()
    at = submit_new_appointment(page("pages/nova_consulta.py", api), "123", neighbourhood="   ")
    assert at.error[0].value == "Indica o bairro do paciente."
    assert api.calls == []


def test_nova_consulta_paciente_novo_normaliza_bairro():
    api = RecordingApi()
    submit_new_appointment(page("pages/nova_consulta.py", api), "123", neighbourhood="  jardim da penha ")
    call = api.calls[0]
    assert call["patient_id"] == 123 and call["patient_data"]["neighbourhood"] == "JARDIM DA PENHA"


def test_nova_consulta_paciente_novo_com_espacos_no_numero():
    api = RecordingApi()
    submit_new_appointment(page("pages/nova_consulta.py", api), " 123 ", neighbourhood="CENTRO")
    assert api.calls[0]["patient_id"] == 123


def test_nova_consulta_com_erro_mantem_os_campos():
    """Melhoria 14: um 409 (ou 400) não apaga o que se escreveu."""
    error = BackendError("Já existe um paciente com esse número", 409)
    at = submit_new_appointment(
        page("pages/nova_consulta.py", RecordingApi(error=error)), "123", neighbourhood="CENTRO"
    )
    assert at.error[0].value.startswith("Já existe")
    assert (at.text_input[0].value, at.text_input[1].value) == ("123", "CENTRO")


def test_nova_consulta_criada_limpa_o_formulario():
    at = submit_new_appointment(page("pages/nova_consulta.py", RecordingApi()), "123")
    assert at.success[0].value == "Consulta n.º 1001 criada."
    assert at.text_input[0].value == ""


def test_verificar_paciente_mostra_o_resumo_sem_marcar():
    """Melhoria 10: confirmar de quem é o número antes de marcar."""
    api = RecordingApi(patients={123: {"patient_id": 123, "gender": "F", "age": 30, "neighbourhood": "CENTRO"}})
    at = page("pages/nova_consulta.py", api)
    at.text_input[0].input("123")
    at.button[1].click().run()
    assert at.info[0].value == "Paciente n.º 123: F, 30 anos, CENTRO."
    assert api.calls == [{"get_patient": 123}]
    assert at.text_input[0].value == "123"

    at.text_input[0].input("124")
    at.button[1].click().run()
    assert at.error[0].value == "Paciente não encontrado."


def test_paciente_novo_nao_tem_botao_verificar():
    at = page("pages/nova_consulta.py", RecordingApi())
    assert [b.label for b in at.button] == ["Criar consulta", "Verificar paciente"]
    at.toggle[0].set_value(True).run()
    assert [b.label for b in at.button] == ["Criar consulta"]


# ---------------------------------------------------------------- Registar presença


def backend_api(monkeypatch, tables, role="receptionist"):
    """APIClient ligado ao backend verdadeiro (Flask via WSGI, sem rede) com uma BD em memória e um funcionário
    com este papel. As leituras e as escritas passam pelo backend, como no cluster."""
    monkeypatch.setenv("SUPABASE_URL", "http://localhost")
    monkeypatch.setenv("SUPABASE_KEY", "anon")
    db = FakeSupabase(tables)
    db.auth.session_token = "token"
    db.add_staff("token", USER_ID, role=role)
    monkeypatch.setattr(MLEngine, "_instance", FakeMLEngine())
    backend = load_backend_app().create_app(db=db, events=FakePublisher())
    api = APIClient(http=httpx.Client(base_url="http://backend", transport=httpx.WSGITransport(app=backend)))
    api.db = db
    return api


def attendance_api(monkeypatch, day=None):
    day = (day or date.today()).isoformat()
    overview = [
        {
            "appointment_id": 1,
            "appointment_day": day,
            "patient_id": 9,
            "gender": "F",
            "age": 30,
            "neighbourhood": "CENTRO",
            "probability": 0.7,
            "no_show": None,
        },
        {
            "appointment_id": 2,
            "appointment_day": day,
            "patient_id": 3,
            "gender": "M",
            "age": 50,
            "neighbourhood": "CENTRO",
            "probability": 0.1,
            "no_show": None,
        },
    ]
    # Como na BD real, a vista mostra logo o que se grava na tabela
    return backend_api(monkeypatch, {"appointment_overview": overview, "appointments": overview})


def test_registar_presenca_lista_consultas_pendentes_do_dia(monkeypatch):
    at = page("pages/registar_presenca.py", attendance_api(monkeypatch))
    assert not at.exception
    assert at.button(key="save_attendance").label == "Guardar (2 presenças, 0 faltas)"


def test_registar_presenca_guarda_e_confirma(monkeypatch):
    api = attendance_api(monkeypatch)
    at = page("pages/registar_presenca.py", api)
    at.button(key="save_attendance").click().run()
    assert {r["appointment_id"]: r["no_show"] for r in api.db.tables["appointments"]} == {1: False, 2: False}
    assert at.success[0].value == "2 consultas registadas."
    assert at.info[0].value == "Não há consultas por registar neste dia."


def test_registar_presenca_guarda_a_lista_na_sessao(monkeypatch):
    """Cliques na tabela voltam a correr a página, mas não pedem a lista outra vez: o audit_log fica com uma leitura."""
    api = attendance_api(monkeypatch)
    at = page("pages/registar_presenca.py", api)
    at.run()
    at.run()
    assert len(api.db.audit("view_pending_attendance")) == 1
    at.button(key="refresh_attendance").click().run()
    assert len(api.db.audit("view_pending_attendance")) == 2


def test_registar_presenca_pede_outra_vez_ao_mudar_de_dia(monkeypatch):
    api = attendance_api(monkeypatch)
    at = page("pages/registar_presenca.py", api)
    yesterday = date.today() - timedelta(days=1)
    at.date_input[0].set_value(yesterday).run()
    assert at.info[0].value == "Não há consultas por registar neste dia."
    days = [r["details"]["day"] for r in api.db.audit("view_pending_attendance")]
    assert days == [date.today().isoformat(), yesterday.isoformat()]


def test_registar_presenca_volta_a_pedir_depois_de_gravar(monkeypatch):
    api = attendance_api(monkeypatch)
    at = page("pages/registar_presenca.py", api)
    at.button(key="save_attendance").click().run()
    assert len(api.db.audit("view_pending_attendance")) == 2


def test_registar_presenca_sem_consultas(monkeypatch):
    api = attendance_api(monkeypatch, day=date(2016, 4, 29))
    at = page("pages/registar_presenca.py", api)
    assert at.info[0].value == "Não há consultas por registar neste dia."


# ---------------------------------------------------------------- Previsões

OVERVIEW = [
    {
        "appointment_id": 1,
        "appointment_day": "2016-05-02",
        "patient_id": 1,
        "gender": "F",
        "age": 30,
        "neighbourhood": "CENTRO",
        "sms_received": True,
        "probability": 0.8,
        "model_name": "LightGBM_v1",
        "predicted_no_show": True,
        "initial_probability": 0.45,
        "scored_by": "spark",
        "updated_at": "2016-05-01T02:00:12+00:00",
        "no_show": None,
    },
    # Acima de 0,5 mas abaixo do threshold do modelo: não é risco alto
    {
        "appointment_id": 2,
        "appointment_day": "2016-05-03",
        "patient_id": 2,
        "gender": "M",
        "age": 50,
        "neighbourhood": "CENTRO",
        "sms_received": False,
        "probability": 0.55,
        "model_name": "LightGBM_v1",
        "predicted_no_show": False,
        "no_show": None,
    },
    {
        "appointment_id": 3,
        "appointment_day": "2016-05-04",
        "patient_id": 3,
        "gender": "F",
        "age": 70,
        "neighbourhood": "CENTRO",
        "sms_received": False,
        "probability": None,
        "model_name": None,
        "predicted_no_show": None,
        "no_show": None,
    },
]


@pytest.fixture
def previsoes_api(monkeypatch):
    return backend_api(monkeypatch, {"appointments": OVERVIEW, "appointment_overview": OVERVIEW}, role="doctor")


def test_previsoes_tabela_ordenada_por_probabilidade(previsoes_api):
    at = page("pages/previsoes.py", previsoes_api, user_role="doctor")
    assert not at.exception
    df = at.dataframe[0].value
    assert df["probability"].tolist() == [0.8, 0.55]


def test_previsoes_mostra_a_pontuacao_da_marcacao_e_a_atualizacao(previsoes_api):
    """FR-01: a consulta 1 foi pontuada outra vez pelo job diário (0,45 na marcação, 0,80 agora)."""
    at = page("pages/previsoes.py", previsoes_api, user_role="doctor")
    df = at.dataframe[0].value
    assert df["initial_probability"].iloc[0] == 0.45
    assert str(df["updated_at"].iloc[0]) == "2016-05-01 02:00:12+00:00"
    assert df["initial_probability"].isna().iloc[1]


def test_previsoes_metricas(previsoes_api):
    at = page("pages/previsoes.py", previsoes_api, user_role="doctor")
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Consultas"] == "3"
    assert metrics["Com previsão"] == "2"
    assert metrics["Sem previsão"] == "1"
    assert metrics["Risco alto"] == "1"


def test_previsoes_ficam_no_audit_log(previsoes_api):
    page("pages/previsoes.py", previsoes_api, user_role="doctor")
    [row] = previsoes_api.db.audit("view_predictions")
    assert (row["user_id"], row["patient_ids"]) == (USER_ID, [1, 2])


def test_previsoes_com_o_backend_em_baixo_mostra_o_erro(monkeypatch):
    api = backend_api(monkeypatch, {})
    api.http = httpx.Client(
        base_url="http://backend",
        transport=httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectError("connection refused"))),
    )
    at = page("pages/previsoes.py", api)
    assert not at.exception
    assert at.error[0].value.startswith("Não foi possível contactar o serviço de previsões")


# ---------------------------------------------------------------- Auditoria


def test_auditoria_mostra_quem_viu_o_que(monkeypatch):
    api = backend_api(monkeypatch, {"appointments": OVERVIEW, "appointment_overview": OVERVIEW}, role="admin")
    page("pages/previsoes.py", api, user_role="admin")
    at = page("pages/auditoria.py", api, user_role="admin")
    assert not at.exception
    df = at.dataframe[0].value
    assert df[["user_name", "user_role", "action", "patients"]].values.tolist() == [
        ["Ana", "admin", "Viu previsões", "1, 2"]
    ]


def test_auditoria_mostra_a_verificacao_de_um_paciente(monkeypatch):
    patient = {"patient_id": 1, "gender": "F", "age": 30, "neighbourhood": "CENTRO"}
    api = backend_api(monkeypatch, {"patients": [patient]}, role="admin")
    api.get_patient(1)
    at = page("pages/auditoria.py", api, user_role="admin")
    assert at.dataframe[0].value["action"].tolist() == ["Verificou paciente"]


def test_auditoria_filtra_por_paciente(monkeypatch):
    api = backend_api(monkeypatch, {"appointments": OVERVIEW, "appointment_overview": OVERVIEW}, role="admin")
    page("pages/previsoes.py", api, user_role="admin")
    at = page("pages/auditoria.py", api, user_role="admin")
    at.text_input[0].input("99").run()
    assert at.info[0].value == "Não há registos para este filtro."


@pytest.mark.parametrize("role", ["receptionist", "doctor"])
def test_so_o_admin_ve_a_pagina_de_auditoria(monkeypatch, role):
    api = backend_api(monkeypatch, {}, role=role)
    at = page("pages/auditoria.py", api, user_role=role)
    assert at.warning[0].value == "Só os administradores podem ver a auditoria."
    assert api.db.audit() == []


# ---------------------------------------------------------------- Página principal


def test_cargo_de_todos_os_papeis_da_bd(schema_sql):
    import re

    roles = re.findall(r"'(\w+)'", re.search(r"CHECK \(role IN \((.*?)\)\)", schema_sql).group(1))
    assert roles == ["admin", "doctor", "receptionist"]
    for role in roles:
        at = page("app.py", RecordingApi(), user_name="Ana", user_role=role)
        cargo = next(m.value for m in at.markdown if "Cargo:" in m.value)
        assert "Utilizador" not in cargo, role


# ---------------------------------------------------------------- Login e papéis


class LoginApi:
    """Substitui o APIClient no login: o Supabase Auth aceita a password e devolve este perfil."""

    def __init__(self, profile):
        self.profile = profile
        self.logged_out = False

    def login(self, email, password):
        return SimpleNamespace(user=SimpleNamespace(id=USER_ID))

    def get_user_profile(self, user_id):
        return self.profile

    def logout(self):
        self.logged_out = True


def login(api):
    at = AppTest.from_file(str(FRONTEND / "app.py"), default_timeout=30)
    at.session_state["api"] = api
    at.run()
    at.text_input[0].input("ana@clinica.pt")
    at.text_input[1].input("segredo")
    at.button[0].click().run()
    return at


def test_login_com_perfil_guarda_nome_e_papel():
    at = login(LoginApi([{"name": "Ana", "role": "doctor"}]))
    assert not at.exception
    assert (at.session_state["user_id"], at.session_state["user_name"], at.session_state["user_role"]) == (
        USER_ID,
        "Ana",
        "doctor",
    )


def test_login_sem_perfil_faz_logout_e_nao_entra():
    api = LoginApi([])
    at = login(api)
    assert api.logged_out
    assert "user_id" not in at.session_state
    assert at.error[0].value == "Esta conta não tem perfil de funcionário. Fala com o administrador."


@pytest.mark.parametrize(
    "name, message",
    [
        ("pages/nova_consulta.py", "Só a receção e os administradores podem marcar consultas."),
        ("pages/registar_presenca.py", "Só a receção e os administradores podem registar presenças."),
    ],
)
def test_doctor_nao_ve_os_formularios_de_escrita(name, message):
    at = page(name, RecordingApi(), user_role="doctor")
    assert not at.exception
    assert at.warning[0].value == message
    assert len(at.button) == 0 and len(at.text_input) == 0


def test_admin_ve_o_formulario_de_nova_consulta():
    at = page("pages/nova_consulta.py", RecordingApi(), user_role="admin")
    assert not at.warning and len(at.text_input) >= 1
