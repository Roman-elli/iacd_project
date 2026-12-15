"""Frontend (APIClient) a falar com o backend real (Flask via WSGI), sem rede e com o Supabase em memória.
Garante que o pedido que o frontend monta é o que a rota do backend aceita."""

from datetime import date, timedelta

import httpx
import pytest

from api_client import APIClient, BackendError
from core.ml_engine import MLEngine
from support.backend_app import EXISTING_PATIENT, NEW_PATIENT, load_backend_app
from support.fakes import FakeMLEngine, FakeSupabase

USER_ID = "00000000-0000-0000-0000-000000000001"
TOKEN = "token-da-ana"
NEXT_WEEK = date.today() + timedelta(days=7)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(MLEngine, "_instance", FakeMLEngine(probability=0.65))
    fake = FakeSupabase({"patients": [EXISTING_PATIENT], "appointments": []})
    fake.add_staff(TOKEN, USER_ID)  # o backend valida este token e o perfil...
    fake.auth.session_token = TOKEN  # ...que é o da sessão do frontend
    return fake


@pytest.fixture
def frontend(db, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://localhost")
    monkeypatch.setenv("SUPABASE_KEY", "anon")
    backend = load_backend_app().create_app(db=db)
    client = APIClient(http=httpx.Client(base_url="http://backend", transport=httpx.WSGITransport(app=backend)))
    client.db = db
    return client


def test_paciente_novo_de_ponta_a_ponta(frontend, db):
    result = frontend.create_appointment(50, NEXT_WEEK, True, NEW_PATIENT)
    assert (result["probability"], result["predicted_no_show"]) == (0.65, True)
    assert db.inserted("patients")[0]["patient_id"] == 50
    appointment = db.inserted("appointments")[0]
    assert (appointment["appointment_day"], appointment["created_by"]) == (NEXT_WEEK.isoformat(), USER_ID)


def test_paciente_existente_de_ponta_a_ponta(frontend, db):
    result = frontend.create_appointment(7, NEXT_WEEK, False)
    assert result["appointment_id"] == db.inserted("predictions")[0]["appointment_id"]


def test_erro_de_validacao_do_backend_chega_ao_frontend(frontend):
    with pytest.raises(BackendError) as e:
        frontend.create_appointment(7, date.today() - timedelta(days=2), False)
    assert e.value.status == 400 and "passado" in e.value.message


def test_paciente_inexistente(frontend):
    with pytest.raises(BackendError) as e:
        frontend.create_appointment(12345, NEXT_WEEK, False)
    assert e.value.status == 404


def test_registar_presenca_de_ponta_a_ponta(frontend, db):
    past, future = (date.today() - timedelta(days=1)).isoformat(), NEXT_WEEK.isoformat()
    db.tables["appointments"] = [
        {"appointment_id": 20, "patient_id": 7, "appointment_day": past, "no_show": None},
        {"appointment_id": 21, "patient_id": 7, "appointment_day": future, "no_show": None},
    ]
    assert frontend.register_attendance({20: True, 21: False}) == 1
    assert {r["appointment_id"]: r["no_show"] for r in db.tables["appointments"]} == {20: True, 21: None}
