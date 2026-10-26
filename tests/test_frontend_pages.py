"""Testes das páginas Streamlit com streamlit.testing (corre os scripts sem browser)."""
from datetime import date

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from api_client import APIClient  # noqa: E402
from fakes import FakeSupabase  # noqa: E402
from helpers import PROJECT_ROOT  # noqa: E402

FRONTEND = PROJECT_ROOT / "frontend" / "src"
USER_ID = "00000000-0000-0000-0000-000000000001"


class RecordingApi:
    def __init__(self):
        self.calls = []

    def create_appointment(self, patient_data, appointment_data, is_new_patient):
        self.calls.append((patient_data, appointment_data, is_new_patient))


def page(name, api, **state):
    at = AppTest.from_file(str(FRONTEND / name), default_timeout=30)
    at.session_state["user_id"] = USER_ID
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

def test_nova_consulta_paciente_existente():
    api = RecordingApi()
    at = submit_new_appointment(page("pages/nova_consulta.py", api), "123")
    assert not at.exception and at.success[0].value == "Consulta criada."
    patient, appt, is_new = api.calls[0]
    assert (patient, is_new) == ({}, False)
    assert appt["patient_id"] == 123 and appt["created_by"] == USER_ID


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
    patient, _, is_new = api.calls[0]
    assert is_new and patient["neighbourhood"] == "JARDIM DA PENHA" and patient["patient_id"] == 123


def test_nova_consulta_paciente_novo_com_espacos_no_numero():
    api = RecordingApi()
    submit_new_appointment(page("pages/nova_consulta.py", api), " 123 ", neighbourhood="CENTRO")
    patient, appt, _ = api.calls[0]
    assert patient["patient_id"] == appt["patient_id"] == 123


# ---------------------------------------------------------------- Previsões

OVERVIEW = [
    {"appointment_id": 1, "appointment_day": "2016-05-02", "patient_id": 1, "gender": "F", "age": 30,
     "neighbourhood": "CENTRO", "sms_received": True, "probability": 0.8, "model_name": "LightGBM_v1", "no_show": None},
    {"appointment_id": 2, "appointment_day": "2016-05-03", "patient_id": 2, "gender": "M", "age": 50,
     "neighbourhood": "CENTRO", "sms_received": False, "probability": 0.1, "model_name": "LightGBM_v1", "no_show": None},
    {"appointment_id": 3, "appointment_day": "2016-05-04", "patient_id": 3, "gender": "F", "age": 70,
     "neighbourhood": "CENTRO", "sms_received": False, "probability": None, "model_name": None, "no_show": None},
]


@pytest.fixture
def previsoes_api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://localhost")
    monkeypatch.setenv("SUPABASE_KEY", "anon")
    api = APIClient()
    api.db = FakeSupabase({"appointments": OVERVIEW, "appointment_overview": OVERVIEW})
    return api


def test_previsoes_tabela_ordenada_por_probabilidade(previsoes_api):
    at = page("pages/previsoes.py", previsoes_api)
    assert not at.exception
    df = at.dataframe[0].value
    assert df["probability"].tolist() == [0.8, 0.1]


def test_previsoes_metricas(previsoes_api):
    at = page("pages/previsoes.py", previsoes_api)
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Consultas"] == "3"
    assert metrics["Com previsão"] == "2"
    assert metrics["Sem previsão"] == "1"
    assert metrics["Risco alto (≥ 50%)"] == "1"


def test_previsoes_contagens_nao_descarregam_linhas(previsoes_api):
    counts = previsoes_api.get_prediction_counts("2016-01-01", "2016-12-31", False, 0.5)
    assert counts == {"total": 3, "predicted": 2, "high_risk": 1}
    pending = previsoes_api.get_prediction_counts("2016-05-03", "2016-12-31", True, 0.5)
    assert pending == {"total": 2, "predicted": 1, "high_risk": 0}


# ---------------------------------------------------------------- Página principal

def test_cargo_de_todos_os_papeis_da_bd(schema_sql):
    import re

    roles = re.findall(r"'(\w+)'", re.search(r"CHECK \(role IN \((.*?)\)\)", schema_sql).group(1))
    assert roles == ["admin", "doctor", "receptionist"]
    for role in roles:
        at = page("app.py", RecordingApi(), user_name="Ana", user_role=role)
        cargo = next(m.value for m in at.markdown if "Cargo:" in m.value)
        assert "Utilizador" not in cargo, role
