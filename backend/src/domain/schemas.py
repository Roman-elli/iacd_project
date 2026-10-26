from pydantic import BaseModel, Field
from typing import Optional
from datetime import date

class PatientData(BaseModel):
    # Validações rigorosas: Idade entre 0 e 120, Deficiência entre 0 e 4
    gender: str = Field(..., pattern="^[FM]$")
    age: int = Field(..., ge=0, le=120)
    neighbourhood: str
    scholarship: bool
    hipertension: bool
    diabetes: bool
    alcoholism: bool
    handcap: int = Field(..., ge=0, le=4)

class AppointmentData(BaseModel):
    appointment_day: date
    sms_received: bool
    created_by: str

class NewAppointmentRequest(BaseModel):
    patient_id: int
    is_new_patient: bool
    # patient_data é opcional porque se o paciente já existir, o Frontend não o envia
    patient_data: Optional[PatientData] = None
    appointment_data: AppointmentData