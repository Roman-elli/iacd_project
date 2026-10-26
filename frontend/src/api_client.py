import os
from supabase import Client, create_client
from datetime import date
from typing import Tuple
from dotenv import load_dotenv

# Força o carregamento do .env logo aqui
load_dotenv()

class APIClient:
    def __init__(self):
        url = os.environ.get("SUPABASE_URL")
        key = os.environ.get("SUPABASE_KEY")
        
        # Agora, se faltarem as chaves, ele avisa-nos logo qual é o problema!
        if not url or not key:
            raise ValueError("⚠️ Faltam as chaves SUPABASE_URL e SUPABASE_KEY no ficheiro .env. Verifica se o ficheiro existe e tem os nomes corretos!")
            
        self.db: Client = create_client(url, key)
            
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

    def get_prediction_counts(self, start_date: str, end_date: str, only_pending: bool, high_risk_threshold: float) -> dict:
        """Contagens feitas na BD (count='exact', head=True): não descarrega as linhas."""
        def count():
            return self._overview(start_date, end_date, only_pending, "appointment_id", count="exact", head=True)

        return {
            "total": count().execute().count or 0,
            "predicted": count().not_.is_("probability", "null").execute().count or 0,
            "high_risk": count().gte("probability", high_risk_threshold).execute().count or 0,
        }

    def create_appointment(self, patient_data: dict, appointment_data: dict, is_new_patient: bool):
        if is_new_patient:
            self.db.table("patients").insert(patient_data).execute()
        return self.db.table("appointments").insert(appointment_data).execute()