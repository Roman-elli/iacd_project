"""Papéis no backend: só funcionários (linha em profiles) passam o require_auth, e só receptionist e admin escrevem."""

from datetime import date, timedelta

import pytest

from core.ml_engine import MLEngine
from core.observability import request_logger
from support.backend_app import EXISTING_PATIENT, body, load_backend_app
from support.fakes import FakeMLEngine, FakePublisher, FakeSupabase, PostgrestAPIError

USER_ID = "00000000-0000-0000-0000-000000000009"
TOKEN = "token-do-utilizador"
PAST = (date.today() - timedelta(days=3)).isoformat()


def make_db(role):
    db = FakeSupabase(
        {
            "patients": [EXISTING_PATIENT],
            "appointments": [{"appointment_id": 10, "patient_id": 7, "appointment_day": PAST, "no_show": None}],
        }
    )
    db.add_staff(TOKEN, USER_ID, role=role)
    return db


def make_client(db, events, monkeypatch):
    monkeypatch.setattr(MLEngine, "_instance", FakeMLEngine())
    app = load_backend_app().create_app(db=db, events=events)
    app.config["TESTING"] = True
    return app.test_client()


def predict(client):
    return client.post("/api/v1/predict-and-save", json=body(), headers={"Authorization": f"Bearer {TOKEN}"})


def attendance(client):
    return client.post(
        "/api/v1/attendance",
        json={"outcomes": [{"appointment_id": 10, "no_show": True}]},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )


ENDPOINTS = {"predict-and-save": predict, "attendance": attendance}


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize(
    "role, message",
    [
        (None, "Esta conta não tem perfil de funcionário"),
        ("doctor", "O seu papel não permite esta ação"),
    ],
)
def test_sem_perfil_ou_doctor_recebe_403_e_nada_e_gravado(monkeypatch, endpoint, role, message):
    db, events = make_db(role), FakePublisher()
    r = ENDPOINTS[endpoint](make_client(db, events, monkeypatch))
    assert r.status_code == 403
    assert r.get_json() == {"error": message}
    assert db.rpc_calls == [] and db.updates == [] and events.published == []


@pytest.mark.parametrize("role", ["receptionist", "admin"])
def test_rececao_e_admin_marcam_e_registam_presencas(monkeypatch, role):
    db, events = make_db(role), FakePublisher()
    client = make_client(db, events, monkeypatch)
    assert predict(client).status_code == 201
    assert attendance(client).get_json() == {"saved": 1, "ignored": []}
    assert len(events.published) == 2


def test_erro_ao_ler_o_perfil_da_500_sem_detalhes(monkeypatch):
    db = make_db("receptionist")
    client = make_client(db, FakePublisher(), monkeypatch)
    db.unreachable = PostgrestAPIError("ligação recusada a 10.0.0.1")
    r = predict(client)
    assert r.status_code == 500
    assert r.get_json() == {"error": "Erro interno ao verificar o utilizador"}


def test_o_papel_fica_na_linha_de_log(monkeypatch, caplog):
    request_logger.addHandler(caplog.handler)
    caplog.set_level("INFO", logger=request_logger.name)
    try:
        attendance(make_client(make_db("doctor"), FakePublisher(), monkeypatch))
    finally:
        request_logger.removeHandler(caplog.handler)
    [line] = [r.getMessage() for r in caplog.records if r.name == request_logger.name]
    assert "status=403" in line and f"user={USER_ID}" in line and "role=doctor" in line
