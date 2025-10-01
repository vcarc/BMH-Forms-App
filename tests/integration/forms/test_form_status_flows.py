"""
Integration tests for form status flows (pending, completed, cancelled, expired).
Tests how the system handles different form statuses.
"""
import pytest
from flask import url_for
from app.models import Patient, FormResult, UserResponse
from app.services.form_status_service import FormStatusService
from app.extensions import db


class TestFormStatusFlows:
    """Test scenarios with different form statuses."""

    def test_pending_form_access(self, app, client, app_context):
        """Test that pending forms can be accessed and answered."""
        # Create a patient with a pending form
        patient = Patient(
            name="Test Patient",
            email="test@example.com",
            form_token="test_token_pending",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Create form1 for the patient
        service = FormStatusService()
        success, message, token = service.create_forms_for_patient(
            patient.id, ['form1'], 1
        )
        assert success is True

        # Verify form is pending
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['pending']

        # Test: Access form1 intro
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b'form1' in response.data.lower()

        # Test: Answer a question
        response = client.post(
            url_for('form1.question', question_number=1, token=patient.form_token, prof=1),
            data={'answer': '3'},
            follow_redirects=True
        )
        assert response.status_code == 200

        # Verify answer was saved
        from app.blueprints.forms.utils import get_all_answers_from_database
        answers = get_all_answers_from_database(patient.email, 'form1', 1)
        assert len(answers) >= 1

    def test_completed_form_handling(self, app, client, app_context):
        """Test that completed forms redirect to next form or show completion message."""
        # Create a patient with a completed form
        patient = Patient(
            name="Test Patient",
            email="test@example.com",
            form_token="test_token_completed",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Create form1 and mark it as completed
        service = FormStatusService()
        success, message, token = service.create_forms_for_patient(
            patient.id, ['form1'], 1
        )
        assert success is True

        # Mark form as completed
        completion_success = service.mark_form_completed(patient.id, 'form1')
        assert completion_success is True

        # Verify form is completed
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['completed']

        # Test: User tries to access completed form
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should show completion message since no more forms
        assert b'completou' in response.data.lower()

    def test_cancelled_form_handling(self, app, client, app_context):
        """Test that cancelled forms show error message."""
        # Create a patient with a cancelled form
        patient = Patient(
            name="Test Patient",
            email="test@example.com",
            form_token="test_token_cancelled",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Create form1 and mark it as cancelled
        service = FormStatusService()
        success, message, token = service.create_forms_for_patient(
            patient.id, ['form1'], 1
        )
        assert success is True

        # Manually mark form as cancelled
        form_result = FormResult.query.filter_by(
            patient_id=patient.id, form_name='form1'
        ).first()
        form_result.submission_status = 'cancelled'
        db.session.commit()

        # Verify form is cancelled
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['cancelled']

        # Test: User tries to access cancelled form
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should show error message
        assert b'Link expirado' in response.data.lower() or b'error' in response.data.lower()

    def test_expired_form_handling(self, app, client, app_context):
        """Test that expired forms show error message."""
        # Create a patient with an expired form
        patient = Patient(
            name="Test Patient",
            email="test@example.com",
            form_token="test_token_expired",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Create form1 and mark it as expired
        service = FormStatusService()
        success, message, token = service.create_forms_for_patient(
            patient.id, ['form1'], 1
        )
        assert success is True

        # Manually mark form as expired
        form_result = FormResult.query.filter_by(
            patient_id=patient.id, form_name='form1'
        ).first()
        form_result.submission_status = 'expired'
        db.session.commit()

        # Verify form is expired
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['expired']

        # Test: User tries to access expired form
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should show error message
        assert b'Link expirado' in response.data.lower() or b'error' in response.data.lower()

    def test_mixed_status_forms(self, app, client, app_context):
        """Test handling of multiple forms with different statuses."""
        # Create a patient with multiple forms in different statuses
        patient = Patient(
            name="Test Patient",
            email="test@example.com",
            form_token="test_token_mixed",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Create multiple forms
        service = FormStatusService()
        success, message, token = service.create_forms_for_patient(
            patient.id, ['form1', 'form2', 'form3', 'form4'], 1
        )
        assert success is True

        # Mark form1 as completed
        completion_success = service.mark_form_completed(patient.id, 'form1')
        assert completion_success is True

        # Mark form2 as cancelled
        form_result = FormResult.query.filter_by(
            patient_id=patient.id, form_name='form2'
        ).first()
        form_result.submission_status = 'cancelled'
        db.session.commit()

        # Mark form3 as expired
        form_result = FormResult.query.filter_by(
            patient_id=patient.id, form_name='form3'
        ).first()
        form_result.submission_status = 'expired'
        db.session.commit()

        # Verify statuses
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['completed']
        assert 'form2' in forms['cancelled']
        assert 'form3' in forms['expired']
        assert 'form4' in forms['pending']

        # Test: User accesses form1 (completed) - should redirect to form4 (pending)
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should redirect to form4 (next pending form)
        assert b'form4' in response.data.lower()

        # Test: User accesses form2 (cancelled) - should show error
        response = client.get(
            url_for('form2.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should show error message
        assert b'Link expirado' in response.data.lower() or b'error' in response.data.lower()

        # Test: User accesses form3 (expired) - should show error
        response = client.get(
            url_for('form3.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should show error message
        assert b'Link expirado' in response.data.lower() or b'error' in response.data.lower()

        # Test: User accesses form4 (pending) - should work normally
        response = client.get(
            url_for('form4.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b'form4' in response.data.lower() 