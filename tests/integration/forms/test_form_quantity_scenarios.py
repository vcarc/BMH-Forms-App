"""
Integration tests for form quantity scenarios (1, 2, 3, 4 forms).
Tests complete flows for different numbers of forms sent to patients.
"""
import pytest
from flask import url_for
from app.models import Patient, FormResult, UserResponse
from app.services.form_status_service import FormStatusService
from app.extensions import db


class TestFormQuantityScenarios:
    """Test scenarios with different numbers of forms sent to patients."""

    def test_single_form_completion_simple(self, app, client, app_context):
        """Test basic form completion flow without complex session management."""
        # Create a patient with 1 form (form1)
        patient = Patient(
            name="Test Patient",
            email="test@example.com",
            form_token="test_token_simple",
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

        # Verify form is created with pending status
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['pending']
        assert len(forms['completed']) == 0

        # Test: Access form1 intro
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        assert b'form1' in response.data.lower()

        # Test: Answer a few questions to verify the flow works
        for question_num in range(1, 4):  # Just test first 3 questions
            response = client.post(
                url_for('form1.question', question_number=question_num, token=patient.form_token, prof=1),
                data={'answer': '3'},
                follow_redirects=True
            )
            assert response.status_code == 200

        # Verify answers were saved
        from app.blueprints.forms.utils import get_all_answers_from_database
        answers = get_all_answers_from_database(patient.email, 'form1', 1)
        assert len(answers) >= 3  # At least 3 answers should be saved

        # Test: Manually mark form as completed using the service
        completion_success = service.mark_form_completed(patient.id, 'form1')
        assert completion_success is True

        # Verify form is now completed
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['completed']
        assert len(forms['pending']) == 0

        # Test: User returns to form1 link after completion
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should show completion message since no more forms
        assert b'completou' in response.data.lower()

    def test_two_form_sequence_simple(self, app, client, app_context):
        """Test two-form sequence using direct service calls."""
        # Create a patient with 2 forms (form1, form2)
        patient = Patient(
            name="Test Patient",
            email="test@example.com",
            form_token="test_token_two",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Create form1 and form2 for the patient
        service = FormStatusService()
        success, message, token = service.create_forms_for_patient(
            patient.id, ['form1', 'form2'], 1
        )
        assert success is True

        # Verify both forms are pending
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['pending']
        assert 'form2' in forms['pending']
        assert len(forms['completed']) == 0

        # Complete form1
        completion_success = service.mark_form_completed(patient.id, 'form1')
        assert completion_success is True

        # Verify: form1 is completed, form2 is pending
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['completed']
        assert 'form2' in forms['pending']

        # Test: User should be redirected to form2
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should redirect to form2 intro
        assert b'form2' in response.data.lower()

        # Complete form2
        completion_success = service.mark_form_completed(patient.id, 'form2')
        assert completion_success is True

        # Verify: Both forms are completed
        forms = service.get_patient_forms(patient.id)
        assert 'form1' in forms['completed']
        assert 'form2' in forms['completed']
        assert len(forms['pending']) == 0

        # Test: User returns after all forms completed
        response = client.get(
            url_for('form1.intro', token=patient.form_token, prof=1),
            follow_redirects=True
        )
        assert response.status_code == 200
        # Should show completion message
        assert b'completou' in response.data.lower() 