import os
import httpx
from supabase import Client, create_client
from datetime import date
from typing import Tuple
from dotenv import load_dotenv

load_dotenv()

class BackendError(Exception):
    """Erro do backend (ou de ligação a ele), com uma mensagem pronta a mostrar ao utilizador."""
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status

class APIClient:
    """
    Leituras: Supabase com a publishable key (o RLS limita o que se pode fazer).
    Escritas: backend. Criar consultas (valida, calcula a previsão e grava tudo numa transação) e registar
    presenças (grava e publica o resultado no Kafka).
    """
    def __init__(self, http: httpx.Client | None = None):
        url = os.environ.get("SUPABASE_URL")
        key = os.environ.get("SUPABASE_KEY")

        if not url or not key:
            raise ValueError("Faltam as chaves SUPABASE_URL e SUPABASE_KEY no ficheiro .env. Verifica se o ficheiro existe e tem os nomes corretos!")

        self.db: Client = create_client(url, key)
        self.http = http or httpx.Client(base_url=os.environ.get("BACKEND_URL", "http://127.0.0.1:5000"), timeout=30)

    def login(self, email, password):
        return self.db.auth.sign_in_with_password({"email": email, "password": password})
        
    def logout(self):
        return self.db.auth.sign_out()
        
    def get_user_profile(self, user_id):
        return self.db.table("profiles").select("name, role").eq("id", user_id).execute().data
        
    def get_date_bounds(self) -> Tuple[date, date]:
        first = self.db.table("appointments").select("appointment_day").order("appointment_day").limit(1).execute().data
        last = self.db.table("appointments").select("appointment_day").order("appointment_day", desc=True).limit(1).execute().data
        
        if not first:
            return date.today(), date.today()
        return date.fromisoformat(first[0]["appointment_day"]), date.fromisoformat(last[0]["appointment_day"])
        
    def _overview(self, start_date: str, end_date: str, only_pending: bool, columns: str = "*", **select_options):
        query = (
            self.db.table("appointment_overview")
            .select(columns, **select_options)
            .gte("appointment_day", start_date)
            .lte("appointment_day", end_date)
        )
        if only_pending:
            query = query.is_("no_show", "null")
        return query

    def get_predictions(self, start_date: str, end_date: str, only_pending: bool):
        return self._overview(start_date, end_date, only_pending)

    def get_prediction_counts(self, start_date: str, end_date: str, only_pending: bool) -> dict:
        """
        Contagens feitas na BD (count='exact', head=True): não descarrega as linhas.
        Risco alto = predicted_no_show, a decisão gravada pelo backend com o threshold do modelo (model_meta.json).
        """
        def count():
            return self._overview(start_date, end_date, only_pending, "appointment_id", count="exact", head=True)

        return {
            "total": count().execute().count or 0,
            "predicted": count().not_.is_("probability", "null").execute().count or 0,
            "high_risk": count().eq("predicted_no_show", True).execute().count or 0,
        }

    def create_appointment(self, patient_id: int, appointment_day: date, sms_received: bool,
                           patient_data: dict | None = None) -> dict:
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
        return self._post("/api/v1/predict-and-save", payload, expected_status=201)

    def _post(self, path: str, payload: dict, expected_status: int) -> dict:
        """POST autenticado ao backend com o token da sessão. Em caso de erro lança BackendError."""
        # get_session() renova o token se tiver expirado
        session = self.db.auth.get_session()
        if session is None:
            raise BackendError("A sessão expirou. Volta a entrar.", 401)
        try:
            res = self.http.post(path, json=payload, headers={"Authorization": f"Bearer {session.access_token}"})
        except httpx.HTTPError:
            raise BackendError("Não foi possível contactar o serviço de previsões. Tenta novamente mais tarde.")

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

    def get_pending_attendance(self, day: date, limit: int = 500) -> list[dict]:
        """Consultas de um dia que ainda não têm presença/falta registada."""
        return (
            self.db.table("appointment_overview")
            .select("appointment_id, patient_id, gender, age, neighbourhood, probability")
            .eq("appointment_day", day.isoformat())
            .is_("no_show", "null")
            .order("patient_id")
            .limit(limit)
            .execute()
            .data
        )

    def register_attendance(self, no_shows: dict[int, bool]) -> int:
        """
        Grava no backend (POST /api/v1/attendance) se cada paciente faltou (True) ou veio (False).
        O backend só grava consultas que já aconteceram. Devolve quantas foram gravadas; em caso de erro
        lança BackendError.
        """
        payload = {"outcomes": [{"appointment_id": int(appointment_id), "no_show": bool(no_show)}
                                for appointment_id, no_show in no_shows.items()]}
        return self._post("/api/v1/attendance", payload, expected_status=200)["saved"]