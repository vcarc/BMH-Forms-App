"""
Unit tests for Patient model.
Tests all Patient model functionality including relationships and data integrity.
"""

import pytest
from datetime import datetime, timedelta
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

        with pytest.raises(Exception):  # name is required
            db.session.commit()

        db.session.rollback()

        # Test missing email
        patient = Patient(
            name="Test Patient",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)

        with pytest.raises(Exception):  # email is required
            db.session.commit()

        db.session.rollback()

        # Test missing professional_id
        patient = Patient(
            name="Test Patient",
            email="test@example.com"
        )
        db.session.add(patient)

        with pytest.raises(Exception):  # professional_id is required
            db.session.commit()

    def test_patient_professional_relationship(self, app_context, confirmed_user):
        """Test patient-professional relationship."""
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        # Test that we can access the professional
        assert patient.professional_id == confirmed_user.id
        # Note: The relationship would be defined in the User model if it exists

    def test_patient_form_results_relationship(self, app_context, confirmed_user):
        """Test patient-form results relationship."""
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        # Create form results for this patient
        form_result1 = FormResult(
            form_name="form1",
            user_identifier="patient@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="completed"
        )

        form_result2 = FormResult(
            form_name="form2",
            user_identifier="patient@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending"
        )

        db.session.add_all([form_result1, form_result2])
        db.session.commit()

        # Test the relationship
        assert hasattr(patient, 'form_results')
        form_results = patient.form_results.all()
        assert len(form_results) == 2
        assert form_result1 in form_results
        assert form_result2 in form_results

    def test_patient_last_form_sent_tracking(self, app_context, confirmed_user):
        """Test last_form_sent field functionality."""
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        # Initially should be None
        assert patient.last_form_sent is None

        # Set last form sent
        now = datetime.utcnow()
        patient.last_form_sent = now
        db.session.commit()

        assert patient.last_form_sent == now

    def test_patient_form_token_tracking(self, app_context, confirmed_user):
        """Test form_token field functionality."""
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        # Initially should be None
        assert patient.form_token is None

        # Set form token
        token = "patient-form-token-123"
        patient.form_token = token
        db.session.commit()

        assert patient.form_token == token

    def test_patient_query_methods(self, app_context, confirmed_user):
        """Test patient query methods."""
        # Create test patients
        patient1 = Patient(
            name="Patient One",
            email="patient1@example.com",
            professional_id=confirmed_user.id
        )

        patient2 = Patient(
            name="Patient Two",
            email="patient2@example.com",
            professional_id=confirmed_user.id
        )

        # Create another professional
        other_professional = User(
            email="other@example.com",
            cpf="999.888.777-66",
            full_name="Other Professional"
        )
        other_professional.set_password("OtherPass123!")
        db.session.add(other_professional)
        db.session.commit()

        patient3 = Patient(
            name="Patient Three",
            email="patient3@example.com",
            professional_id=other_professional.id
        )

        db.session.add_all([patient1, patient2, patient3])
        db.session.commit()

        # Test querying by email
        found_patient = Patient.query.filter_by(email="patient1@example.com").first()
        assert found_patient == patient1

        # Test querying by professional_id
        professional_patients = Patient.query.filter_by(professional_id=confirmed_user.id).all()
        assert len(professional_patients) == 2
        assert patient1 in professional_patients
        assert patient2 in professional_patients
        assert patient3 not in professional_patients

        # Test querying by name
        found_patient = Patient.query.filter_by(name="Patient Two").first()
        assert found_patient == patient2

    def test_patient_repr(self, app_context, confirmed_user):
        """Test patient string representation."""
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        expected_repr = "<Patient Test Patient>"
        assert repr(patient) == expected_repr

    def test_patient_deletion(self, app_context, confirmed_user):
        """Test patient deletion."""
        patient = Patient(
            name="Delete Patient",
            email="delete@example.com",
            professional_id=confirmed_user.id
        )

        db.session.add(patient)
        db.session.commit()

        patient_id = patient.id
        assert patient_id is not None

        # Delete patient
        db.session.delete(patient)
        db.session.commit()

        # Verify patient is deleted
        deleted_patient = db.session.get(Patient, patient_id)
        assert deleted_patient is None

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
        patient.last_form_sent = datetime.utcnow()
        patient.form_token = "updated-token-123"

        db.session.commit()

        # Verify updates
        assert patient.name == "Updated Patient Name"
        assert patient.email == "updated@example.com"
        assert patient.last_form_sent is not None
        assert patient.form_token == "updated-token-123"

    def test_patient_cascade_operations(self, app_context, confirmed_user):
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
        other_professional.set_password("OtherPass123!")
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
        assert Patient.query.filter_by(email="unique@example.com").count() == 2

    def test_patient_name_validation(self, app_context, confirmed_user):
        """Test patient name validation and edge cases."""
        # Test various name formats
        test_names = [
            "John Doe",
            "Maria José da Silva",
            "José",
            "A",  # Single character
            "Very Long Name That Exceeds Normal Length But Should Still Work",
            "Name-With-Hyphens",
            "Name With Numbers 123",
            "Name With Special Chars !@#$%"
        ]

        for i, name in enumerate(test_names):
            patient = Patient(
                name=name,
                email=f"test{i}@example.com",
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()

            # Verify name is stored correctly
            assert patient.name == name

            # Clean up for next iteration
            db.session.delete(patient)
            db.session.commit()

    def test_patient_email_validation(self, app_context, confirmed_user):
        """Test patient email validation and edge cases."""
        # Test various email formats
        test_emails = [
            "test@example.com",
            "user.name@domain-co-uk.example.test",
            "user+tag@example.org",
            "123@example.com",
            "user@sub-domain-com.example.test"
        ]

        for i, email in enumerate(test_emails):
            patient = Patient(
                name=f"Test Patient {i}",
                email=email,
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()

            # Verify email is stored correctly
            assert patient.email == email

            # Clean up for next iteration
            db.session.delete(patient)
            db.session.commit()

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
