"""Synthetic records for the dashboard/comparison service integration contracts."""

import json
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import FormResult, Patient, User


@pytest.fixture
def service_records(app_context, confirmed_user):
    other = User(
        email="service-other@example.test",
        full_name="Other professional",
        cpf="11122233399",
        password_hash="not-used-for-login",
        is_confirmed=True,
    )
    db.session.add(other)
    db.session.flush()
    patient = Patient(
        name="Owned patient",
        email="owned@example.test",
        professional_id=confirmed_user.id,
    )
    second_patient = Patient(
        name="Second patient",
        email="second@example.test",
        professional_id=confirmed_user.id,
    )
    other_patient = Patient(
        name="Foreign patient", email="foreign@example.test", professional_id=other.id
    )
    db.session.add_all([patient, second_patient, other_patient])
    db.session.commit()

    def create(
        *,
        form_name="form1",
        status="completed",
        person=patient,
        professional=None,
        created_at=None,
        answer=3,
        answers=True
    ):
        professional = professional or confirmed_user
        count = {"form1": 32, "form2": 18, "form3": 66, "form4": 21}[form_name]
        record = FormResult(
            professional_id=str(professional.id),
            patient_id=person.id if person else None,
            user_identifier=person.email if person else professional.email,
            form_name=form_name,
            submission_status=status,
            form_token=uuid4().hex,
            short_id=uuid4().hex[:8],
            created_at=created_at or datetime(2024, 2, 1, 12),
            form_data=(
                json.dumps({str(q): answer for q in range(1, count + 1)})
                if answers
                else None
            ),
        )
        db.session.add(record)
        db.session.commit()
        return record

    return SimpleNamespace(
        owner=confirmed_user,
        other=other,
        patient=patient,
        second_patient=second_patient,
        other_patient=other_patient,
        create=create,
    )
