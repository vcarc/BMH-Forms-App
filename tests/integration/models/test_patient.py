"""
Patient schema, persistence and form-result relationship contracts.
"""

import pytest
from datetime import datetime, timezone
from sqlalchemy.exc import IntegrityError
from app.models import Patient, User, FormResult
from app.extensions import db


class TestPatientModel:
    """Test cases for Patient model."""

    def test_patient_creation(self, app_context, confirmed_user):
        """Test basic patient creation."""
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        assert patient.id is not None
        assert patient.name == "Test Patient"
        assert patient.email == "patient@example.com"
        assert patient.professional_id == confirmed_user.id
        assert patient.last_form_sent is None
        assert patient.form_token is None

    def test_patient_required_fields(self, app_context, confirmed_user):
        """Test required field validation."""
        # Test missing name
        patient = Patient(
            email="test@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()

        # Test missing email
        patient = Patient(
            name="Test Patient",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()

        # Test missing professional_id
        patient = Patient(
            name="Test Patient",
            email="test@example.com"
        )
        db.session.add(patient)

        with pytest.raises(IntegrityError):
            db.session.commit()

        # Note: The relationship would be defined in the User model if it exists

    def test_patient_update(self, app_context, confirmed_user):
        """Test patient update operations."""
        patient = Patient(
            name="Update Patient",
            email="update@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        # Update patient fields
        patient.name = "Updated Patient Name"
        patient.email = "updated@example.com"
        sent_at = datetime.now(timezone.utc).replace(tzinfo=None)
        patient.last_form_sent = sent_at
        patient.form_token = "updated-token-123"

        db.session.commit()

        db.session.expire_all()
        # Verify the database values rather than the assigned Python attributes.
        assert patient.name == "Updated Patient Name"
        assert patient.email == "updated@example.com"
        assert patient.last_form_sent == sent_at
        assert patient.form_token == "updated-token-123"

    def test_orm_deletion_detaches_forms_without_deleting_results(self, app_context, confirmed_user):
        """Test patient cascade operations with related data."""
        patient = Patient(
            name="Cascade Patient",
            email="cascade@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        # Create form results for this patient
        form_result = FormResult(
            form_name="form1",
            user_identifier="cascade@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Verify relationship exists
        assert form_result.patient_id == patient.id
        assert form_result in patient.form_results.all()

        # Test that deleting patient doesn't automatically delete form results
        # (This depends on your cascade settings)
        patient_id = patient.id
        form_result_id = form_result.id

        db.session.delete(patient)
        db.session.commit()

        # Verify patient is deleted
        deleted_patient = db.session.get(Patient, patient_id)
        assert deleted_patient is None

        # Check form result (depends on cascade settings)
        remaining_form_result = db.session.get(FormResult, form_result_id)
        # If cascade is not set, form result should still exist but patient_id should be None
        assert remaining_form_result is not None
        assert remaining_form_result.patient_id is None

    def test_patient_email_uniqueness(self, app_context, confirmed_user):
        """Test patient email uniqueness within professional scope."""
        # Create first patient
        patient1 = Patient(
            name="Patient One",
            email="unique@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient1)
        db.session.commit()

        # Create another professional
        other_professional = User(
            email="other@example.com",
            cpf="111.222.333-44",
            full_name="Other Professional"
        )
        db.session.add(other_professional)
        db.session.commit()

        # Same email with different professional should be allowed
        # (This depends on your database constraints)
        patient2 = Patient(
            name="Patient Two",
            email="unique@example.com",  # Same email
            professional_id=other_professional.id  # Different professional
        )

        db.session.add(patient2)
        db.session.commit()

        # Both patients should exist
        matches = Patient.query.filter_by(email="unique@example.com").all()
        assert {patient.professional_id for patient in matches} == {
            confirmed_user.id, other_professional.id}
        assert len(matches) == 2

    def test_patient_professional_foreign_key_constraint(self):
        from sqlalchemy import create_engine
        from sqlalchemy.exc import IntegrityError
        from sqlalchemy.orm import Session
        engine = create_engine('sqlite://')
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql('PRAGMA foreign_keys=ON')
                db.metadata.create_all(connection)
                with Session(connection) as isolated:
                    isolated.add(Patient(name='Synthetic', email='synthetic@example.test', professional_id=99999))
                    with pytest.raises(IntegrityError):
                        isolated.commit()
                    isolated.rollback()
        finally:
            engine.dispose()

    def test_patient_form_results_dynamic_relationship(self, app_context, confirmed_user):
        """Test patient form results dynamic relationship queries."""
        patient = Patient(
            name="Dynamic Patient",
            email="dynamic@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        # Create multiple form results with different statuses
        completed_form = FormResult(
            form_name="form1",
            user_identifier="dynamic@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed"
        )

        pending_form = FormResult(
            form_name="form2",
            user_identifier="dynamic@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending"
        )

        cancelled_form = FormResult(
            form_name="form3",
            user_identifier="dynamic@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="cancelled"
        )

        db.session.add_all([completed_form, pending_form, cancelled_form])
        db.session.commit()

        # Test dynamic relationship queries
        all_forms = patient.form_results.all()
        assert len(all_forms) == 3

        completed_forms = patient.form_results.filter_by(submission_status="completed").all()
        assert len(completed_forms) == 1
        assert completed_forms[0] == completed_form

        pending_forms = patient.form_results.filter_by(submission_status="pending").all()
        assert len(pending_forms) == 1
        assert pending_forms[0] == pending_form

        # Test counting
        total_count = patient.form_results.count()
        assert total_count == 3

        completed_count = patient.form_results.filter_by(submission_status="completed").count()
        assert completed_count == 1
