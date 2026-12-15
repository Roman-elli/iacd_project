"""Leituras pelo backend e auditoria (FR-04): cada acesso a dados de pacientes fica no audit_log."""

import pytest

from core.ml_engine import MLEngine
from support.backend_app import body, load_backend_app
from support.fakes import FakeMLEngine, FakePublisher, FakeSupabase, PostgrestAPIError

STAFF = {  # token -> (user id, papel)
    "t-rececao": ("00000000-0000-0000-0000-00000000000a", "receptionist"),
    "t-medico": ("00000000-0000-0000-0000-00000000000b", "doctor"),
    "t-admin": ("00000000-0000-0000-0000-00000000000c", "admin"),
}
RECEPTION_ID = STAFF["t-rececao"][0]

OVERVIEW = [
    {
        "appointment_id": 1,
        "appointment_day": "2016-05-02",
        "patient_id": 11,
        "gender": "F",
        "age": 30,
        "neighbourhood": "CENTRO",
        "sms_received": True,
        "probability": 0.8,
        "model_name": "LightGBM_v1",
        "predicted_no_show": True,
        "no_show": None,
    },
    {
        "appointment_id": 2,
        "appointment_day": "2016-05-03",
        "patient_id": 12,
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
        "patient_id": 13,
        "gender": "F",
        "age": 70,
        "neighbourhood": "CENTRO",
        "sms_received": False,
        "probability": None,
        "model_name": None,
        "predicted_no_show": None,
        "no_show": None,
    },
    {
        "appointment_id": 4,
        "appointment_day": "2016-05-04",
        "patient_id": 11,
        "gender": "F",
        "age": 30,
        "neighbourhood": "CENTRO",
        "sms_received": True,
        "probability": 0.2,
        "model_name": "LightGBM_v1",
        "predicted_no_show": False,
        "no_show": True,
    },
]


@pytest.fixture
def db():
    fake = FakeSupabase(
        {
            "appointment_overview": OVERVIEW,
            "appointments": [
                {k: r[k] for k in ("appointment_id", "appointment_day", "patient_id", "no_show")} for r in OVERVIEW
            ],
            "patients": [
                {
                    "patient_id": 7,
                    "gender": "M",
                    "age": 40,
                    "neighbourhood": "CENTRO",
                    "scholarship": False,
                    "hipertension": False,
                    "diabetes": False,
                    "alcoholism": False,
                    "handcap": 0,
                }
            ],
        }
    )
    for token, (user_id, role) in STAFF.items():
        fake.add_staff(token, user_id, role=role, name=role.capitalize())
    return fake


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(MLEngine, "_instance", FakeMLEngine())
    app = load_backend_app().create_app(db=db, events=FakePublisher())
    app.config["TESTING"] = True
    return app.test_client()


def get(client, path, token="t-rececao", **params):
    headers = {"Authorization": f"Bearer {token}", "X-Request-ID": "leitura-1"} if token else {}
    return client.get(path, query_string=params, headers=headers)


# ---------------------------------------------------------------- GET /api/v1/predictions


def test_previsoes_com_contagens_e_ordenadas_por_pontuacao(client):
    r = get(client, "/api/v1/predictions", start="2016-05-01", end="2016-05-31")
    assert r.status_code == 200, r.get_json()
    data = r.get_json()
    assert data["counts"] == {"total": 4, "predicted": 3, "high_risk": 1}
    assert [row["probability"] for row in data["rows"]] == [0.8, 0.55, 0.2]


def test_previsoes_so_pendentes_e_pontuacao_minima(client):
    data = get(
        client, "/api/v1/predictions", start="2016-05-01", end="2016-05-31", only_pending="true", min_probability=0.6
    ).get_json()
    assert data["counts"] == {"total": 3, "predicted": 2, "high_risk": 1}
    assert [row["appointment_id"] for row in data["rows"]] == [1]


def test_leitura_das_previsoes_fica_no_audit_log(client, db):
    get(client, "/api/v1/predictions", start="2016-05-01", end="2016-05-31", limit=2)
    [row] = db.audit()
    assert (row["user_id"], row["action"], row["request_id"]) == (RECEPTION_ID, "view_predictions", "leitura-1")
    # Só o que foi mostrado (limit=2), sem repetir pacientes
    assert (row["appointment_ids"], row["patient_ids"]) == ([1, 2], [11, 12])
    assert row["details"] == {
        "start": "2016-05-01",
        "end": "2016-05-31",
        "only_pending": False,
        "min_probability": 0.0,
        "limit": 2,
        "rows": 2,
    }


@pytest.mark.parametrize("token", ["t-rececao", "t-medico", "t-admin"])
def test_os_tres_papeis_leem_as_previsoes(client, token):
    assert get(client, "/api/v1/predictions", token=token, start="2016-05-01", end="2016-05-31").status_code == 200


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"start": "2016-05-31", "end": "2016-05-01"},
        {"start": "2016-05-01", "end": "2016-05-31", "limit": 501},
        {"start": "2016-05-01", "end": "2016-05-31", "min_probability": 2},
    ],
)
def test_parametros_invalidos_dao_400_sem_auditoria(client, db, params):
    r = get(client, "/api/v1/predictions", **params)
    assert r.status_code == 400 and r.get_json()["error"] == "Parâmetros inválidos"
    assert db.audit() == []


def test_sem_auditoria_nao_ha_dados(client, db):
    """Se o registo no audit_log falhar, a rota não devolve as linhas que leu."""
    db.fail_on["audit_log"] = PostgrestAPIError("audit_log indisponível")
    r = get(client, "/api/v1/predictions", start="2016-05-01", end="2016-05-31")
    assert r.status_code == 500
    assert r.get_json() == {"error": "Erro interno ao ler as previsões"}


def test_sem_login_nao_le_nem_audita(client, db):
    assert get(client, "/api/v1/predictions", token=None, start="2016-05-01", end="2016-05-31").status_code == 401
    assert db.audit() == []


# ---------------------------------------------------------------- GET /api/v1/appointments/date-range


def test_intervalo_de_datas_sem_auditoria(client, db):
    assert get(client, "/api/v1/appointments/date-range").get_json() == {"first": "2016-05-02", "last": "2016-05-04"}
    assert db.audit() == []


def test_intervalo_de_datas_sem_consultas(client, db):
    db.tables["appointments"] = []
    assert get(client, "/api/v1/appointments/date-range").get_json() == {"first": None, "last": None}


# ---------------------------------------------------------------- GET /api/v1/attendance/pending


def test_consultas_por_registar_de_um_dia_sem_repetidas(client, db):
    # Uma segunda previsão da consulta 3 (outro modelo): a vista tem uma linha por previsão
    db.tables["appointment_overview"].append({**OVERVIEW[2], "model_name": "XGBoost_v1", "probability": 0.4})
    r = get(client, "/api/v1/attendance/pending", day="2016-05-04")
    assert r.status_code == 200, r.get_json()
    assert [row["appointment_id"] for row in r.get_json()["rows"]] == [3]
    [row] = db.audit()
    assert (row["action"], row["appointment_ids"], row["patient_ids"], row["details"]) == (
        "view_pending_attendance",
        [3],
        [13],
        {"day": "2016-05-04", "rows": 1},
    )


def test_medico_nao_ve_as_consultas_por_registar(client, db):
    assert get(client, "/api/v1/attendance/pending", token="t-medico", day="2016-05-04").status_code == 403
    assert db.audit() == []


def test_consultas_por_registar_sem_dia_da_400(client):
    assert get(client, "/api/v1/attendance/pending").status_code == 400


# ---------------------------------------------------------------- marcação


def test_marcacao_fica_no_audit_log_com_o_request_id(client, db):
    r = client.post(
        "/api/v1/predict-and-save",
        json=body(),
        headers={"Authorization": "Bearer t-rececao", "X-Request-ID": "marcacao-1"},
    )
    assert r.status_code == 201, r.get_json()
    [row] = db.audit()
    assert (row["user_id"], row["action"], row["appointment_ids"], row["patient_ids"], row["request_id"]) == (
        RECEPTION_ID,
        "create_appointment",
        [r.get_json()["appointment_id"]],
        [7],
        "marcacao-1",
    )


# ---------------------------------------------------------------- GET /api/v1/audit


def test_admin_ve_quem_viu_um_paciente(client, db):
    get(client, "/api/v1/predictions", token="t-medico", start="2016-05-01", end="2016-05-02")  # paciente 11
    get(client, "/api/v1/attendance/pending", day="2016-05-03")  # paciente 12
    r = get(client, "/api/v1/audit", token="t-admin", patient_id=11)
    assert r.status_code == 200, r.get_json()
    [row] = r.get_json()["rows"]
    assert (row["action"], row["user_name"], row["user_role"]) == ("view_predictions", "Doctor", "doctor")
    # A própria consulta da auditoria também fica registada
    assert db.audit("view_audit")[0]["details"] == {"patient_id": 11, "rows": 1}


def test_auditoria_mais_recente_primeiro(client):
    get(client, "/api/v1/predictions", start="2016-05-01", end="2016-05-31")
    get(client, "/api/v1/attendance/pending", day="2016-05-04")
    actions = [row["action"] for row in get(client, "/api/v1/audit", token="t-admin").get_json()["rows"]]
    assert actions == ["view_pending_attendance", "view_predictions"]


@pytest.mark.parametrize("token", ["t-rececao", "t-medico"])
def test_so_o_admin_ve_a_auditoria(client, token):
    assert get(client, "/api/v1/audit", token=token).status_code == 403


# ---------------------------------------------------------------- GET /api/v1/patients/<id> (melhoria 10)


def test_paciente_devolve_o_resumo_e_fica_no_audit_log(client, db):
    r = get(client, "/api/v1/patients/7")
    assert r.status_code == 200
    assert r.get_json() == {"patient_id": 7, "gender": "M", "age": 40, "neighbourhood": "CENTRO"}
    [row] = db.audit()
    assert (row["user_id"], row["action"], row["request_id"]) == (RECEPTION_ID, "view_patient", "leitura-1")
    assert (row["patient_ids"], row["details"]) == ([7], {"found": True})


def test_paciente_inexistente_da_404_e_tambem_fica_no_audit_log(client, db):
    r = get(client, "/api/v1/patients/999")
    assert r.status_code == 404 and r.get_json() == {"error": "Paciente não encontrado"}
    [row] = db.audit()
    assert (row["action"], row["patient_ids"], row["details"]) == ("view_patient", [999], {"found": False})


@pytest.mark.parametrize(("token", "status"), [("t-medico", 403), (None, 401)])
def test_paciente_so_para_quem_marca_consultas(client, db, token, status):
    assert get(client, "/api/v1/patients/7", token=token).status_code == status
    assert db.audit() == []


def test_paciente_sem_auditoria_nao_ha_dados(client, db):
    db.fail_on["audit_log"] = PostgrestAPIError("audit_log indisponível")
    r = get(client, "/api/v1/patients/7")
    assert r.status_code == 500 and r.get_json() == {"error": "Erro interno ao ler o paciente"}
