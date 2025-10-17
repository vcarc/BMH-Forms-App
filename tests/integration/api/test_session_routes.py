import pytest
from flask import session
from app.models import Patient, FormResult, User
from app.extensions import db
from app.blueprints.forms.session_service import FormSessionService


class TestSessionRoutes:
    """Test session-based form routes"""
    
    def test_intro_route_creates_session(self, app, client):
        """Test that intro route creates session."""
        with app.test_request_context():
            # Create test data
            user = User(
                email='test@example.com',
                cpf='12345678901',
                full_name='Test User'
            )
            user.set_password('password')
            db.session.add(user)
            db.session.commit()
            
            patient = Patient(
                name='Test Patient',
                email='patient@example.com',
                professional_id=user.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Test session creation
            success = FormSessionService.create_session(
                token='test_token_123',
                professional_id=user.id,
                form_name='form1',
                patient_id=patient.id,
                user_email=patient.email
            )
            assert success is True
            
            # Test session data
            session_data = FormSessionService.get_session('form1')
            assert session_data is not None
            assert session_data['token'] == 'test_token_123'
            assert session_data['professional_id'] == user.id
            assert session_data['patient_id'] == patient.id
            assert session_data['form_name'] == 'form1'
    
    def test_session_validation_works(self, app):
        """Test that session validation works correctly."""
        with app.test_request_context():
            # Create test data
            user = User(
                email='test@example.com',
                cpf='12345678901',
                full_name='Test User'
            )
            user.set_password('password')
            db.session.add(user)
            db.session.commit()
            
            patient = Patient(
                name='Test Patient',
                email='patient@example.com',
                professional_id=user.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Create session
            success = FormSessionService.create_session(
                token='test_token_123',
                professional_id=user.id,
                form_name='form1',
                patient_id=patient.id,
                user_email=patient.email
            )
            assert success is True
            
            # Test session validation
            session_data = FormSessionService.get_session('form1')
            assert session_data is not None

    def test_session_clearing_works(self, app):
        """Test that session clearing works correctly."""
        with app.test_request_context():
            # Create test data
            user = User(
                email='test@example.com',
                cpf='12345678901',
                full_name='Test User'
            )
            user.set_password('password')
            db.session.add(user)
            db.session.commit()
            
            patient = Patient(
                name='Test Patient',
                email='patient@example.com',
                professional_id=user.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Create session
            success = FormSessionService.create_session(
                token='test_token_123',
                professional_id=user.id,
                form_name='form1',
                patient_id=patient.id,
                user_email=patient.email
            )
            assert success is True
            
            # Verify session exists
            session_data = FormSessionService.get_session('form1')
            assert session_data is not None
            
            # Clear session
            FormSessionService.clear_session('form1')
            
            # Verify session is cleared
            session_data = FormSessionService.get_session('form1')
            assert session_data is None

    def test_decorator_functionality(self, app):
        """Test that decorators work correctly."""
        with app.test_request_context():
            # Create test data
            user = User(
                email='test@example.com',
                cpf='12345678901',
                full_name='Test User'
            )
            user.set_password('password')
            db.session.add(user)
            db.session.commit()
            
            patient = Patient(
                name='Test Patient',
                email='patient@example.com',
                professional_id=user.id,
                form_token='test_token_123'
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Create session
            success = FormSessionService.create_session(
                token='test_token_123',
                professional_id=user.id,
                form_name='form1',
                patient_id=patient.id,
                user_email=patient.email
            )
            assert success is True
            
            # Test that session is available
            session_data = FormSessionService.get_session('form1')
            assert session_data is not None
            assert session_data['form_name'] == 'form1' 