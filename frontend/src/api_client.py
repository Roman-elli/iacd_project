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
        
    def get_predictions(self, start_date: str, end_date: str, only_pending: bool):
        query = (
            self.db.table("appointment_overview")
            .select("*", count=None, head=None)
            .gte("appointment_day", start_date)
            .lte("appointment_day", end_date)
        )
        if only_pending:
            query = query.is_("no_show", "null")
        return query
        
    def create_appointment(self, patient_data: dict, appointment_data: dict, is_new_patient: bool):
        if is_new_patient:
            self.db.table("patients").insert(patient_data).execute()
        return self.db.table("appointments").insert(appointment_data).execute()