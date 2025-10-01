"""
Test form completion fix and race condition handling.
"""

import pytest
from flask import url_for
from app.models import Patient, FormResult, UserResponse
from app.services.form_status_service import FormStatusService


class TestFormCompletionFix:
    """Test the form completion fix and race condition handling."""

    def test_form_completion_with_correct_validation(self, app, client, app_context):
        """Test that form completion works with the corrected validation logic."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create form result
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()

            # Save some answers
            from app.blueprints.forms.utils import save_answer_to_database
            for question_id in range(1, 6):  # Assuming form1 has 5 questions
                success = save_answer_to_database(
                    user_identifier=patient.email,
                    form_name='form1',
                    question_id=question_id,
                    answer=question_id + 2,
                    professional_id=str(professional.id),
                    form_token='test_token_123'
                )
                assert success is True

            # Test completion via AJAX
            response = client.post(
                url_for('form1.complete_form', token='test_token_123', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON response, not HTML
            assert response.status_code == 200
            assert response.headers['Content-Type'] == 'application/json'
            
            data = response.get_json()
            assert data['success'] is True
            assert 'redirect_url' in data

    def test_completed_form_completion_handling(self, app, client, app_context):
        """Test that completed forms can still be accessed for completion processing."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create completed form result
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='completed'
            )
            db.session.add(form_result)
            db.session.commit()

            # Test completion via AJAX - should work with corrected validation
            response = client.post(
                url_for('form1.complete_form', token='test_token_123', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON response, not HTML
            assert response.status_code == 200
            assert response.headers['Content-Type'] == 'application/json'
            
            data = response.get_json()
            assert data['success'] is True

    def test_race_condition_handling(self, app, client, app_context):
        """Test that race conditions are handled gracefully."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create form result
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()

            # Save answers
            from app.blueprints.forms.utils import save_answer_to_database
            for question_id in range(1, 6):
                success = save_answer_to_database(
                    user_identifier=patient.email,
                    form_name='form1',
                    question_id=question_id,
                    answer=question_id + 2,
                    professional_id=str(professional.id),
                    form_token='test_token_123'
                )
                assert success is True

            # Mark form as completed (simulating race condition)
            service = FormStatusService()
            service.mark_form_completed(patient.id, 'form1', 'test_token_123')

            # Test completion via AJAX - should still work
            response = client.post(
                url_for('form1.complete_form') + f'?token=test_token_123&prof={professional.id}',
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON response, not HTML
            assert response.status_code == 200
            assert response.headers['Content-Type'] == 'application/json'
            
            data = response.get_json()
            assert data['success'] is True

    def test_invalid_form_completion_handling(self, app, client, app_context):
        """Test that invalid form completion requests are handled properly."""
        with app.app_context():
            # Test with invalid token
            response = client.post(
                url_for('form1.complete_form', token='invalid_token', prof=1),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON error response
            assert response.status_code == 400
            assert response.headers['Content-Type'] == 'application/json'
            
            data = response.get_json()
            assert data['success'] is False
            assert 'flash_message' in data

    def test_form_completion_without_answers(self, app, client, app_context):
        """Test that form completion fails when no answers are provided."""
        with app.app_context():
            # Create professional
            from app.models import User
            professional = User(
                email='test_prof@test.com',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient
            patient = Patient(
                name='Test Patient',
                email='test_patient@test.com',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            # Create form result
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()

            # Test completion without answers
            response = client.post(
                url_for('form1.complete_form', token='test_token_123', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON error response
            assert response.status_code == 400
            assert response.headers['Content-Type'] == 'application/json'
            
            data = response.get_json()
            assert data['success'] is False
            assert 'flash_message' in data 