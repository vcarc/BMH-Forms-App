"""
Unit tests for FormValidator - the validation service layer.
Tests form validation logic that was previously tested through routes.
"""

import pytest
from unittest.mock import patch, MagicMock
from flask import session
from app.blueprints.forms.validation import FormValidator
from app.models import Patient, FormResult, User
from app.extensions import db


class TestFormValidator:
    """Test FormValidator business logic methods."""
    
    def test_check_professional_self_answer_true(self, app):
        """Test professional trying to answer their own form."""
        with app.test_request_context():
            with session as sess:
                sess['user_id'] = 1
            
            # Same professional ID
            result = FormValidator.check_professional_self_answer(1, 1)
            assert result is True

    def test_check_professional_self_answer_false(self, app):
        """Test different professional answering form."""
        with app.test_request_context():
            with session as sess:
                sess['user_id'] = 2
            
            # Different professional ID
            result = FormValidator.check_professional_self_answer(1, 2)
            assert result is False

    def test_check_professional_self_answer_no_session(self, app):
        """Test with no user session."""
        with app.test_request_context():
            # No session user_id
            result = FormValidator.check_professional_self_answer(1, None)
            assert result is False

    def test_validate_token_and_get_context_success(self, app):
        """Test successful token validation."""
        with app.app_context():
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
            
            # Test validation
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                'test_token', user.id, 'form1'
            )
            
            assert is_valid is True
            assert error_msg == ""
            assert context is not None
            assert 'patient_id' in context
            assert context['patient_id'] == patient.id

    def test_validate_token_and_get_context_invalid_token(self, app):
        """Test token validation with invalid token."""
        with app.app_context():
            # Test with invalid token
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                'invalid_token', 1, 'form1'
            )
            
            assert is_valid is False
            assert "Link expirado ou inválido" in error_msg
            assert context is None

    def test_validate_token_and_get_context_cancelled_form(self, app):
        """Test token validation with cancelled form."""
        with app.app_context():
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
                submission_status='cancelled'  # Cancelled form
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Test validation
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                'test_token', user.id, 'form1'
            )
            
            assert is_valid is False
            assert "cancelado" in error_msg.lower()
            assert context is None

    def test_validate_token_and_get_context_expired_form(self, app):
        """Test token validation with expired form."""
        with app.app_context():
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
                submission_status='expired'  # Expired form
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Test validation
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                'test_token', user.id, 'form1'
            )
            
            assert is_valid is False
            assert "expirado" in error_msg.lower()
            assert context is None

    def test_validate_token_and_get_context_wrong_professional(self, app):
        """Test token validation with wrong professional."""
        with app.app_context():
            # Create test data
            user1 = User(
                email='test1@example.com',
                cpf='12345678901',
                full_name='Test User 1'
            )
            user1.set_password('password')
            db.session.add(user1)
            
            user2 = User(
                email='test2@example.com',
                cpf='12345678902',
                full_name='Test User 2'
            )
            user2.set_password('password')
            db.session.add(user2)
            db.session.commit()
            
            patient = Patient(
                name='Test Patient',
                email='patient@example.com',
                professional_id=user1.id
            )
            db.session.add(patient)
            db.session.commit()
            
            form_result = FormResult(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(user1.id),  # Belongs to user1
                patient_id=patient.id,
                form_token='test_token',
                submission_status='pending'
            )
            db.session.add(form_result)
            db.session.commit()
            
            # Test validation with user2 (wrong professional)
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                'test_token', user2.id, 'form1'
            )
            
            assert is_valid is False
            assert "não autorizado" in error_msg.lower() or "inválido" in error_msg.lower()
            assert context is None

    def test_validate_question_number_valid(self, app):
        """Test valid question number validation."""
        mock_questions = MagicMock()
        mock_questions.QUESTIONS = [
            {'id': 1, 'text': 'Question 1'},
            {'id': 2, 'text': 'Question 2'},
            {'id': 3, 'text': 'Question 3'}
        ]
        
        # Test valid question numbers
        assert FormValidator.validate_question_number(1, mock_questions) is True
        assert FormValidator.validate_question_number(2, mock_questions) is True
        assert FormValidator.validate_question_number(3, mock_questions) is True

    def test_validate_question_number_invalid(self, app):
        """Test invalid question number validation."""
        mock_questions = MagicMock()
        mock_questions.QUESTIONS = [
            {'id': 1, 'text': 'Question 1'},
            {'id': 2, 'text': 'Question 2'}
        ]
        
        # Test invalid question numbers
        assert FormValidator.validate_question_number(0, mock_questions) is False
        assert FormValidator.validate_question_number(-1, mock_questions) is False
        assert FormValidator.validate_question_number(3, mock_questions) is False
        assert FormValidator.validate_question_number(10, mock_questions) is False

    def test_validate_answer_valid(self, app):
        """Test valid answer validation."""
        # Test valid answers (1-5 scale)
        assert FormValidator.validate_answer('1') is True
        assert FormValidator.validate_answer('3') is True
        assert FormValidator.validate_answer('5') is True
        assert FormValidator.validate_answer(1) is True
        assert FormValidator.validate_answer(3) is True
        assert FormValidator.validate_answer(5) is True

    def test_validate_answer_invalid(self, app):
        """Test invalid answer validation."""
        # Test invalid answers
        assert FormValidator.validate_answer('0') is False
        assert FormValidator.validate_answer('6') is False
        assert FormValidator.validate_answer('abc') is False
        assert FormValidator.validate_answer('') is False
        assert FormValidator.validate_answer(None) is False
        assert FormValidator.validate_answer(0) is False
        assert FormValidator.validate_answer(6) is False
        assert FormValidator.validate_answer(-1) is False

    def test_validate_form_completion_valid(self, app):
        """Test valid form completion validation."""
        with app.app_context():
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
            
            # Add some answers to the database
            from app.blueprints.forms.utils import save_answer_to_database
            for i in range(1, 6):  # 5 answers
                save_answer_to_database(
                    user_identifier=patient.email,
                    form_name='form1',
                    question_id=i,
                    answer=i + 2,
                    professional_id=str(user.id),
                    form_token='test_token'
                )
            
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': i, 'text': f'Question {i}'} for i in range(1, 6)]
            
            # Test completion validation
            is_valid, error_msg = FormValidator.validate_form_completion(
                patient.email, 'form1', str(user.id), mock_questions
            )
            
            assert is_valid is True
            assert error_msg == ""

    def test_validate_form_completion_incomplete(self, app):
        """Test incomplete form validation."""
        with app.app_context():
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
            
            # Add only partial answers
            from app.blueprints.forms.utils import save_answer_to_database
            for i in range(1, 3):  # Only 2 answers out of 5
                save_answer_to_database(
                    user_identifier=patient.email,
                    form_name='form1',
                    question_id=i,
                    answer=i + 2,
                    professional_id=str(user.id),
                    form_token='test_token'
                )
            
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': i, 'text': f'Question {i}'} for i in range(1, 6)]
            
            # Test completion validation
            is_valid, error_msg = FormValidator.validate_form_completion(
                patient.email, 'form1', str(user.id), mock_questions
            )
            
            assert is_valid is False
            assert "incompleto" in error_msg.lower() or "respostas" in error_msg.lower()

    def test_validate_form_completion_no_answers(self, app):
        """Test form completion validation with no answers."""
        with app.app_context():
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
            
            # No answers added
            mock_questions = MagicMock()
            mock_questions.QUESTIONS = [{'id': i, 'text': f'Question {i}'} for i in range(1, 6)]
            
            # Test completion validation
            is_valid, error_msg = FormValidator.validate_form_completion(
                patient.email, 'form1', str(user.id), mock_questions
            )
            
            assert is_valid is False
            assert "respostas" in error_msg.lower() or "incompleto" in error_msg.lower()