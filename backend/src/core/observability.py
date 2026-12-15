"""Observabilidade do backend: uma linha de log por pedido e o estado para o /health.

Cada pedido gera uma linha `key=value` (logfmt) no logger "backend.requests", que escreve no stdout (docker logs,
kubectl logs), por exemplo:

    request_id=4f1c... method=POST path=/api/v1/predict-and-save status=201 latency_ms=84.2 user=8b1d...
    role=receptionist patient_id=7 appointment_id=1043 probability=0.4213 predicted_no_show=false model=LightGBM_20261214

As rotas acrescentam os seus campos com log_fields(). Os /health que correm bem não ficam no log: o Kubernetes
chama-os a cada poucos segundos.
"""

import logging
import re
import sys
import threading
import time
import uuid

from flask import Flask, g, request

request_logger = logging.getLogger("backend.requests")

HEALTH_PATHS = {"/health", "/health/live"}
REQUEST_ID_HEADER = "X-Request-ID"
# Um X-Request-ID vindo de fora só é reutilizado se for curto e simples (não deixa injetar texto no log)
VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _configure_logger() -> None:
    """Handler próprio no stdout, a nível INFO: o logger do Flask/gunicorn só mostra WARNING para cima."""
    if not request_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        request_logger.addHandler(handler)
    request_logger.setLevel(logging.INFO)
    request_logger.propagate = False


def log_fields(**fields) -> None:
    """Junta campos à linha de log do pedido atual (ex.: appointment_id, probability)."""
    g.setdefault("log_fields", {}).update(fields)


def _format_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.4g}"
    text = str(value)
    if not text or any(c in text for c in ' "=\n\r\t'):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'
    return text


def logfmt(fields: dict) -> str:
    return " ".join(f"{key}={_format_value(value)}" for key, value in fields.items() if value is not None)


def init_request_logging(app: Flask) -> None:
    _configure_logger()

    @app.before_request
    def start_timer():
        g.request_started = time.perf_counter()
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        g.request_id = incoming if VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex

    @app.after_request
    def log_request(response):
        started = g.get("request_started")
        if started is None:  # pedido que falhou antes do before_request
            return response
        response.headers[REQUEST_ID_HEADER] = g.request_id
        if request.path in HEALTH_PATHS and response.status_code < 400:
            return response
        fields = {
            "request_id": g.request_id,
            "method": request.method,
            "path": request.path,
            "status": response.status_code,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "user": g.get("user_id"),
            **g.get("log_fields", {}),
        }
        level = logging.ERROR if response.status_code >= 500 else logging.INFO
        request_logger.log(level, logfmt(fields))
        return response


class DatabaseCheck:
    """Confirma que a BD responde (uma leitura de 1 linha). O resultado fica guardado `ttl` segundos, para as
    probes do Kubernetes (a cada 5 s, em cada worker) não fazerem uma query de cada vez."""

    def __init__(self, db, ttl: float = 15.0, clock=time.monotonic):
        self.db = db
        self.ttl = ttl
        self.clock = clock
        self._lock = threading.Lock()
        self._checked_at: float | None = None
        self._result: dict = {}

    def status(self) -> dict:
        with self._lock:
            now = self.clock()
            if self._checked_at is None or now - self._checked_at >= self.ttl:
                self._result = self._check()
                self._checked_at = now
            return dict(self._result)

    def _check(self) -> dict:
        started = time.perf_counter()
        try:
            self.db.table("patients").select("patient_id").limit(1).execute()
        except Exception as e:
            # Só o tipo do erro: a mensagem pode trazer o URL ou detalhes internos
            request_logger.warning("Base de dados indisponível no /health: %s", type(e).__name__)
            return {"ok": False, "error": type(e).__name__}
        return {"ok": True, "latency_ms": round((time.perf_counter() - started) * 1000, 1)}
