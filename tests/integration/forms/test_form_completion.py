"""
Test form completion endpoint integration functionality.
Tests the /complete endpoint validation, error handling, and integration components.
"""

import pytest
from datetime import datetime
from flask import url_for, session
from app import db
from app.models import Patient, FormResult, UserResponse, User
from app.services.form_status_service import FormStatusService


class TestFormCompletionEndpoint:
    """Test form completion endpoint integration functionality."""

    def test_completion_endpoint_missing_token(self, app, client, app_context):
        """Test that completion endpoint returns error for missing token."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test-com.example.test',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Test completion without token
            response = client.post(
                url_for('form1.complete_form', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # App returns 400 with Portuguese message for invalid/missing params
            assert response.status_code == 400
            data = response.get_json() or {}
            assert data.get('success') is False
            msg = data.get('flash_message', data.get('error', '')) or ''
            assert 'expirado' in msg.lower() or 'inválido' in msg.lower() or 'token' in msg.lower()

    def test_completion_endpoint_missing_professional_id(self, app, client, app_context):
        """Test that completion endpoint returns error for missing professional ID."""
        with app.app_context():
            response = client.post(
                url_for('form1.complete_form', token='test_token_123'),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )
            assert response.status_code == 400
            data = response.get_json() or {}
            assert data.get('success') is False
            msg = data.get('flash_message', data.get('error', '')) or ''
            assert 'expirado' in msg.lower() or 'inválido' in msg.lower() or 'token' in msg.lower()

    def test_completion_endpoint_invalid_token(self, app, client, app_context):
        """Test that completion endpoint returns error for invalid token."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test-com.example.test',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Test completion with invalid token
            response = client.post(
                url_for('form1.complete_form', token='invalid_token', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON error response
            assert response.status_code == 400
            assert response.headers['Content-Type'] == 'application/json'

            data = response.get_json()
            assert data['success'] is False
            assert 'Link expirado ou inválido' in data['flash_message']

    def test_completion_endpoint_no_session(self, app, client, app_context):
        """Test that completion endpoint returns error when no session exists."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test-com.example.test',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient and form result
            patient = Patient(
                name='Test Patient',
                email='test_patient@test-com.example.test',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='pending',
                patient_id=patient.id
            )
            db.session.add(form_result)
            db.session.commit()

            # Test completion without session
            response = client.post(
                url_for('form1.complete_form', token='test_token_123', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON error response
            assert response.status_code == 500
            assert response.headers['Content-Type'] == 'application/json'

            data = response.get_json()
            assert data['success'] is False
            assert 'Sessão não encontrada' in data['flash_message']

    def test_completion_endpoint_invalid_session_token(self, app, client, app_context):
        """Test that completion endpoint validates session token correctly."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test-com.example.test',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient and form result
            patient = Patient(
                name='Test Patient',
                email='test_patient@test-com.example.test',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='pending',
                patient_id=patient.id
            )
            db.session.add(form_result)
            db.session.commit()

            # Create session with different token
            from app.blueprints.forms.session_service import FormSessionService
            FormSessionService.create_session(
                token='different_token',  # Different from form token
                professional_id=professional.id,
                form_name='form1',
                patient_id=patient.id,
                user_email=patient.email
            )

            # Test completion with mismatched session token
            response = client.post(
                url_for('form1.complete_form', token='test_token_123', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # Should return JSON error response
            assert response.status_code == 500
            assert response.headers['Content-Type'] == 'application/json'

            data = response.get_json()
            assert data['success'] is False
            assert 'Sessão não encontrada' in data['flash_message']

    def test_completion_endpoint_professional_self_answer(self, app, client, app_context):
        """Test that completion endpoint prevents professional self-answering."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test-com.example.test',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient and form result
            patient = Patient(
                name='Test Patient',
                email='test_patient@test-com.example.test',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='pending',
                patient_id=patient.id
            )
            db.session.add(form_result)
            db.session.commit()

            # Create session
            from app.blueprints.forms.session_service import FormSessionService
            FormSessionService.create_session(
                token='test_token_123',
                professional_id=professional.id,
                form_name='form1',
                patient_id=patient.id,
                user_email=patient.email
            )

            # Simulate professional logged in session
            with client.session_transaction() as sess:
                sess['user_id'] = professional.id

            # Test completion with professional trying to answer their own form
            response = client.post(
                url_for('form1.complete_form', token='test_token_123', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            # App returns 403 with Portuguese message
            assert response.status_code == 403
            data = response.get_json() or {}
            assert data.get('success') is False
            msg = data.get('flash_message', '')
            assert 'não pode' in msg.lower() or 'você mesmo' in msg.lower() or 'enviou' in msg.lower()

    def test_completion_endpoint_already_completed_form(self, app, client, app_context):
        """Test that completion endpoint handles already completed forms."""
        with app.app_context():
            # Create professional
            professional = User(
                email='test_prof@test-com.example.test',
                cpf='11111111111',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            db.session.add(professional)
            db.session.commit()

            # Create patient and form result (already completed)
            patient = Patient(
                name='Test Patient',
                email='test_patient@test-com.example.test',
                professional_id=professional.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()

            form_result = FormResult(
                form_name='form1',
                user_identifier=patient.email,
                professional_id=str(professional.id),
                form_token='test_token_123',
                submission_status='completed',  # Already completed
                patient_id=patient.id
            )
            db.session.add(form_result)
            db.session.commit()

            # Create session
            from app.blueprints.forms.session_service import FormSessionService
            FormSessionService.create_session(
                token='test_token_123',
                professional_id=professional.id,
                form_name='form1',
                patient_id=patient.id,
                user_email=patient.email
            )

            # Test completion of already completed form
            response = client.post(
                url_for('form1.complete_form', token='test_token_123', prof=professional.id),
                headers={'Content-Type': 'application/json'},
                follow_redirects=False
            )

            assert response.status_code == 200
            data = response.get_json()
            assert data['success'] is True
            assert data['redirect_url']
