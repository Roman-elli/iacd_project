"""Testes da observabilidade do backend: /health, /health/live e a linha de log por pedido."""

import pytest

import core.model_registry
from core.ml_engine import MLEngine
from core.observability import DatabaseCheck, logfmt, request_logger
from fakes import FakeMLEngine, FakePublisher, FakeSupabase
from test_backend_api import TOKEN, USER_ID, body, db, load_backend_app, post  # noqa: F401 (db é uma fixture)


@pytest.fixture
def engine(monkeypatch):
    fake = FakeMLEngine(probability=0.42, risk={"CENTRO": 0.35})
    monkeypatch.setattr(MLEngine, "_instance", fake)
    return fake


@pytest.fixture
def make_client(db, engine):
    def make():
        app = load_backend_app().create_app(db=db, events=FakePublisher())
        app.config["TESTING"] = True
        return app.test_client()

    return make


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def request_log(caplog):
    """O logger dos pedidos não propaga para a raiz (tem o seu handler no stdout); o caplog liga-se a ele."""
    request_logger.addHandler(caplog.handler)
    caplog.set_level("INFO", logger=request_logger.name)
    yield lambda: [r.getMessage() for r in caplog.records if r.name == request_logger.name]
    request_logger.removeHandler(caplog.handler)


def fields_of(line: str) -> dict:
    return dict(part.split("=", 1) for part in line.split())


# ---------------------------------------------------------------- /health


def test_health_diz_o_modelo_e_o_estado_da_bd(client):
    r = client.get("/health")
    assert r.status_code == 200
    data = r.get_json()
    assert data["status"] == "ok"
    assert data["model"] == {
        "name": FakeMLEngine.model_name,
        "trained_at": FakeMLEngine.trained_at,
        "threshold": FakeMLEngine.threshold,
        "source": "volume",
    }
    assert data["database"]["ok"] is True and data["database"]["latency_ms"] >= 0
    assert data["kafka"] == {"enabled": True}
    assert data["hospital_id"] == 0


def test_health_com_o_modelo_do_mlflow_mostra_a_versao(monkeypatch, make_client):
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://mlflow:5000")
    monkeypatch.setenv("MLFLOW_MODEL_ALIAS", "production")
    monkeypatch.setattr(core.model_registry, "download_model", lambda uri, name, alias: ("/tmp/model", "3"))
    model = make_client().get("/health").get_json()["model"]
    assert model["source"] == "mlflow"
    assert model["registry"] == {"name": "no-show-predictor", "alias": "production", "version": "3"}


def test_health_da_503_com_a_bd_em_baixo_sem_mostrar_o_erro(client, db):
    db.unreachable = ConnectionError("https://segredo.supabase.co recusou a ligação")
    r = client.get("/health")
    assert r.status_code == 503
    assert r.get_json()["status"] == "unavailable"
    assert r.get_json()["database"] == {"ok": False, "error": "ConnectionError"}
    assert "segredo" not in r.get_data(as_text=True)


def test_health_live_nao_depende_da_bd(client, db):
    db.unreachable = ConnectionError()
    r = client.get("/health/live")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok", "model": FakeMLEngine.model_name}


def test_verificacao_da_bd_fica_guardada_durante_o_ttl():
    db, now = FakeSupabase(), [100.0]
    check = DatabaseCheck(db, ttl=15, clock=lambda: now[0])
    assert check.status()["ok"] is True
    db.unreachable = ConnectionError()
    now[0] += 14
    assert check.status()["ok"] is True  # ainda o resultado guardado
    now[0] += 1
    assert check.status()["ok"] is False  # passou o ttl: volta a perguntar à BD


# ---------------------------------------------------------------- log por pedido


def test_log_da_marcacao_tem_utilizador_paciente_previsao_e_latencia(client, request_log):
    r = post(client, body())
    assert r.status_code == 201
    [line] = request_log()
    f = fields_of(line)
    assert (f["method"], f["path"], f["status"]) == ("POST", "/api/v1/predict-and-save", "201")
    assert f["user"] == USER_ID and f["patient_id"] == "7" and f["new_patient"] == "false"
    assert f["appointment_id"] == str(r.get_json()["appointment_id"])
    assert (f["probability"], f["predicted_no_show"], f["model"]) == ("0.42", "false", FakeMLEngine.model_name)
    assert float(f["latency_ms"]) >= 0
    assert f["request_id"] == r.headers["X-Request-ID"]


def test_log_das_presencas_tem_as_contagens(client, request_log):
    # As consultas do fixture não têm dia marcado, por isso nenhuma é gravada
    r = client.post(
        "/api/v1/attendance",
        json={"outcomes": [{"appointment_id": 1, "no_show": True}]},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert r.status_code == 200
    f = fields_of(request_log()[0])
    assert (f["outcomes"], f["saved"], f["ignored"]) == ("1", "0", "1")


def test_pedido_sem_login_fica_no_log_sem_utilizador(client, request_log):
    post(client, body(), token=None)
    f = fields_of(request_log()[0])
    assert f["status"] == "401" and "user" not in f and "patient_id" not in f


def test_health_ok_nao_fica_no_log_mas_a_falha_fica(make_client, db, request_log):
    client = make_client()
    client.get("/health")
    client.get("/health/live")
    assert request_log() == []
    db.unreachable = ConnectionError()
    make_client().get("/health")  # app nova: a anterior ainda tinha o "ok" guardado
    assert any("path=/health status=503" in line for line in request_log())


@pytest.mark.parametrize(
    "incoming, reused",
    [
        ("pedido-123", True),
        ("tem espaços e = sinais", False),
        ("x" * 65, False),
    ],
)
def test_request_id_vindo_de_fora_so_e_reutilizado_se_for_simples(client, request_log, incoming, reused):
    r = client.get("/health/live", headers={"X-Request-ID": incoming})
    assert (r.headers["X-Request-ID"] == incoming) is reused
    assert len(r.headers["X-Request-ID"]) <= 64


def test_logfmt_poe_aspas_e_ignora_campos_vazios():
    line = logfmt({"a": "x y", "b": None, "c": True, "d": 0.123456, "e": 'diz "ola"\n'})
    assert line == 'a="x y" c=true d=0.1235 e="diz \\"ola\\"\\n"'
