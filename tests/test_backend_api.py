"""Testes da rota POST /api/v1/predict-and-save com um Supabase em memória."""
import importlib.util
import inspect
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from core.ml_engine import MLEngine
from fakes import FakeMLEngine, FakePublisher, FakeSupabase, PostgrestAPIError
from helpers import PROJECT_ROOT, function_params, required_columns

USER_ID = "00000000-0000-0000-0000-000000000001"
TOKEN = "token-da-ana"
EXISTING_PATIENT = dict(patient_id=7, gender="M", age=40, neighbourhood="CENTRO", scholarship=False,
                        hipertension=True, diabetes=False, alcoholism=False, handcap=0)
NEW_PATIENT = {k: v for k, v in EXISTING_PATIENT.items() if k != "patient_id"}


def load_backend_app():
    # Carregado pelo caminho porque frontend/src também tem um app.py
    spec = importlib.util.spec_from_file_location("backend_app", PROJECT_ROOT / "backend/src/app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def body(patient_id=7, new=False, days_ahead=10, patient_data=None, **appointment):
    return {
        "patient_id": patient_id,
        "is_new_patient": new,
        "patient_data": patient_data,
        "appointment_data": {
            # A API conta os dias de espera em UTC
            "appointment_day": (datetime.now(timezone.utc).date() + timedelta(days=days_ahead)).isoformat(),
            "sms_received": True,
            **appointment,
        },
    }


@pytest.fixture
def db():
    fake = FakeSupabase({
        "patients": [EXISTING_PATIENT],
        "appointments": [
            {"appointment_id": 1, "patient_id": 7, "no_show": True},
            {"appointment_id": 2, "patient_id": 7, "no_show": False},
            {"appointment_id": 3, "patient_id": 7, "no_show": None},   # ainda não aconteceu
            {"appointment_id": 4, "patient_id": 99, "no_show": True},  # outro paciente
        ],
    })
    fake.auth.users[TOKEN] = USER_ID
    return fake


@pytest.fixture
def engine(monkeypatch):
    fake = FakeMLEngine(probability=0.42, risk={"CENTRO": 0.35})
    monkeypatch.setattr(MLEngine, "_instance", fake)
    return fake


@pytest.fixture
def events():
    return FakePublisher()


@pytest.fixture
def client(db, engine, events):
    app = load_backend_app().create_app(db=db, events=events)
    app.config["TESTING"] = True
    return app.test_client()


def post(client, payload, token=TOKEN, **kwargs):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/api/v1/predict-and-save", json=payload, headers=headers, **kwargs)


def appointments_of(db, patient_id):
    return [a for a in db.tables["appointments"] if a["patient_id"] == patient_id]


# ---------------------------------------------------------------- caminho feliz

def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.get_json()["status"] == "ok"


def test_paciente_existente_cria_consulta_e_previsao(client, db):
    r = post(client, body())
    assert r.status_code == 201, r.get_json()
    data = r.get_json()
    assert (data["probability"], data["predicted_no_show"]) == (0.42, False)
    appointment = db.inserted("appointments")[0]
    assert appointment["patient_id"] == 7 and appointment["created_by"] == USER_ID
    prediction = db.inserted("predictions")[0]
    assert prediction["appointment_id"] == data["appointment_id"]
    assert prediction["model_name"] == FakeMLEngine.model_name


def test_previsao_de_falta_usa_o_threshold_do_modelo(client, db, engine):
    engine.probability = 0.7
    r = post(client, body())
    assert r.get_json()["predicted_no_show"] is True
    assert db.inserted("predictions")[0]["predicted_no_show"] is True


def test_features_de_historico_ignoram_consultas_pendentes_e_outros_pacientes(client, engine):
    post(client, body(days_ahead=10))
    row = engine.received[0].iloc[0]
    assert row["Past_Appointments"] == 2
    assert row["Past_NoShows"] == 1
    assert row["Patient_NoShow_Rate"] == 0.5
    assert row["WaitingDays"] == 10
    assert row["Neighbourhood_Risk"] == 0.35


def test_paciente_sem_historico_tem_taxa_zero(client, db, engine):
    db.tables["patients"].append({**EXISTING_PATIENT, "patient_id": 8})
    post(client, body(patient_id=8))
    row = engine.received[0].iloc[0]
    assert row["Past_Appointments"] == 0 and row["Patient_NoShow_Rate"] == 0.0


def test_paciente_novo_e_criado_com_o_bairro_normalizado(client, db):
    r = post(client, body(patient_id=50, new=True, patient_data={**NEW_PATIENT, "neighbourhood": " centro "}))
    assert r.status_code == 201
    assert db.inserted("patients") == [{**NEW_PATIENT, "patient_id": 50}]
    assert appointments_of(db, 50)[0]["created_by"] == USER_ID


def test_risco_do_bairro_vem_das_estatisticas_da_bd(client, db, engine):
    stats = [{"neighbourhood": "CENTRO", "appointments": 10, "no_shows": 3}]
    db.tables["neighbourhood_stats"] = stats
    post(client, body())
    assert engine.stats_received == [stats]


def test_created_by_vem_do_token_e_nao_do_pedido(client, db):
    post(client, body(created_by="11111111-1111-1111-1111-111111111111"))
    assert db.inserted("appointments")[0]["created_by"] == USER_ID


# ---------------------------------------------------------------- contrato com a BD e com o modelo

def test_inserts_respeitam_as_colunas_obrigatorias_do_schema(client, db, schema_sql):
    post(client, body(patient_id=50, new=True, patient_data=NEW_PATIENT))
    required = required_columns(schema_sql)
    for table in ("patients", "appointments", "predictions"):
        assert required[table] - set(db.inserted(table)[0]) == set(), table


def test_parametros_do_rpc_batem_com_a_funcao_sql(client, db, schema_sql):
    post(client, body())
    fn, params = db.rpc_calls[0]
    expected = function_params(schema_sql, fn)
    assert sorted(params) == sorted(expected)
    # O fake tem de imitar a mesma assinatura da função SQL
    fake_params = list(inspect.signature(getattr(FakeSupabase, f"_rpc_{fn}")).parameters)[1:]
    assert fake_params == expected


def test_contrato_api_com_modelo_real(db, monkeypatch, trained_artifacts):
    """Artefactos gerados pelo código de treino + rota real: as features da API servem ao modelo."""
    monkeypatch.setattr(MLEngine, "_instance", None)
    MLEngine(models_dir=str(trained_artifacts[0]))
    db.tables["neighbourhood_stats"] = [{"neighbourhood": "CENTRO", "appointments": 10, "no_shows": 3}]
    app = load_backend_app().create_app(db=db)
    r = post(app.test_client(), body())
    assert r.status_code == 201, r.get_json()
    assert 0.0 <= r.get_json()["probability"] <= 1.0


def test_create_app_carrega_o_modelo_do_mlflow_registry(db, monkeypatch, trained_artifacts):
    calls = []

    def download_artifacts(artifact_uri, dst_path):
        calls.append(artifact_uri)
        return str(trained_artifacts[0])

    class FakeClient:
        def get_model_version_by_alias(self, name, alias):
            calls.append(f"{name}@{alias}")
            return types.SimpleNamespace(version="3")

    fake_mlflow = types.SimpleNamespace(set_tracking_uri=lambda uri: calls.append(uri), MlflowClient=FakeClient,
                                        artifacts=types.SimpleNamespace(download_artifacts=download_artifacts))
    monkeypatch.setitem(sys.modules, "mlflow", fake_mlflow)
    monkeypatch.setattr(MLEngine, "_instance", None)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://mlflow:5000")

    app = load_backend_app().create_app(db=db)

    # Resolve o alias e descarrega essa versão (a que aparece no /health)
    assert calls == ["http://mlflow:5000", "no-show-predictor@production", "models:/no-show-predictor/3"]
    assert MLEngine(models_dir="").threshold == 0.42
    assert app.test_client().get("/health").get_json()["model"]["registry"]["version"] == "3"


def test_create_app_sem_chaves_falha_com_mensagem_clara(monkeypatch, engine):
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SUPABASE_SECRET_KEY"):
        load_backend_app().create_app()


# ---------------------------------------------------------------- autenticação

@pytest.mark.parametrize("token", [None, "token-falso"])
def test_pedido_sem_sessao_valida_e_recusado(client, db, token):
    r = post(client, body(), token=token)
    assert r.status_code == 401
    assert db.inserts == [] and db.rpc_calls == []


# ---------------------------------------------------------------- pedidos inválidos

def test_paciente_inexistente_da_404(client, db):
    r = post(client, body(patient_id=12345))
    assert r.status_code == 404
    assert db.rpc_calls == []


def test_paciente_novo_com_numero_ocupado_da_409(client, db, engine):
    r = post(client, body(patient_id=7, new=True, patient_data=NEW_PATIENT))
    assert r.status_code == 409
    assert engine.received == [] and db.rpc_calls == []


def test_paciente_criado_entretanto_por_outro_pedido_da_409(client, db):
    # A verificação inicial passa, mas a BD rejeita o duplicado dentro da transação
    db.fail_on["patients"] = PostgrestAPIError("duplicate key", code="23505")
    r = post(client, body(patient_id=50, new=True, patient_data=NEW_PATIENT))
    assert r.status_code == 409 and r.get_json()["error"] == "Já existe um paciente com esse número"


@pytest.mark.parametrize("payload,content_type", [
    ("isto não é json", "text/plain"),
    ("[1, 2, 3]", "application/json"),
])
def test_corpo_que_nao_e_objeto_json_da_400(client, payload, content_type):
    r = client.post("/api/v1/predict-and-save", data=payload, content_type=content_type,
                    headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 400


def test_dados_invalidos_dao_400(client):
    r = post(client, body() | {"patient_id": "abc"})
    assert r.status_code == 400
    assert r.get_json()["error"] == "Dados inválidos"


def test_paciente_novo_sem_dados_da_400(client):
    r = post(client, body(patient_id=50, new=True, patient_data=None))
    assert r.status_code == 400


def test_consulta_no_passado_e_rejeitada(client, db):
    r = post(client, body(days_ahead=-3))
    assert r.status_code == 400
    assert db.rpc_calls == []


# ---------------------------------------------------------------- erros internos e transações

def test_erros_internos_nao_sao_expostos(client, engine):
    engine.error = RuntimeError("postgresql://user:password@host/db")
    r = post(client, body())
    assert r.status_code == 500
    assert "password" not in r.get_data(as_text=True)


def test_falha_na_previsao_nao_grava_nada(client, db, engine):
    engine.error = RuntimeError("modelo indisponível")
    post(client, body(patient_id=50, new=True, patient_data=NEW_PATIENT))
    assert db.tables["patients"] == [EXISTING_PATIENT]
    assert db.rpc_calls == []


def test_falha_ao_gravar_a_previsao_desfaz_paciente_e_consulta(client, db):
    db.fail_on["predictions"] = PostgrestAPIError("violates check constraint", code="23514")
    r = post(client, body(patient_id=50, new=True, patient_data=NEW_PATIENT))
    assert r.status_code == 500
    assert db.tables["patients"] == [EXISTING_PATIENT]
    assert appointments_of(db, 50) == []


# ---------------------------------------------------------------- eventos no Kafka

def test_consulta_criada_publica_o_evento_da_marcacao(client, events):
    data = post(client, body()).get_json()
    [(topic, key, event)] = events.published
    assert (topic, key) == ("appointments", "0")          # chave = hospital: os eventos dele ficam por ordem
    assert event.source == "app" and event.hospital_id == 0
    assert (event.appointment_id, event.patient_id) == (data["appointment_id"], 7)
    assert (event.probability, event.predicted_no_show) == (0.42, False)
    assert event.model_name == FakeMLEngine.model_name
    assert event.patient.neighbourhood == "CENTRO" and event.patient.hipertension is True
    assert event.scheduled_at.tzinfo is not None


def test_evento_de_paciente_novo_leva_os_dados_do_pedido(client, events):
    post(client, body(patient_id=50, new=True, patient_data=dict(NEW_PATIENT, neighbourhood=" bairro novo ")))
    [(_, _, event)] = events.published
    assert event.patient_id == 50 and event.patient.neighbourhood == "BAIRRO NOVO"


def test_hospital_id_vem_do_ambiente(db, engine, events, monkeypatch):
    monkeypatch.setenv("HOSPITAL_ID", "3")
    app = load_backend_app().create_app(db=db, events=events)
    post(app.test_client(), body())
    [(_, key, event)] = events.published
    assert (key, event.hospital_id) == ("3", 3)


@pytest.mark.parametrize("make_request", [
    lambda c: post(c, body(patient_id=12345)),                                   # 404
    lambda c: post(c, body(new=True, patient_data=NEW_PATIENT)),                 # 409
    lambda c: post(c, {"patient_id": 7}),                                        # 400
    lambda c: post(c, body(), token="token-errado"),                             # 401
])
def test_pedidos_recusados_nao_publicam_eventos(client, events, make_request):
    assert make_request(client).status_code >= 400
    assert events.published == []


def test_falha_ao_gravar_nao_publica_evento(client, db, events):
    db.fail_on["predictions"] = PostgrestAPIError("violates check constraint", code="23514")
    assert post(client, body()).status_code == 500
    assert events.published == []


def test_sem_kafka_configurado_a_api_funciona_sem_publicar(db, engine, monkeypatch):
    monkeypatch.delenv("KAFKA_BOOTSTRAP_SERVERS", raising=False)
    app = load_backend_app().create_app(db=db)
    assert app.extensions["events"].enabled is False
    assert post(app.test_client(), body()).status_code == 201
