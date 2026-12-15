"""scripts/medir_latencia.py contra um Supabase Auth e um backend falsos, num servidor HTTP local."""

import csv
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import medir_latencia as ml

ENV = {
    "SUPABASE_URL": "http://supabase.local",
    "SUPABASE_KEY": "sb_publishable_x",
    "MEDICAO_EMAIL": "medicao@exemplo.pt",
    "MEDICAO_PASSWORD": "segredo",
}


class FakeServer:
    """Responde ao login do Supabase e ao POST /api/v1/predict-and-save, e guarda o que recebeu."""

    def __init__(self):
        self.logins, self.requests = [], []
        self.fail_on = {}  # pedido n (1..) do backend -> status a devolver
        self.login_status = 200
        self.patients = set()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.startswith("/auth/v1/token"):
                    server.logins.append((self.headers["apikey"], body))
                    if server.login_status != 200:
                        return self.reply(server.login_status, {"error_description": "Invalid login credentials"})
                    return self.reply(200, {"access_token": "tok", "expires_in": 3600})
                server.requests.append((dict(self.headers), body))
                status = server.fail_on.get(len(server.requests))
                if status:
                    return self.reply(status, {"error": "falhou de propósito"})
                if body["is_new_patient"]:
                    server.patients.add(body["patient_id"])
                elif body["patient_id"] not in server.patients:
                    return self.reply(404, {"error": "Paciente não encontrado"})
                self.reply(201, {"appointment_id": len(server.requests), "probability": 0.4}, self.headers)

            def reply(self, status, data, request_headers=None):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if request_headers and request_headers.get("X-Request-ID"):
                    self.send_header("X-Request-ID", request_headers["X-Request-ID"])
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def config(self, **env):
        return ml.read_config({**ENV, "SUPABASE_URL": self.url, "BACKEND_URL": self.url, **env})


@pytest.fixture
def server():
    srv = FakeServer()
    yield srv
    srv.httpd.shutdown()


def test_config_exige_as_credenciais():
    with pytest.raises(SystemExit, match="MEDICAO_EMAIL, MEDICAO_PASSWORD"):
        ml.read_config({"SUPABASE_URL": "x", "SUPABASE_KEY": "y"})


def test_config_por_omissao():
    config = ml.read_config(ENV)
    assert (config.backend_url, config.n, config.aquecimento) == ("http://backend:5000", 200, 10)
    assert config.primeiro_paciente == 9_000_000_000_000_000


@pytest.mark.parametrize("first", ["999981631772427", "9099999999999999"])
def test_config_recusa_pacientes_fora_do_intervalo_da_medicao(first):
    # O primeiro é um paciente real do dataset; o segundo faria o aquecimento passar para o paciente da demo
    with pytest.raises(SystemExit, match="têm de ficar entre"):
        ml.read_config({**ENV, "PRIMEIRO_PACIENTE": first})


def test_pares_criam_o_paciente_e_impares_voltam_a_ele():
    assert [ml.patient_for(i, 100) for i in range(4)] == [(100, True), (100, False), (102, True), (102, False)]


def test_corpo_igual_ao_que_o_backend_valida():
    from datetime import date

    from domain.schemas import NewAppointmentRequest

    novo = ml.request_body(9_000_000_000_000_000, True, date.today())
    existente = ml.request_body(9_000_000_000_000_000, False, date.today())
    assert NewAppointmentRequest(**novo).patient_data.neighbourhood == "CENTRO"
    assert NewAppointmentRequest(**existente).patient_data is None


def test_percentil_nearest_rank():
    values = list(range(1, 101))  # 1..100
    assert (ml.percentile(values, 50), ml.percentile(values, 95), ml.percentile(values, 100)) == (50, 95, 100)
    assert ml.percentile([7.0], 95) == 7.0


def test_corrida_completa(server):
    results = ml.run(server.config(N="6", AQUECIMENTO="2"), ml.Session(server.config()), log=io.StringIO())

    assert len(server.logins) == 1 and server.logins[0][0] == "sb_publishable_x"
    assert len(server.requests) == 8  # 2 de aquecimento + 6 medidos
    assert [r.pedido for r in results] == [1, 2, 3, 4, 5, 6]
    assert [r.tipo for r in results] == ["novo", "existente"] * 3
    assert all(r.ok for r in results)

    headers = [h for h, _ in server.requests]
    assert all(h["Authorization"] == "Bearer tok" for h in headers)
    ids = [h["X-Request-Id"] for h in headers]
    assert ids[0].endswith("-aq01") and ids[2].endswith("-0001") and ids[-1].endswith("-0006")
    # O aquecimento usa outros pacientes: não choca com os da medição
    assert server.requests[0][1]["patient_id"] == 9_000_000_001_000_000
    assert server.requests[2][1]["patient_id"] == 9_000_000_000_000_000


def test_erros_contam_a_parte_e_nao_entram_na_latencia(server):
    server.fail_on = {2: 500}  # 1.º pedido medido (sem aquecimento): 500
    results = ml.run(server.config(N="4", AQUECIMENTO="0"), ml.Session(server.config()), log=io.StringIO())

    assert [r.status for r in results] == [201, 500, 201, 201]
    assert results[1].erro == "falhou de propósito"
    stats = ml.summary(results)
    assert (stats["n"], stats["ok"], stats["erros"]) == (4, 3, 1)
    assert stats["max_ms"] == round(max(r.latencia_ms for r in results if r.ok), 1)


def test_falha_de_rede_conta_como_erro(server):
    config = server.config(N="1", AQUECIMENTO="0", BACKEND_URL="http://127.0.0.1:9")  # porta fechada
    results = ml.run(config, ml.Session(server.config()), log=io.StringIO())
    assert results[0].status == 0 and results[0].erro
    assert ml.summary(results) == {"n": 1, "ok": 0, "erros": 1}


def test_login_falhado_para_logo(server):
    server.login_status = 400
    with pytest.raises(SystemExit, match="Login no Supabase falhou"):
        ml.run(server.config(), ml.Session(server.config()), log=io.StringIO())
    assert server.requests == []


def test_volta_a_entrar_antes_de_o_token_expirar(server):
    now = [0.0]
    session = ml.Session(server.config(), clock=lambda: now[0])
    session.access_token()
    now[0] = 3000  # faltam 10 min: usa o mesmo token
    session.access_token()
    now[0] = 3550  # falta menos de 1 min: volta a entrar
    session.access_token()
    assert len(server.logins) == 2


def test_csv(server):
    results = ml.run(server.config(N="2", AQUECIMENTO="0"), ml.Session(server.config()), log=io.StringIO())
    out = io.StringIO()
    ml.write_csv(results, out)
    rows = list(csv.DictReader(io.StringIO(out.getvalue())))
    assert list(rows[0]) == ml.CSV_COLUMNS
    assert [(r["pedido"], r["tipo"], r["status"]) for r in rows] == [("1", "novo", "201"), ("2", "existente", "201")]
    assert rows[0]["request_id"].startswith("medir-")
