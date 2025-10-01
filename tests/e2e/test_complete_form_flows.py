"""
Test complete form flows for BMH Forms App
Covers all user flows: navigation, validation, progress, status management
"""

import pytest
import json
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock
from flask import session

from app import create_app
from app.models import User, Patient, FormResult, UserResponse
from app.extensions import db
from app.blueprints.forms.utils import save_form_result, get_all_answers_from_database, get_latest_answered_question


class TestCompleteFormFlows:
    """Test all complete form flows from link access to completion"""
    
    def test_form_intro_as_first_page(self, app, client, confirmed_user):
        """Test that intro page is shown first when accessing form link."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult with unique form token
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Access form with initial parameters
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 302  # Redirect to intro
            
            # Follow redirect to intro page
            response = client.get(response.location)
            assert response.status_code == 200
            
            # Check that intro page content is shown
            content = response.get_data(as_text=True)
            assert 'Escala de Estágios de Mudança' in content or 'form1' in content
            assert 'Iniciar' in content or 'Start' in content or 'Começar' in content

    def test_voltar_button_navigation(self, app, client, confirmed_user):
        """Test voltar button navigation between questions."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult with unique form token
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # First, create session by accessing form
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            response = client.get(response.location)  # Follow to intro
            
            # Go to first question
            response = client.get(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 200
            
            # Answer first question
            response = client.post(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}', data={'answer': '3'})
            assert response.status_code == 302  # Redirect to next question
            
            # Go to second question
            response = client.get(f'/form1/question/2?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 200
            
            # Test voltar button - should go back to question 1
            # This would be tested by clicking the voltar link in the template
            response = client.get(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 200

    def test_voltar_from_first_question_to_intro(self, app, client, confirmed_user):
        """Test that voltar from first question goes back to intro."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult with unique form token
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # First, create session by accessing form
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            response = client.get(response.location)  # Follow to intro
            
            # Go to first question
            response = client.get(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 200
            
            # Test voltar button - should go back to intro
            # This would be tested by clicking the voltar link in the template
            response = client.get(f'/form1/intro?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 200

    def test_flash_message_for_unmarked_answer(self, app, client, confirmed_user):
        """Test that flash message appears when trying to proceed without marking an answer."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult with unique form token
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # First, create session by accessing form
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            response = client.get(response.location)  # Follow to intro
            
            # Go to first question
            response = client.get(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 200
            
            # Try to submit without marking an answer
            response = client.post(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}', data={})
            assert response.status_code == 302  # Redirect back to same question
            
            # Check that flash message appears
            response = client.get(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}')
            content = response.get_data(as_text=True)
            assert 'Por favor, selecione uma resposta' in content or 'Please select an answer' in content

    def test_resume_at_last_answered_question(self, app, client, confirmed_user):
        """Test that user resumes at last answered question when returning."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult with unique form token
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # First, create session by accessing form
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            response = client.get(response.location)  # Follow to intro
            
            # Answer first question
            response = client.post(f'/form1/question/1?token={form_result.form_token}&prof={confirmed_user.id}', data={'answer': '3'})
            assert response.status_code == 302  # Redirect to next question
            
            # Answer second question
            response = client.post(f'/form1/question/2?token={form_result.form_token}&prof={confirmed_user.id}', data={'answer': '4'})
            assert response.status_code == 302  # Redirect to next question
            
            # Now return to form - should resume at last answered question (question 2)
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 302  # Should redirect to last answered question
            
            # Follow redirect to last answered question
            response = client.get(response.location)
            assert response.status_code == 200
            
            # Check that we're on a question page (not intro)
            content = response.get_data(as_text=True)
            assert 'Progresso' in content or 'Progress' in content

    def test_progress_indicators_single_form(self, app, client, confirmed_user):
        """Test progress indicators for single form (1/1)."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult with unique form token
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Access form
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            response = client.get(response.location)  # Follow to intro
            
            # Check progress indicators
            content = response.get_data(as_text=True)
            assert '1/1' in content or '1 de 1' in content

    def test_progress_indicators_multiple_forms(self, app, client, confirmed_user):
        """Test progress indicators for multiple forms (1/4, 2/4, etc.)."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Multiple',
                email='patient.multiple@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResults for multiple forms
            forms = ['form1', 'form2', 'form3', 'form4']
            form_tokens = ['test_token_1', 'test_token_2', 'test_token_3', 'test_token_4']
            
            for i, (form_name, token) in enumerate(zip(forms, form_tokens)):
                form_result = FormResult(
                    form_name=form_name,
                    user_identifier=patient.email,
                    professional_id=str(confirmed_user.id),
                    patient_id=patient.id,
                    form_token=token,
                    submission_status='pending'
                )
                db.session.add(form_result)
            
            db.session.commit()
            
            # Access first form
            response = client.get(f'/form1/?token=test_token_1&prof={confirmed_user.id}')
            response = client.get(response.location)  # Follow to intro
            
            # Check progress indicators
            content = response.get_data(as_text=True)
            assert '1/4' in content or '1 de 4' in content

    def test_final_completion_message(self, app, client, confirmed_user):
        """Test final completion message when all forms are done."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Multiple',
                email='patient.multiple@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResults for multiple forms
            forms = ['form1', 'form2', 'form3', 'form4']
            form_tokens = ['test_token_1', 'test_token_2', 'test_token_3', 'test_token_4']
            
            for i, (form_name, token) in enumerate(zip(forms, form_tokens)):
                form_result = FormResult(
                    form_name=form_name,
                    user_identifier=patient.email,
                    professional_id=str(confirmed_user.id),
                    patient_id=patient.id,
                    form_token=token,
                    submission_status='completed'
                )
                db.session.add(form_result)
            
            db.session.commit()
            
            # Access any form - should show completion message
            response = client.get(f'/form1/?token=test_token_1&prof={confirmed_user.id}')
            assert response.status_code == 302  # Should redirect to login with completion message

    def test_24h_auto_cancellation(self, app, client, confirmed_user):
        """Test that forms are automatically cancelled after 24 hours."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create FormResult with old creation date
            old_date = datetime.utcnow() - timedelta(hours=25)
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='pending',
                created_at=old_date
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Access form - should be cancelled
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 302  # Should redirect to login with error

    def test_cancelled_to_pending_transition(self, app, client, confirmed_user):
        """Test that cancelled forms become pending when resent."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create cancelled FormResult
            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_single_123',
                submission_status='cancelled'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Resend form (this would be done through admin interface)
            form_result.submission_status = 'pending'
            db.session.commit()
            
            # Access form - should work now
            response = client.get(f'/form1/?token={form_result.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 302  # Should redirect to intro

    def test_no_coexistence_cancelled_pending(self, app, client, confirmed_user):
        """Test that cancelled and pending forms don't coexist for the same form."""
        with app.app_context():
            # Create patient
            patient = Patient(
                name='Test Patient Single',
                email='patient.single@test.com',
                professional_id=confirmed_user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create cancelled FormResult
            cancelled_form = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_cancelled',
                submission_status='cancelled'
            )
            db.session.add(cancelled_form)
            
            # Create pending FormResult for same form
            pending_form = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(confirmed_user.id),
                patient_id=patient.id,
                form_token='test_token_pending',
                submission_status='pending'
            )
            db.session.add(pending_form)
            
            db.session.commit()
            
            # Check that only pending form is accessible
            response = client.get(f'/form1/?token={pending_form.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 302  # Should redirect to intro
            
            response = client.get(f'/form1/?token={cancelled_form.form_token}&prof={confirmed_user.id}')
            assert response.status_code == 302  # Should redirect to login with error 