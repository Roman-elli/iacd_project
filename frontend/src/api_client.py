import os
from datetime import date

import httpx
from dotenv import load_dotenv
from supabase import Client, create_client

load_dotenv()


class BackendError(Exception):
    """Erro do backend (ou de ligação a ele), com uma mensagem pronta a mostrar ao utilizador."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status


class APIClient:
    """
    Supabase (publishable key): só o login e o perfil do próprio utilizador.
    Backend (com o token da sessão): tudo o resto. As leituras ficam no audit_log; as escritas são criar
    consultas (valida, calcula a previsão e grava tudo numa transação) e registar presenças (grava e publica o
    resultado no Kafka).
    """

    def __init__(self, http: httpx.Client | None = None):
        url = os.environ.get("SUPABASE_URL")
        key = os.environ.get("SUPABASE_KEY")

        if not url or not key:
            raise ValueError(
                "Faltam as chaves SUPABASE_URL e SUPABASE_KEY no ficheiro .env. Verifica se o ficheiro existe e tem os nomes corretos!"
            )

        self.db: Client = create_client(url, key)
        self.http = http or httpx.Client(base_url=os.environ.get("BACKEND_URL", "http://127.0.0.1:5000"), timeout=30)

    def login(self, email, password):
        return self.db.auth.sign_in_with_password({"email": email, "password": password})

    def logout(self):
        return self.db.auth.sign_out()

    def get_user_profile(self, user_id):
        return self.db.table("profiles").select("name, role").eq("id", user_id).execute().data

    def get_date_bounds(self) -> tuple[date, date]:
        """Primeiro e último dia com consultas (GET /api/v1/appointments/date-range); hoje se não houver."""
        bounds = self._request("GET", "/api/v1/appointments/date-range")
        if not bounds["first"]:
            return date.today(), date.today()
        return date.fromisoformat(bounds["first"]), date.fromisoformat(bounds["last"])

    def get_predictions(
        self, start: date, end: date, only_pending: bool, min_probability: float = 0.0, limit: int = 500
    ) -> dict:
        """
        GET /api/v1/predictions: {"counts": {"total", "predicted", "high_risk"}, "rows": [...]}. As contagens são
        do período inteiro; as linhas vêm da pontuação mais alta para a mais baixa, até limit.
        Risco alto = predicted_no_show, a decisão gravada pelo backend com o threshold do modelo.
        """
        params = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "only_pending": str(only_pending).lower(),
            "min_probability": min_probability,
            "limit": limit,
        }
        return self._request("GET", "/api/v1/predictions", params=params)

    def get_audit(self, patient_id: int | None = None, limit: int = 100) -> list[dict]:
        """GET /api/v1/audit (só admin): últimos registos do audit_log, só os de um paciente se dado."""
        params = {"limit": limit} | ({"patient_id": patient_id} if patient_id is not None else {})
        return self._request("GET", "/api/v1/audit", params=params)["rows"]

    def get_patient(self, patient_id: int) -> dict:
        """GET /api/v1/patients/<id>: género, idade e bairro, para confirmar o número antes de marcar (404 se não existe)."""
        return self._request("GET", f"/api/v1/patients/{patient_id}")

    def create_appointment(
        self, patient_id: int, appointment_day: date, sms_received: bool, patient_data: dict | None = None
    ) -> dict:
        """
        Cria a consulta no backend (POST /api/v1/predict-and-save). patient_data só para pacientes novos.
        Devolve {"appointment_id", "probability", "predicted_no_show"}; em caso de erro lança BackendError.
        """
        payload = {
            "patient_id": patient_id,
            "is_new_patient": patient_data is not None,
            "patient_data": patient_data,
            "appointment_data": {"appointment_day": appointment_day.isoformat(), "sms_received": sms_received},
        }
        return self._request("POST", "/api/v1/predict-and-save", json=payload, expected_status=201)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict | None = None,
        expected_status: int = 200,
    ) -> dict:
        """Pedido autenticado ao backend com o token da sessão. Em caso de erro lança BackendError."""
        # get_session() renova o token se tiver expirado
        session = self.db.auth.get_session()
        if session is None:
            raise BackendError("A sessão expirou. Volta a entrar.", 401)
        try:
            res = self.http.request(
                method, path, json=json, params=params, headers={"Authorization": f"Bearer {session.access_token}"}
            )
        except httpx.HTTPError as e:
            raise BackendError("Não foi possível contactar o serviço de previsões. Tenta novamente mais tarde.") from e

        if res.status_code == expected_status:
            return res.json()
        raise BackendError(self._backend_error_message(res), res.status_code)

    @staticmethod
    def _backend_error_message(res: httpx.Response) -> str:
        if res.status_code == 401:
            return "A sessão expirou. Volta a entrar."
        try:
            body = res.json()
        except ValueError:
            body = {}
        message = body.get("error", "Erro inesperado do serviço de previsões.")
        details = "; ".join(d["msg"] for d in body.get("details", []) if "msg" in d)
        return f"{message}: {details}" if details else message

    def get_pending_attendance(self, day: date) -> list[dict]:
        """Consultas de um dia sem presença registada, uma por consulta (GET /api/v1/attendance/pending)."""
        return self._request("GET", "/api/v1/attendance/pending", params={"day": day.isoformat()})["rows"]

    def register_attendance(self, no_shows: dict[int, bool]) -> int:
        """
        Grava no backend (POST /api/v1/attendance) se cada paciente faltou (True) ou veio (False).
        O backend só grava consultas que já aconteceram. Devolve quantas foram gravadas; em caso de erro
        lança BackendError.
        """
        payload = {
            "outcomes": [
                {"appointment_id": int(appointment_id), "no_show": bool(no_show)}
                for appointment_id, no_show in no_shows.items()
            ]
        }
        return self._request("POST", "/api/v1/attendance", json=payload)["saved"]
