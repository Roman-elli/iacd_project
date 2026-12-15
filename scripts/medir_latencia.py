"""Mede a latência e os erros de POST /api/v1/predict-and-save (NFR-01, NFR-02 e NFR-06).

Corre dentro do cluster, num pod python:3.12-slim (ver scripts/README.md): só usa a biblioteca padrão.
Lá, http://backend:5000 distribui os pedidos pelas 2 réplicas e continua a responder quando um pod morre.

- Pedidos um de cada vez. Pares: paciente novo (PRIMEIRO_PACIENTE + i). Ímpares: o paciente criado no pedido
  anterior, que já existe. Todos com a consulta daqui a 7 dias.
- Antes, AQUECIMENTO pedidos que não contam (pacientes a partir de PRIMEIRO_PACIENTE + 1 000 000).
- stdout: CSV com uma linha por pedido. stderr: progresso e, no fim, o resumo.
- Latência: do envio do pedido até ao fim da resposta. Erro: status diferente de 201 ou falha de rede.
  A mediana, o p95 e o máximo contam só os pedidos com 201; os erros contam-se à parte.
- Cada pedido leva o X-Request-ID "medir-<corrida>-<n>" ("medir-<corrida>-aq<n>" no aquecimento), o mesmo da
  linha de log do backend e do audit_log.

Variáveis de ambiente: SUPABASE_URL, SUPABASE_KEY, MEDICAO_EMAIL, MEDICAO_PASSWORD (obrigatórias);
BACKEND_URL (http://backend:5000), N (200), AQUECIMENTO (10), PRIMEIRO_PACIENTE (9000000000000000).
"""

import csv
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

# Pacientes das medições: acima dos do dataset (o maior é 999 981 631 772 427) e abaixo do da demo
# (9 100 000 000 000 000, scripts/demo_seed.sql). O limpar_medicao.sql apaga exatamente este intervalo.
PRIMEIRO_PACIENTE = 9_000_000_000_000_000
LIMITE_PACIENTES = 9_100_000_000_000_000
OFFSET_AQUECIMENTO = 1_000_000
TIMEOUT_S = 30
CSV_COLUMNS = ["pedido", "instante_utc", "paciente", "tipo", "status", "latencia_ms", "request_id", "erro"]
PATIENT_DATA = {
    "gender": "F",
    "age": 40,
    "neighbourhood": "CENTRO",
    "scholarship": False,
    "hipertension": False,
    "diabetes": False,
    "alcoholism": False,
    "handcap": 0,
}


@dataclass
class Result:
    pedido: int
    instante_utc: str
    paciente: int
    tipo: str
    status: int  # 0 se não houve resposta (falha de rede ou timeout)
    latencia_ms: float
    request_id: str
    erro: str

    @property
    def ok(self) -> bool:
        return self.status == 201


@dataclass
class Config:
    backend_url: str
    supabase_url: str
    supabase_key: str
    email: str
    password: str
    n: int
    aquecimento: int
    primeiro_paciente: int


def read_config(env=os.environ) -> Config:
    missing = [k for k in ("SUPABASE_URL", "SUPABASE_KEY", "MEDICAO_EMAIL", "MEDICAO_PASSWORD") if not env.get(k)]
    if missing:
        raise SystemExit(f"Faltam variáveis de ambiente: {', '.join(missing)}")
    config = Config(
        backend_url=env.get("BACKEND_URL", "http://backend:5000").rstrip("/"),
        supabase_url=env["SUPABASE_URL"].rstrip("/"),
        supabase_key=env["SUPABASE_KEY"],
        email=env["MEDICAO_EMAIL"],
        password=env["MEDICAO_PASSWORD"],
        n=int(env.get("N", 200)),
        aquecimento=int(env.get("AQUECIMENTO", 10)),
        primeiro_paciente=int(env.get("PRIMEIRO_PACIENTE", PRIMEIRO_PACIENTE)),
    )
    if config.n < 1 or config.aquecimento < 0:
        raise SystemExit("N tem de ser >= 1 e AQUECIMENTO >= 0")
    last = config.primeiro_paciente + OFFSET_AQUECIMENTO + max(config.n, config.aquecimento)
    if config.primeiro_paciente < PRIMEIRO_PACIENTE or last >= LIMITE_PACIENTES:
        raise SystemExit(
            f"Os pacientes da medição têm de ficar entre {PRIMEIRO_PACIENTE} e {LIMITE_PACIENTES - 1} "
            "(não tocam nos reais nem no da demo)"
        )
    return config


def post_json(url: str, payload: dict, headers: dict) -> tuple[int, dict, dict]:
    """(status, corpo, cabeçalhos). Um status de erro HTTP não lança exceção; uma falha de rede sim."""
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST", headers={"Content-Type": "application/json", **headers}
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.status, json.loads(r.read() or b"{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            data = {"error": body[:200].decode(errors="replace")}
        return e.code, data, dict(e.headers)


class Session:
    """Token do Supabase Auth da conta de medição. Volta a entrar um minuto antes de expirar."""

    def __init__(self, config: Config, clock=time.monotonic):
        self.config, self.clock = config, clock
        self.token, self.expires_at = None, 0.0

    def access_token(self) -> str:
        if self.token is None or self.clock() > self.expires_at - 60:
            status, data, _ = post_json(
                f"{self.config.supabase_url}/auth/v1/token?grant_type=password",
                {"email": self.config.email, "password": self.config.password},
                {"apikey": self.config.supabase_key},
            )
            if status != 200 or "access_token" not in data:
                raise SystemExit(f"Login no Supabase falhou ({status}): {data.get('error_description') or data}")
            self.token = data["access_token"]
            self.expires_at = self.clock() + float(data.get("expires_in", 3600))
        return self.token


def request_body(patient_id: int, new: bool, today) -> dict:
    return {
        "patient_id": patient_id,
        "is_new_patient": new,
        "patient_data": PATIENT_DATA if new else None,
        "appointment_data": {"appointment_day": (today + timedelta(days=7)).isoformat(), "sms_received": True},
    }


def patient_for(i: int, first: int) -> tuple[int, bool]:
    """Pedido i (a contar de 0): pares criam o paciente first + i; ímpares voltam ao do pedido anterior."""
    return (first + i, True) if i % 2 == 0 else (first + i - 1, False)


def send(config: Config, session: Session, pedido: int, patient_id: int, new: bool, request_id: str) -> Result:
    instante = datetime.now(UTC).isoformat(timespec="milliseconds")
    body = request_body(patient_id, new, datetime.now(UTC).date())
    headers = {"Authorization": f"Bearer {session.access_token()}", "X-Request-ID": request_id}
    start = time.perf_counter()
    try:
        status, data, _ = post_json(f"{config.backend_url}/api/v1/predict-and-save", body, headers)
        erro = "" if status == 201 else str(data.get("error", data))[:200]
    except (urllib.error.URLError, OSError) as e:  # rede em baixo, ligação cortada, timeout
        status, erro = 0, f"{type(e).__name__}: {e}"[:200]
    latencia_ms = (time.perf_counter() - start) * 1000
    return Result(pedido, instante, patient_id, "novo" if new else "existente", status, latencia_ms, request_id, erro)


def percentile(values: list[float], p: float) -> float:
    """Percentil pelo método nearest-rank: o menor valor com pelo menos p% dos valores até ele."""
    ordered = sorted(values)
    return ordered[max(math.ceil(p / 100 * len(ordered)) - 1, 0)]


def summary(results: list[Result]) -> dict:
    latencies = [r.latencia_ms for r in results if r.ok]
    stats = {"n": len(results), "ok": len(latencies), "erros": len(results) - len(latencies)}
    if latencies:
        stats |= {
            "mediana_ms": round(percentile(latencies, 50), 1),
            "p95_ms": round(percentile(latencies, 95), 1),
            "max_ms": round(max(latencies), 1),
        }
    return stats


def write_csv(results: list[Result], out) -> None:
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for r in results:
        writer.writerow([getattr(r, c) if c != "latencia_ms" else f"{r.latencia_ms:.1f}" for c in CSV_COLUMNS])


def run(config: Config, session: Session, log=sys.stderr) -> list[Result]:
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    session.access_token()  # falha já se o login não funcionar
    warmup_first = config.primeiro_paciente + OFFSET_AQUECIMENTO
    for i in range(config.aquecimento):
        send(config, session, 0, *patient_for(i, warmup_first), request_id=f"medir-{run_id}-aq{i + 1:02d}")
    print(f"[*] Corrida {run_id}: {config.aquecimento} pedidos de aquecimento feitos; a medir {config.n}", file=log)

    results = []
    for i in range(config.n):
        pedido = i + 1
        request_id = f"medir-{run_id}-{pedido:04d}"
        results.append(send(config, session, pedido, *patient_for(i, config.primeiro_paciente), request_id=request_id))
        if (i + 1) % 20 == 0 or i + 1 == config.n:
            done = summary(results)
            print(f"[*] {i + 1}/{config.n} pedidos, {done['erros']} erros", file=log)
    return results


def main() -> None:
    config = read_config()
    results = run(config, Session(config))
    write_csv(results, sys.stdout)
    stats = summary(results)
    print("[+] Resumo: " + " ".join(f"{k}={v}" for k, v in stats.items()), file=sys.stderr)


if __name__ == "__main__":
    main()
