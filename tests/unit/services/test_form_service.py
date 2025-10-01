"""
Unit tests for FormService - the main service layer for form business logic.
Tests the new service-based architecture while maintaining the same coverage as before.
"""

import pytest
from unittest.mock import patch, MagicMock
from flask import session
from app.blueprints.forms.services import FormService
from app.blueprints.forms.session_service import FormSessionService
from app.blueprints.forms.validation import FormValidator
from app.blueprints.forms.responses import ResponseHelper
from app.models import Patient, FormResult, User
from app.extensions import db


class TestFormService:
    """Test FormService business logic methods."""
    
    def test_handle_intro_request_success(self, app, client):
        """Test successful intro request handling via service."""
        with app.test_request_context('/?token=test_token&prof=1'):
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
                professional_id=user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                patient_id=patient.id,
                form_token='test_token',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Mock questions module
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': 1, 'text': 'Test Question'}]
            
            # Test service method
            context = FormService.handle_intro_request('form1', mock_questions)
            
            # Verify it's a context dict, not an error response
            assert isinstance(context, dict)
            assert 'form_name' in context
            assert 'patient_name' in context
            assert context['form_name'] == 'form1'

    def test_handle_intro_request_missing_token(self, app):
        """Test intro request with missing token."""
        with app.test_request_context('/'):
            mock_questions = MagicMock()
            
            # Test service method
            response = FormService.handle_intro_request('form1', mock_questions)
            
            # Should return error response
            assert hasattr(response, 'status_code')
            assert response.status_code == 400

    def test_handle_intro_request_invalid_token(self, app):
        """Test intro request with invalid token."""
        with app.test_request_context('/?token=invalid_token&prof=1'):
            mock_questions = MagicMock()
            
            # Test service method
            response = FormService.handle_intro_request('form1', mock_questions)
            
            # Should return error response
            assert hasattr(response, 'status_code')
            assert response.status_code == 400

    def test_handle_intro_request_professional_self_answer(self, app):
        """Test professional trying to answer their own form."""
        with app.test_request_context('/?token=test_token&prof=1'):
            with client.session_transaction() as sess:
                sess['user_id'] = 1  # Same as prof parameter
            
            mock_questions = MagicMock()
            
            # Test service method
            response = FormService.handle_intro_request('form1', mock_questions)
            
            # Should return unauthorized response
            assert hasattr(response, 'status_code')
            assert response.status_code == 403

    def test_handle_question_request_success(self, app, client):
        """Test successful question request handling."""
        with app.test_request_context('/?token=test_token&prof=1'):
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
                professional_id=user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                patient_id=patient.id,
                form_token='test_token',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Mock questions module
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [
                {'id': 1, 'text': 'Question 1'},
                {'id': 2, 'text': 'Question 2'}
            ]
            
            # Create session
            with client.session_transaction() as sess:
                sess['form_sessions'] = {
                    'form1': {
                        'token': 'test_token',
                        'professional_id': user.id,
                        'patient_id': patient.id,
                        'form_name': 'form1'
                    }
                }
            
            # Test service method
            context = FormService.handle_question_request('form1', 1, mock_questions)
            
            # Verify context
            assert isinstance(context, dict)
            assert 'question' in context
            assert 'question_number' in context
            assert context['question_number'] == 1

    def test_handle_question_request_invalid_question_number(self, app):
        """Test question request with invalid question number."""
        with app.test_request_context('/?token=test_token&prof=1'):
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': 1, 'text': 'Question 1'}]
            
            # Test with question number out of range
            response = FormService.handle_question_request('form1', 5, mock_questions)
            
            # Should return error response
            assert hasattr(response, 'status_code')
            assert response.status_code == 400

    def test_handle_save_answer_request_success(self, app, client):
        """Test successful answer saving."""
        with app.test_request_context('/', method='POST', data={'answer': '3'}):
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
                professional_id=user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                patient_id=patient.id,
                form_token='test_token',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Create session
            with client.session_transaction() as sess:
                sess['form_sessions'] = {
                    'form1': {
                        'token': 'test_token',
                        'professional_id': user.id,
                        'patient_id': patient.id,
                        'form_name': 'form1',
                        'current_question': 1
                    }
                }
            
            # Test service method
            response = FormService.handle_save_answer_request('form1')
            
            # Should return JSON success response
            assert response.status_code == 200
            data = response.get_json()
            assert data['success'] is True

    def test_handle_save_answer_request_missing_answer(self, app, client):
        """Test answer saving with missing answer."""
        with app.test_request_context('/', method='POST'):
            # Create session
            with client.session_transaction() as sess:
                sess['form_sessions'] = {
                    'form1': {
                        'token': 'test_token',
                        'professional_id': 1,
                        'patient_id': 1,
                        'form_name': 'form1',
                        'current_question': 1
                    }
                }
            
            # Test service method
            response = FormService.handle_save_answer_request('form1')
            
            # Should return error response
            assert response.status_code == 400
            data = response.get_json()
            assert data['success'] is False

    def test_handle_complete_form_request_success(self, app, client):
        """Test successful form completion."""
        with app.test_request_context('/', method='POST', headers={'Content-Type': 'application/json'}):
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
                professional_id=user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                patient_id=patient.id,
                form_token='test_token',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Create session
            with client.session_transaction() as sess:
                sess['form_sessions'] = {
                    'form1': {
                        'token': 'test_token',
                        'professional_id': user.id,
                        'patient_id': patient.id,
                        'form_name': 'form1'
                    }
                }
            
            # Add some answers
            from app.blueprints.forms.utils import save_answer_to_database
            for i in range(1, 6):  # Assuming form1 has 5 questions
                save_answer_to_database(
                    user_identifier=patient.email,
                    form_name='form1',
                    question_id=i,
                    answer=i + 2,
                    professional_id=str(user.id),
                    form_token='test_token'
                )
            
            # Mock questions module
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': i, 'text': f'Question {i}'} for i in range(1, 6)]
            
            # Test service method
            response = FormService.handle_complete_form_request('form1', mock_questions)
            
            # Should return JSON success response
            assert response.status_code == 200
            data = response.get_json()
            assert data['success'] is True
            assert 'redirect_url' in data

    def test_handle_complete_form_request_no_answers(self, app, client):
        """Test form completion with no answers."""
        with app.test_request_context('/', method='POST', headers={'Content-Type': 'application/json'}):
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
                professional_id=user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                patient_id=patient.id,
                form_token='test_token',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Create session
            with client.session_transaction() as sess:
                sess['form_sessions'] = {
                    'form1': {
                        'token': 'test_token',
                        'professional_id': user.id,
                        'patient_id': patient.id,
                        'form_name': 'form1'
                    }
                }
            
            # Mock questions module
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': i, 'text': f'Question {i}'} for i in range(1, 6)]
            
            # Test service method
            response = FormService.handle_complete_form_request('form1', mock_questions)
            
            # Should return error response
            assert response.status_code == 400
            data = response.get_json()
            assert data['success'] is False

    def test_handle_completion_page_request_success(self, app, client):
        """Test successful completion page request."""
        with app.test_request_context('/'):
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
                professional_id=user.id
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user.id),
                patient_id=patient.id,
                form_token='test_token',
                submission_status='completed'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Create session
            with client.session_transaction() as sess:
                sess['form_sessions'] = {
                    'form1': {
                        'token': 'test_token',
                        'professional_id': user.id,
                        'patient_id': patient.id,
                        'form_name': 'form1'
                    }
                }
            
            # Mock questions module
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': i, 'text': f'Question {i}'} for i in range(1, 6)]
            
            # Test service method
            context = FormService.handle_completion_page_request('form1', mock_questions)
            
            # Should return context dict
            assert isinstance(context, dict)
            assert 'completion_message' in context
            assert 'patient_name' in context

    def test_error_handling_and_logging(self, app, caplog):
        """Test that service methods handle errors gracefully and log them."""
        with app.test_request_context('/?token=test_token&prof=1'):
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = []
            
            # This should trigger an error path
            response = FormService.handle_intro_request('form1', mock_questions)
            
            # Should return error response
            assert hasattr(response, 'status_code')
            assert response.status_code in [400, 500]
            
            # Check that error was logged
            assert any('SERVICE' in record.message for record in caplog.records)