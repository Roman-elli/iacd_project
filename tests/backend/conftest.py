"""Fixtures dos testes do backend."""

import pytest

from support.backend_app import EXISTING_PATIENT, TOKEN, USER_ID
from support.fakes import FakeSupabase


@pytest.fixture
def db():
    fake = FakeSupabase(
        {
            "patients": [EXISTING_PATIENT],
            "appointments": [
                {"appointment_id": 1, "patient_id": 7, "no_show": True},
                {"appointment_id": 2, "patient_id": 7, "no_show": False},
                {"appointment_id": 3, "patient_id": 7, "no_show": None},  # ainda não aconteceu
                {"appointment_id": 4, "patient_id": 99, "no_show": True},  # outro paciente
            ],
        }
    )
    fake.add_staff(TOKEN, USER_ID)
    return fake
