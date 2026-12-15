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


class AttendanceItem(BaseModel):
    appointment_id: int = Field(..., gt=0, le=2**63 - 1)
    no_show: bool  # True = faltou, False = veio


class AttendanceRequest(BaseModel):
    # Uma página de "Registar presença" (o frontend lista até 500 consultas por dia)
    outcomes: list[AttendanceItem] = Field(..., min_length=1, max_length=500)

    @field_validator("outcomes")
    @classmethod
    def one_per_appointment(cls, outcomes: list[AttendanceItem]) -> list[AttendanceItem]:
        ids = [o.appointment_id for o in outcomes]
        if len(ids) != len(set(ids)):
            raise ValueError("Cada consulta só pode aparecer uma vez")
        return outcomes


# --- Leituras (query string). Cada uma fica no audit_log com os filtros e as consultas mostradas.

MAX_ROWS = 500  # o máximo de linhas que uma leitura devolve (e que o audit_log guarda por registo)


class PredictionsQuery(BaseModel):
    start: date
    end: date
    only_pending: bool = False          # só consultas sem presença registada
    min_probability: float = Field(0.0, ge=0, le=1)
    limit: int = Field(MAX_ROWS, ge=1, le=MAX_ROWS)

    @model_validator(mode="after")
    def start_before_end(self):
        if self.start > self.end:
            raise ValueError("start tem de ser anterior ou igual a end")
        return self


class PendingAttendanceQuery(BaseModel):
    day: date


class AuditQuery(BaseModel):
    patient_id: Optional[int] = Field(None, gt=0, le=2**63 - 1)
    limit: int = Field(100, ge=1, le=MAX_ROWS)
