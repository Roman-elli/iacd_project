"""Testes da rota POST /api/v1/attendance (registar presenças e faltas) com um Supabase em memória."""

from datetime import date, timedelta

import pytest

from core.ml_engine import MLEngine
from support.backend_app import TOKEN, USER_ID, load_backend_app
from support.fakes import FakeMLEngine, FakePublisher, FakeSupabase, PostgrestAPIError

TODAY = date.today()
PAST = (TODAY - timedelta(days=3)).isoformat()
FUTURE = (TODAY + timedelta(days=30)).isoformat()


@pytest.fixture
def db():
    fake = FakeSupabase(
        {
            "appointments": [
                {"appointment_id": 10, "patient_id": 7, "appointment_day": PAST, "no_show": None},
                {"appointment_id": 11, "patient_id": 8, "appointment_day": PAST, "no_show": None},
                {"appointment_id": 12, "patient_id": 9, "appointment_day": TODAY.isoformat(), "no_show": None},
                {"appointment_id": 13, "patient_id": 9, "appointment_day": FUTURE, "no_show": None},
            ]
        }
    )
    fake.add_staff(TOKEN, USER_ID)
    return fake


@pytest.fixture
def events():
    return FakePublisher()


@pytest.fixture
def client(db, events, monkeypatch):
    monkeypatch.setattr(MLEngine, "_instance", FakeMLEngine())
    app = load_backend_app().create_app(db=db, events=events)
    app.config["TESTING"] = True
    return app.test_client()


def post(client, outcomes, token=TOKEN, request_id=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if request_id:
        headers["X-Request-ID"] = request_id
    payload = {"outcomes": [{"appointment_id": i, "no_show": v} for i, v in outcomes.items()]}
    return client.post("/api/v1/attendance", json=payload, headers=headers)


def no_shows(db):
    return {r["appointment_id"]: r["no_show"] for r in db.tables["appointments"]}


def test_grava_faltas_e_presencas(client, db):
    r = post(client, {10: True, 11: False, 12: False})
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"saved": 3, "ignored": []}
    assert no_shows(db) == {10: True, 11: False, 12: False, 13: None}


def test_consultas_futuras_sao_ignoradas(client, db):
    r = post(client, {10: True, 13: True})
    assert r.get_json() == {"saved": 1, "ignored": [13]}
    assert no_shows(db)[13] is None


def test_consulta_inexistente_e_ignorada(client):
    assert post(client, {10: False, 999: True}).get_json() == {"saved": 1, "ignored": [999]}


def test_publica_um_resultado_por_consulta_gravada(client, events):
    post(client, {10: True, 11: False, 13: True})
    published = {event.appointment_id: (topic, key, event.no_show) for topic, key, event in events.published}
    assert published == {10: ("appointment-outcomes", "0", True), 11: ("appointment-outcomes", "0", False)}
    assert all(event.recorded_at.tzinfo is not None for _, _, event in events.published)


def test_falha_da_bd_nao_grava_nem_publica_nada(client, db, events):
    """record_attendance é uma transação: se falhar, não há presenças a meio nem eventos de presenças por gravar."""
    db.fail_on_rpc = PostgrestAPIError("ligação perdida", code="08006")
    r = post(client, {10: True, 11: False})
    assert r.status_code == 500 and r.get_json() == {"error": "Erro interno ao guardar as presenças", "saved": 0}
    assert no_shows(db)[10] is None and events.published == [] and db.audit() == []


def test_regista_as_presencas_no_audit_log(client, db):
    post(client, {10: True, 11: False, 13: True}, request_id="presencas-1")
    [row] = db.audit()
    assert (row["user_id"], row["action"], row["appointment_ids"], row["patient_ids"], row["request_id"]) == (
        USER_ID,
        "register_attendance",
        [10, 11],
        [7, 8],
        "presencas-1",
    )
    assert row["details"] == {"no_shows": 1, "requested": 3}


@pytest.mark.parametrize("token", [None, "token-errado"])
def test_sem_sessao_valida_e_recusado(client, db, events, token):
    assert post(client, {10: True}, token=token).status_code == 401
    assert no_shows(db)[10] is None and events.published == []


@pytest.mark.parametrize(
    "payload",
    [
        {"outcomes": []},
        {"outcomes": [{"appointment_id": 10, "no_show": True}, {"appointment_id": 10, "no_show": False}]},
        {"outcomes": [{"appointment_id": 0, "no_show": True}]},
        {"outcomes": [{"appointment_id": 10}]},
        {"outcomes": [{"appointment_id": i, "no_show": False} for i in range(1, 502)]},
        {},
    ],
)
def test_pedidos_invalidos_dao_400(client, events, payload):
    r = client.post("/api/v1/attendance", json=payload, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 400
    assert events.published == []


def test_corpo_que_nao_e_json_da_400(client):
    r = client.post("/api/v1/attendance", data="x", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 400
