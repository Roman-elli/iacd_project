import json
from datetime import date

import httpx
import pytest

from api_client import APIClient, BackendError
from fakes import FakeSupabase

TOKEN = "token-da-sessao"
PATIENT = {"gender": "F", "age": 30, "neighbourhood": "CENTRO", "scholarship": False, "hipertension": True,
           "diabetes": False, "alcoholism": False, "handcap": 0}


class FakeBackend:
    """Backend simulado com httpx.MockTransport: guarda os pedidos e devolve a resposta configurada."""

    def __init__(self, status=201, body=None, error=None):
        self.status, self.body, self.error = status, body, error
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise self.error
        body = self.body if self.body is not None else {"appointment_id": 1001, "probability": 0.3, "predicted_no_show": False}
        return httpx.Response(self.status, json=body)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://localhost")
    monkeypatch.setenv("SUPABASE_KEY", "anon")


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def client(backend):
    c = APIClient(http=httpx.Client(base_url="http://backend", transport=httpx.MockTransport(backend)))
    c.db = FakeSupabase({"appointments": [
        {"appointment_id": 1, "appointment_day": "2016-05-10", "no_show": True},
        {"appointment_id": 2, "appointment_day": "2016-04-29", "no_show": None},
        {"appointment_id": 3, "appointment_day": "2016-06-08", "no_show": False},
    ]})
    c.db.auth.session_token = TOKEN
    return c


@pytest.mark.parametrize("missing", ["SUPABASE_URL", "SUPABASE_KEY"])
def test_sem_chaves_falha_com_mensagem_clara(monkeypatch, missing):
    monkeypatch.delenv(missing)
    with pytest.raises(ValueError, match="SUPABASE_URL e SUPABASE_KEY"):
        APIClient()


def test_date_bounds(client):
    assert client.get_date_bounds() == (date(2016, 4, 29), date(2016, 6, 8))


def test_date_bounds_sem_consultas_devolve_hoje(client):
    client.db = FakeSupabase()
    assert client.get_date_bounds() == (date.today(), date.today())


def test_so_pendentes_filtra_no_show_null(client):
    client.db.tables["appointment_overview"] = client.db.tables["appointments"]
    rows = client.get_predictions("2016-01-01", "2016-12-31", only_pending=True).execute().data
    assert [r["appointment_id"] for r in rows] == [2]


# ---------------------------------------------------------------- criar consulta (backend)

def test_cria_consulta_no_backend_com_o_token_da_sessao(client, backend):
    result = client.create_appointment(123, date(2030, 1, 15), True, PATIENT)
    assert result == {"appointment_id": 1001, "probability": 0.3, "predicted_no_show": False}
    request = backend.requests[0]
    assert (request.method, request.url.path) == ("POST", "/api/v1/predict-and-save")
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content) == {
        "patient_id": 123,
        "is_new_patient": True,
        "patient_data": PATIENT,
        "appointment_data": {"appointment_day": "2030-01-15", "sms_received": True},
    }


def test_paciente_existente_nao_envia_dados_do_paciente(client, backend):
    client.create_appointment(7, date(2030, 1, 15), False)
    body = json.loads(backend.requests[0].content)
    assert (body["is_new_patient"], body["patient_data"]) == (False, None)


def test_nao_grava_diretamente_no_supabase(client):
    client.create_appointment(123, date(2030, 1, 15), True, PATIENT)
    assert client.db.inserts == []


def test_sem_sessao_nao_chama_o_backend(client, backend):
    client.db.auth.session_token = None
    with pytest.raises(BackendError, match="sessão expirou"):
        client.create_appointment(7, date(2030, 1, 15), False)
    assert backend.requests == []


@pytest.mark.parametrize("status,body,message", [
    (409, {"error": "Já existe um paciente com esse número"}, "Já existe um paciente com esse número"),
    (401, {"error": "Sessão inválida ou expirada"}, "A sessão expirou. Volta a entrar."),
    (400, {"error": "Dados inválidos", "details": [{"msg": "Value error, A data da consulta não pode estar no passado"}]},
     "Dados inválidos: Value error, A data da consulta não pode estar no passado"),
    (500, {"error": "Erro interno ao processar o pedido"}, "Erro interno ao processar o pedido"),
])
def test_erros_do_backend_viram_mensagens(client, backend, status, body, message):
    backend.status, backend.body = status, body
    with pytest.raises(BackendError) as e:
        client.create_appointment(7, date(2030, 1, 15), False)
    assert (e.value.status, e.value.message) == (status, message)


def test_backend_em_baixo(client, backend):
    backend.error = httpx.ConnectError("connection refused")
    with pytest.raises(BackendError, match="Não foi possível contactar o serviço de previsões"):
        client.create_appointment(7, date(2030, 1, 15), False)


# ---------------------------------------------------------------- registar presença

def test_consultas_por_registar_de_um_dia(client):
    client.db.tables["appointment_overview"] = [
        {"appointment_id": 1, "appointment_day": "2016-04-29", "patient_id": 9, "no_show": None},
        {"appointment_id": 2, "appointment_day": "2016-04-29", "patient_id": 3, "no_show": None},
        {"appointment_id": 3, "appointment_day": "2016-04-29", "patient_id": 5, "no_show": True},
        {"appointment_id": 4, "appointment_day": "2016-04-30", "patient_id": 1, "no_show": None},
    ]
    rows = client.get_pending_attendance(date(2016, 4, 29))
    assert [r["appointment_id"] for r in rows] == [2, 1]  # ordenadas por paciente


def test_registar_presenca_envia_ao_backend_com_o_token(client, backend):
    backend.status, backend.body = 200, {"saved": 3, "ignored": []}
    assert client.register_attendance({10: True, 11: False, 12: False}) == 3
    [request] = backend.requests
    assert request.url.path == "/api/v1/attendance"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content) == {"outcomes": [
        {"appointment_id": 10, "no_show": True}, {"appointment_id": 11, "no_show": False},
        {"appointment_id": 12, "no_show": False}]}
    assert client.db.updates == []          # o frontend já não grava diretamente


def test_registar_presenca_com_erro_do_backend(client, backend):
    backend.status, backend.body = 500, {"error": "Erro interno ao guardar as presenças", "saved": 0}
    with pytest.raises(BackendError) as e:
        client.register_attendance({10: True})
    assert e.value.status == 500 and e.value.message == "Erro interno ao guardar as presenças"
