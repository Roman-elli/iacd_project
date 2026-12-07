from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Optional
from datetime import date, datetime, timezone

# O mesmo paciente que vai nos eventos do Kafka: a API e o gerador validam-no da mesma forma
from noshow_shared.events import PatientData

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
