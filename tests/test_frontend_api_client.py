from datetime import date

import pytest

from api_client import APIClient
from fakes import FakeSupabase, PostgrestAPIError

PATIENT = {"patient_id": 1, "gender": "F", "age": 30, "neighbourhood": "CENTRO"}
APPOINTMENT = {"patient_id": 1, "appointment_day": "2030-01-01", "sms_received": True}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://localhost")
    monkeypatch.setenv("SUPABASE_KEY", "anon")
    c = APIClient()
    c.db = FakeSupabase({"appointments": [
        {"appointment_id": 1, "appointment_day": "2016-05-10", "no_show": True},
        {"appointment_id": 2, "appointment_day": "2016-04-29", "no_show": None},
        {"appointment_id": 3, "appointment_day": "2016-06-08", "no_show": False},
    ]})
    return c


@pytest.mark.parametrize("missing", ["SUPABASE_URL", "SUPABASE_KEY"])
def test_sem_chaves_falha_com_mensagem_clara(monkeypatch, missing):
    monkeypatch.setenv("SUPABASE_URL", "http://localhost")
    monkeypatch.setenv("SUPABASE_KEY", "anon")
    monkeypatch.delenv(missing)
    with pytest.raises(ValueError, match="SUPABASE_URL e SUPABASE_KEY"):
        APIClient()


def test_date_bounds(client):
    assert client.get_date_bounds() == (date(2016, 4, 29), date(2016, 6, 8))


def test_date_bounds_sem_consultas_devolve_hoje(client):
    client.db = FakeSupabase()
    assert client.get_date_bounds() == (date.today(), date.today())


def test_paciente_novo_insere_paciente_e_depois_consulta(client):
    client.create_appointment(PATIENT, APPOINTMENT, is_new_patient=True)
    assert [t for t, _ in client.db.inserts] == ["patients", "appointments"]


def test_paciente_existente_so_insere_consulta(client):
    client.create_appointment({}, APPOINTMENT, is_new_patient=False)
    assert [t for t, _ in client.db.inserts] == ["appointments"]


def test_so_pendentes_filtra_no_show_null(client):
    client.db.tables["appointment_overview"] = client.db.tables["appointments"]
    rows = client.get_predictions("2016-01-01", "2016-12-31", only_pending=True).execute().data
    assert [r["appointment_id"] for r in rows] == [2]


@pytest.mark.xfail(reason="BUG: paciente e consulta são dois inserts separados; se a consulta falhar o "
                          "paciente fica criado e o próximo envio dá 'Já existe um paciente com esse número'")
def test_falha_na_consulta_nao_deixa_paciente_orfao(client):
    client.db.fail_on["appointments"] = PostgrestAPIError("violates check constraint", code="23514")
    with pytest.raises(PostgrestAPIError):
        client.create_appointment(PATIENT, APPOINTMENT, is_new_patient=True)
    assert client.db.tables.get("patients", []) == []
