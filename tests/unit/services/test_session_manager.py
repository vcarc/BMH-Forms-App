import pytest
from datetime import datetime, timedelta
from app.blueprints.forms.session_service import FormSessionService
from app.models import Patient, FormResult, User
from app.extensions import db
from flask import session


class TestFormSessionService:
    """Test FormSessionService functionality with new architecture"""
    
    def test_create_form_session_success(self, app, client):
        """Test successful form session creation."""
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
            
            # Test session creation using new service
            service = FormSessionService()
            session_data = service.create_session_from_token('test_token_123', 'form1', user.id)
            
            # Test session data
            assert session_data['token'] == 'test_token_123'
            assert session_data['professional_id'] == user.id
            assert session_data['patient_id'] == patient.id
            assert session_data['form_name'] == 'form1'
            assert 'created_at' in session_data
            assert 'last_activity' in session_data
    
    def test_create_form_session_invalid_token(self, app):
        """Test session creation with invalid token."""
        with app.test_request_context():
            service = FormSessionService()
            with pytest.raises(ValueError, match="Invalid token"):
                service.create_session_from_token('invalid_token', 'form1', 1)

    def test_get_form_session_success(self, app, client):
        """Test successful session retrieval."""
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
            service = FormSessionService()
            service.create_session_from_token('test_token_123', 'form1', user.id)
            
            # Test session retrieval
            session_data = service.get_session('form1')
            assert session_data is not None
            assert session_data['token'] == 'test_token_123'
            assert session_data['professional_id'] == user.id
            assert session_data['form_name'] == 'form1'
    
    def test_get_form_session_nonexistent(self, app):
        """Test getting non-existent session"""
        with app.test_request_context():
            service = FormSessionService()
            session_data = service.get_session('nonexistent')
            assert session_data is None
    
    def test_update_form_session(self, app):
        """Test session update."""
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
            service = FormSessionService()
            service.create_session_from_token('test_token_123', 'form1', user.id)
            
            # Update session
            service.update_session('form1', {'current_question': 5})
            
            # Verify update
            session_data = service.get_session('form1')
            assert session_data['current_question'] == 5

    def test_clear_form_session(self, app):
        """Test session clearing."""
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
            service = FormSessionService()
            service.create_session_from_token('test_token_123', 'form1', user.id)
            
            # Clear session
            service.clear_session('form1')
            
            # Verify session is cleared
            session_data = service.get_session('form1')
            assert session_data is None

    def test_is_session_valid(self, app):
        """Test session validation."""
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
            service = FormSessionService()
            service.create_session_from_token('test_token_123', 'form1', user.id)
            
            # Test valid session
            assert service.is_session_valid('form1') is True
            
            # Test invalid session
            assert service.is_session_valid('nonexistent') is False 