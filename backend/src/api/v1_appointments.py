import os
import pandas as pd
from datetime import datetime
from flask import Blueprint, request, jsonify
from supabase import create_client, Client
from pydantic import ValidationError

from core.ml_engine import MLEngine
from domain.schemas import NewAppointmentRequest

appointments_bp = Blueprint('appointments', __name__)

# O backend utiliza a SECRET KEY para ter permissões de escrita absolutas e seguras
supabase_url = os.environ.get("SUPABASE_URL")
supabase_key = os.environ.get("SUPABASE_SECRET_KEY")
db: Client = create_client(supabase_url, supabase_key)

@appointments_bp.route('/predict-and-save', methods=['POST'])
def predict_and_save():
    try:
        # 1. Validar estrutura dos dados (Pydantic)
        req = NewAppointmentRequest(**request.json)
        
        # 2. Obter ou Criar Paciente no Supabase
        patient_db = None
        if req.is_new_patient:
            patient_db = req.patient_data.model_dump()
            patient_db["patient_id"] = req.patient_id
            db.table("patients").insert(patient_db).execute()
        else:
            res = db.table("patients").select("*").eq("patient_id", req.patient_id).execute()
            if not res.data:
                return jsonify({"error": "Paciente não encontrado"}), 404
            patient_db = res.data[0]

        # 3. Calcular Histórico Seguro (Feature Engineering)
        historico = db.table("appointments") \
            .select("no_show") \
            .eq("patient_id", req.patient_id) \
            .not_.is_("no_show", "null") \
            .execute().data
        
        past_appointments = len(historico)
        past_noshows = sum(1 for c in historico if c.get("no_show") is True)
        patient_noshow_rate = past_noshows / past_appointments if past_appointments > 0 else 0.0

        # 4. Calcular Waiting Days e Risco do Bairro
        hoje = datetime.now().date()
        waiting_days = (req.appointment_data.appointment_day - hoje).days
        if waiting_days < 0: waiting_days = 0

        # Vamos buscar a instância Singleton do Modelo
        ml = MLEngine(models_dir="") # O caminho já foi carregado no app.py
        bairro_risco = ml.get_neighbourhood_risk(patient_db["neighbourhood"])

        # 5. Criar DataFrame e Prever
        features = pd.DataFrame([{
            "Gender": patient_db["gender"],
            "Age": patient_db["age"],
            "Scholarship": patient_db["scholarship"],
            "Hipertension": patient_db["hipertension"],
            "Diabetes": patient_db["diabetes"],
            "Alcoholism": patient_db["alcoholism"],
            "Handcap": patient_db["handcap"],
            "SMS_received": req.appointment_data.sms_received,
            "WaitingDays": waiting_days,
            "Past_Appointments": past_appointments,
            "Past_NoShows": past_noshows,
            "Patient_NoShow_Rate": patient_noshow_rate,
            "Neighbourhood_Risk": bairro_risco
        }])

        probability = ml.predict(features)

        # 6. Guardar Consulta no Supabase
        appt_insert = req.appointment_data.model_dump()
        appt_insert["patient_id"] = req.patient_id
        appt_insert["appointment_day"] = appt_insert["appointment_day"].isoformat()
        
        res_appt = db.table("appointments").insert(appt_insert).execute()
        new_appt_id = res_appt.data[0]["appointment_id"]

        # 7. Guardar Previsão no Supabase
        pred_data = {
            "appointment_id": new_appt_id,
            "probability": probability,
            "model_name": "LightGBM_v1"
        }
        db.table("predictions").insert(pred_data).execute()

        # 8. Retornar Sucesso ao Frontend
        return jsonify({
            "message": "Consulta e Previsão registadas",
            "appointment_id": new_appt_id,
            "probability": probability
        }), 201

    except ValidationError as e:
        return jsonify({"error": "Dados inválidos", "details": e.errors()}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500