from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Optional
from datetime import date, datetime, timezone

class PatientData(BaseModel):
    # Validações rigorosas: Idade entre 0 e 120, Deficiência entre 0 e 4
    gender: str = Field(..., pattern="^[FM]$")
    age: int = Field(..., ge=0, le=120)
    neighbourhood: str = Field(..., min_length=1, max_length=100)
    scholarship: bool
    hipertension: bool
    diabetes: bool
    alcoholism: bool
    handcap: int = Field(..., ge=0, le=4)

    @field_validator("neighbourhood", mode="before")
    @classmethod
    def normalize_neighbourhood(cls, value):
        # O dataset e o risco dos bairros usam nomes em maiúsculas
        return value.strip().upper() if isinstance(value, str) else value

class AppointmentData(BaseModel):
    appointment_day: date
    sms_received: bool
    # created_by não vem do pedido: é o utilizador do token (ver api/auth.py)

    @field_validator("appointment_day")
    @classmethod
    def not_in_the_past(cls, value: date) -> date:
        # Em UTC, tal como os dias de espera no modelo
        if value < datetime.now(timezone.utc).date():
            raise ValueError("A data da consulta não pode estar no passado")
        return value

class NewAppointmentRequest(BaseModel):
    patient_id: int = Field(..., gt=0, le=2**63 - 1)  # BIGINT na BD
    is_new_patient: bool
    # patient_data é opcional porque se o paciente já existir, o Frontend não o envia
    patient_data: Optional[PatientData] = None
    appointment_data: AppointmentData

    @model_validator(mode="after")
    def new_patient_needs_data(self):
        if self.is_new_patient and self.patient_data is None:
            raise ValueError("patient_data é obrigatório para um paciente novo")
        return self
