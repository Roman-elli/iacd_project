"""Backend de teste: a app Flask carregada pelo caminho, o paciente de exemplo e o corpo de uma marcação."""

import importlib.util
from datetime import UTC, datetime, timedelta

from support.helpers import PROJECT_ROOT

USER_ID = "00000000-0000-0000-0000-000000000001"
TOKEN = "token-da-ana"
EXISTING_PATIENT = dict(
    patient_id=7,
    gender="M",
    age=40,
    neighbourhood="CENTRO",
    scholarship=False,
    hipertension=True,
    diabetes=False,
    alcoholism=False,
    handcap=0,
)
NEW_PATIENT = {k: v for k, v in EXISTING_PATIENT.items() if k != "patient_id"}


def load_backend_app():
    # Carregado pelo caminho porque frontend/src também tem um app.py
    spec = importlib.util.spec_from_file_location("backend_app", PROJECT_ROOT / "backend/src/app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def body(patient_id=7, new=False, days_ahead=10, patient_data=None, **appointment):
    return {
        "patient_id": patient_id,
        "is_new_patient": new,
        "patient_data": patient_data,
        "appointment_data": {
            # A API conta os dias de espera em UTC
            "appointment_day": (datetime.now(UTC).date() + timedelta(days=days_ahead)).isoformat(),
            "sms_received": True,
            **appointment,
        },
    }


def post(client, payload, token=TOKEN, **kwargs):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/api/v1/predict-and-save", json=payload, headers=headers, **kwargs)
