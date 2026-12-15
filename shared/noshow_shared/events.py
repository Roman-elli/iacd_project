"""Eventos trocados pelo Kafka. Publicados pelo backend (source="app") e pelo gerador (source="generator")."""

from datetime import date
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, Field, field_validator

TOPIC_APPOINTMENTS = "appointments"
TOPIC_OUTCOMES = "appointment-outcomes"


class PatientData(BaseModel):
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


class AppointmentScheduled(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    source: Literal["app", "generator"]
    hospital_id: int = Field(..., ge=0)
    appointment_id: int = Field(..., gt=0)
    patient_id: int = Field(..., gt=0, le=2**63 - 1)
    patient: PatientData
    scheduled_at: AwareDatetime
    appointment_day: date
    sms_received: bool
    # Só a app os preenche (prevê no momento da marcação); os eventos do gerador são pontuados em lote.
    # model_name e predicted_no_show (decisão com o threshold desse modelo) permitem medir cada versão do modelo
    probability: float | None = Field(default=None, ge=0, le=1)
    model_name: str | None = None
    predicted_no_show: bool | None = None


class AppointmentOutcome(BaseModel):
    event_id: UUID = Field(default_factory=uuid4)
    appointment_id: int = Field(..., gt=0)
    no_show: bool
    recorded_at: AwareDatetime
