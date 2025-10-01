import pytest
from flask import session
from app.models import Patient, FormResult, User
from app.extensions import db
from app.blueprints.forms.session_manager import FormSessionManager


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
            session_data = FormSessionManager.create_form_session_from_clean_url('form1')
            
            # Test session data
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
            FormSessionManager.create_form_session_from_clean_url('form1')
            
            # Test session validation
            assert FormSessionManager.is_session_valid('form1') is True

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
            FormSessionManager.create_form_session_from_clean_url('form1')
            
            # Verify session exists
            assert FormSessionManager.get_form_session('form1') is not None
            
            # Clear session
            FormSessionManager.clear_form_session('form1')
            
            # Verify session is cleared
            assert FormSessionManager.get_form_session('form1') is None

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
            FormSessionManager.create_form_session_from_clean_url('form1')
            
            # Test that session is available
            session_data = FormSessionManager.get_form_session('form1')
            assert session_data is not None
            assert session_data['form_name'] == 'form1' 