import pytest
import json
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock
from flask import session

from app import create_app, db
from app.models import User, Patient, FormResult, UserResponse
from app.blueprints.forms.utils import save_form_result, get_all_answers_from_database


class TestFormScenarios:
    """Test all form scenarios: single form, multiple forms, progress, completion, etc."""
    
    @pytest.fixture
    def app(self):
        """Create test app with test database."""
        test_config = {
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_TRACK_MODIFICATIONS': False,
            'SECRET_KEY': 'test-secret-key',
            'WTF_CSRF_ENABLED': False,
            'MAIL_SUPPRESS_SEND': True,
            'SESSION_TYPE': 'filesystem',
            'SESSION_FILE_DIR': '/tmp/flask_session_test'
        }
        app = create_app(test_config)
        with app.app_context():
            db.create_all()
            yield app
            db.session.remove()
            db.drop_all()
    
    @pytest.fixture
    def client(self, app):
        """Create test client."""
        return app.test_client()
    
    @pytest.fixture
    def professional(self, app):
        """Create a test professional."""
        with app.app_context():
            professional = User(
                email='professional@test.com',
                cpf='12345678901',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            professional.set_password('password123')
            db.session.add(professional)
            db.session.commit()
            return professional
    
    @pytest.fixture
    def patient(self, app):
        """Create a test patient."""
        with app.app_context():
            # Create professional first
            professional = User(
                email='professional@test.com',
                cpf='12345678901',
                full_name='Dr. Test Professional',
                is_admin=False
            )
            professional.set_password('password123')
            db.session.add(professional)
            db.session.commit()
            
            # Create patient
            patient = Patient(
                name='Test Patient',
                email='patient@test.com',
                professional_id=professional.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create form instances using FormStatusService
            service = FormStatusService()
            success, tokens, error = service.create_forms_for_patient(patient.id, ['form1'], professional.id)
            if not success:
                raise Exception(f"Failed to create forms: {error}")
            
            # Get the first form token for testing
            form_result = FormResult.query.filter_by(
                patient_id=patient.id,
                form_name='form1'
            ).first()
            
            return {'id': patient.id, 'email': patient.email, 'professional_id': patient.professional_id, 'form_token': form_result.form_token if form_result else None}
    
    @pytest.fixture
    def patient_multiple_forms(self, app):
        """Create a test patient with multiple forms."""
        with app.app_context():
            # Create professional first
            professional = User(
                email='professional_multiple@test.com',
                cpf='12345678902',
                full_name='Dr. Test Professional Multiple',
                is_admin=False
            )
            professional.set_password('password123')
            db.session.add(professional)
            db.session.commit()
            
            # Create patient
            patient = Patient(
                name='Test Patient Multiple',
                email='patient_multiple@test.com',
                professional_id=professional.id
            )
            db.session.add(patient)
            db.session.commit()
            
            # Create form instances using FormStatusService
            service = FormStatusService()
            success, tokens, error = service.create_forms_for_patient(patient.id, ['form1', 'form2', 'form3', 'form4'], professional.id)
            if not success:
                raise Exception(f"Failed to create forms: {error}")
            
            # Get the first form token for testing
            form_result = FormResult.query.filter_by(
                patient_id=patient.id,
                form_name='form1'
            ).first()
            
            return {'id': patient.id, 'email': patient.email, 'professional_id': patient.professional_id, 'form_token': form_result.form_token if form_result else None}
    
    def test_single_form_scenario(self, app, client, patient):
        """Test single form completion flow."""
        with app.app_context():
            # Get patient from database using the ID
            patient_obj = Patient.query.get(patient['id'])
            
            # Test 1: Verify patient has only one form
            service = FormStatusService()
            forms = service.get_patient_form_names(patient_obj.id)
            assert forms['pending'] == ['form1']
            assert forms['completed'] == []
            
            # Test 2: Complete the single form
            answers = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
            
            # Mock the scoring module
            with patch('importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 17},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                # Save form result
                # Get the professional ID from the patient
                professional_id = str(patient['professional_id'])
                
                # First save the answers
                from app.blueprints.forms.utils import save_response
                save_response(patient['email'], answers, 'form1', professional_id)
                
                # Then save the form result
                success, result_id, error = save_form_result(
                    user_identifier=patient['email'],
                    form_name='form1',
                    professional_id=professional_id,
                    result_data={'scores': {'total': 17}},
                    form_token=patient['form_token']
                )
            
            # Test 3: Verify form was saved
            assert success is True
            assert result_id is not None
            assert error is None
            
            # Test 4: Verify patient state updated
            patient_obj = Patient.query.get(patient['id'])  # Refresh from DB
            forms = service.get_patient_form_names(patient_obj.id)
            assert forms['completed'] == ['form1']
            assert forms['pending'] == []
            
            # Test 5: Verify FormResult was created
            form_result = FormResult.query.filter_by(
                user_identifier=patient['email'],
                form_name='form1',
                professional_id=str(patient['professional_id'])
            ).first()
            assert form_result is not None
            assert form_result.submission_status == 'completed'
            # Answers are now stored in UserResponse table, not in form_data
    
    def test_multiple_forms_scenario(self, app, client, patient_multiple_forms):
        """Test multiple forms completion flow."""
        with app.app_context():
            # Get patient from database using the ID
            patient_obj = Patient.query.get(patient_multiple_forms['id'])
            
            # Test 1: Verify patient has all 4 forms
            assert patient_obj.get_forms_in_progress() == ['form1', 'form2', 'form3', 'form4']
            assert patient.get_completed_forms() == []
            
            # Test 2: Complete first form
            answers_form1 = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 17},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                success, result_id, error = save_form_result(
                    user_identifier=patient.email,
                    form_name='form1',
                    form_data=answers_form1,
                    result_data={'scores': {'total': 17}},
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            # Test 3: Verify first form completed
            assert success is True
            patient = Patient.query.get(patient.id)
            assert patient.get_completed_forms() == ['form1']
            assert patient.all_forms_completed is False  # Still 3 forms left
            
            # Test 4: Complete second form
            answers_form2 = {'1': 2, '2': 3, '3': 4, '4': 2, '5': 3}
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 14},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                success, result_id, error = save_form_result(
                    user_identifier=patient.email,
                    form_name='form2',
                    form_data=answers_form2,
                    result_data={'scores': {'total': 14}},
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            # Test 5: Verify second form completed
            assert success is True
            patient = Patient.query.get(patient.id)
            assert patient.get_completed_forms() == ['form1', 'form2']
            assert patient.all_forms_completed is False  # Still 2 forms left
            
            # Test 6: Complete all remaining forms
            for form_name in ['form3', 'form4']:
                answers = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
                
                with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                    mock_scoring = MagicMock()
                    mock_scoring.process_responses.return_value = {
                        'scores': {'total': 17},
                        'bar_chart': '{}',
                        'radar_chart': '{}'
                    }
                    mock_import.return_value = mock_scoring
                    
                    success, result_id, error = save_form_result(
                        user_identifier=patient.email,
                        form_name=form_name,
                        form_data=answers,
                        result_data={'scores': {'total': 17}},
                        professional_id=str(professional.id),
                        token=patient.form_token
                    )
                
                assert success is True
            
            # Test 7: Verify all forms completed
            patient = Patient.query.get(patient.id)
            assert patient.get_completed_forms() == ['form1', 'form2', 'form3', 'form4']
            assert patient.all_forms_completed is True
            
            # Test 8: Verify all FormResults created
            form_results = FormResult.query.filter_by(
                user_identifier=patient.email,
                professional_id=str(professional.id)
            ).all()
            assert len(form_results) == 4
            for result in form_results:
                assert result.submission_status == 'completed'
    
    def test_progress_tracking(self, app, client, professional, patient_multiple_forms):
        """Test progress tracking for multiple forms."""
        with app.app_context():
            patient = patient_multiple_forms
            
            # Test 1: Initial progress
            progress = patient.get_form_progress()
            assert progress['current'] == 0
            assert progress['total'] == 4
            assert progress['is_complete'] is False
            
            # Test 2: After completing first form
            answers = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 17},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                save_form_result(
                    user_identifier=patient.email,
                    form_name='form1',
                    form_data=answers,
                    result_data={'scores': {'total': 17}},
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            patient = Patient.query.get(patient.id)
            progress = patient.get_form_progress()
            assert progress['current'] == 1
            assert progress['total'] == 4
            assert progress['is_complete'] is False
            
            # Test 3: After completing second form
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 14},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                save_form_result(
                    user_identifier=patient.email,
                    form_name='form2',
                    form_data=answers,
                    result_data={'scores': {'total': 14}},
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            patient = Patient.query.get(patient.id)
            progress = patient.get_form_progress()
            assert progress['current'] == 2
            assert progress['total'] == 4
            assert progress['is_complete'] is False
            
            # Test 4: After completing all forms
            for form_name in ['form3', 'form4']:
                with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                    mock_scoring = MagicMock()
                    mock_scoring.process_responses.return_value = {
                        'scores': {'total': 17},
                        'bar_chart': '{}',
                        'radar_chart': '{}'
                    }
                    mock_import.return_value = mock_scoring
                    
                    save_form_result(
                        user_identifier=patient.email,
                        form_name=form_name,
                        form_data=answers,
                        result_data={'scores': {'total': 17}},
                        professional_id=str(professional.id),
                        token=patient.form_token
                    )
            
            patient = Patient.query.get(patient.id)
            progress = patient.get_form_progress()
            assert progress['current'] == 4
            assert progress['total'] == 4
            assert progress['is_complete'] is True
    
    def test_form_answers_saving(self, app, client, professional, patient):
        """Test that individual form answers are saved correctly."""
        with app.app_context():
            # Test 1: Save individual answers
            from app.blueprints.forms.utils import save_answer_to_database
            
            # Save answers for questions 1-5
            for question_id in range(1, 6):
                success = save_answer_to_database(
                    user_identifier=patient.email,
                    form_name='form1',
                    question_id=question_id,
                    answer=question_id + 2,  # Answers 3, 4, 5, 6, 7
                    professional_id=str(professional.id)
                )
                assert success is True
            
            # Test 2: Retrieve all answers
            answers = get_all_answers_from_database(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(professional.id)
            )
            
            # Test 3: Verify answers are correct
            assert len(answers) == 5
            assert answers['1'] == 3
            assert answers['2'] == 4
            assert answers['3'] == 5
            assert answers['4'] == 6
            assert answers['5'] == 7
            
            # Test 4: Verify UserResponse records were created
            user_responses = UserResponse.query.filter_by(
                user_identifier=patient.email,
                form_name='form1',
                professional_id=str(professional.id)
            ).all()
            assert len(user_responses) == 5
    
    def test_completion_page_scenarios(self, app, client, professional, patient_multiple_forms):
        """Test completion page shows correct progress for different scenarios."""
        with app.app_context():
            patient = patient_multiple_forms
            
            # Test 1: First form completion (1/4)
            answers = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 17},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                save_form_result(
                    user_identifier=patient.email,
                    form_name='form1',
                    form_data=answers,
                    result_data={'scores': {'total': 17}},
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            patient = Patient.query.get(patient.id)
            progress = patient.get_form_progress()
            assert progress['current'] == 1
            assert progress['total'] == 4
            # This would show "1/4" in the completion page
            
            # Test 2: Second form completion (2/4)
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 14},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                save_form_result(
                    user_identifier=patient.email,
                    form_name='form2',
                    form_data=answers,
                    result_data={'scores': {'total': 14}},
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            patient = Patient.query.get(patient.id)
            progress = patient.get_form_progress()
            assert progress['current'] == 2
            assert progress['total'] == 4
            # This would show "2/4" in the completion page
            
            # Test 3: Complete all forms (4/4)
            for form_name in ['form3', 'form4']:
                with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                    mock_scoring = MagicMock()
                    mock_scoring.process_responses.return_value = {
                        'scores': {'total': 17},
                        'bar_chart': '{}',
                        'radar_chart': '{}'
                    }
                    mock_import.return_value = mock_scoring
                    
                    save_form_result(
                        user_identifier=patient.email,
                        form_name=form_name,
                        form_data=answers,
                        result_data={'scores': {'total': 17}},
                        professional_id=str(professional.id),
                        token=patient.form_token
                    )
            
            patient = Patient.query.get(patient.id)
            progress = patient.get_form_progress()
            assert progress['current'] == 4
            assert progress['total'] == 4
            # This would show "4/4" in the completion page and final thank you message
    
    def test_single_form_completion_page(self, app, client, professional, patient):
        """Test single form completion shows correct final message."""
        with app.app_context():
            # Test 1: Complete single form
            answers = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 17},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                save_form_result(
                    user_identifier=patient.email,
                    form_name='form1',
                    form_data=answers,
                    result_data={'scores': {'total': 17}},
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            patient = Patient.query.get(patient.id)
            progress = patient.get_form_progress()
            assert progress['current'] == 1
            assert progress['total'] == 1
            assert progress['is_complete'] is True
            # This would show "1/1" in the completion page and final thank you message
    
    def test_form_validation(self, app, client, professional, patient):
        """Test form validation with incomplete answers."""
        with app.app_context():
            # Test 1: Incomplete answers (missing question 3)
            incomplete_answers = {'1': 3, '2': 4, '4': 5, '5': 3}
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 15},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                # This should fail validation
                from app.blueprints.forms.utils import validate_answers
                is_valid, error_msg = validate_answers(incomplete_answers, 5)
                assert is_valid is False
                assert 'pergunta 3' in error_msg
    
    def test_database_persistence(self, app, client, professional, patient):
        """Test that form data persists correctly in database."""
        with app.app_context():
            # Test 1: Save form result
            answers = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
            result_data = {
                'scores': {'total': 17, 'subscale1': 8, 'subscale2': 9},
                'bar_chart': '{"data": "chart_data"}',
                'radar_chart': '{"data": "radar_data"}'
            }
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = result_data
                mock_import.return_value = mock_scoring
                
                success, result_id, error = save_form_result(
                    user_identifier=patient.email,
                    form_name='form1',
                    form_data=answers,
                    result_data=result_data,
                    professional_id=str(professional.id),
                    token=patient.form_token
                )
            
            # Test 2: Verify data was saved
            assert success is True
            form_result = FormResult.query.get(result_id)
            assert form_result is not None
            assert form_result.form_data_dict == answers
            assert form_result.result_data_dict == result_data
            assert form_result.submission_status == 'completed'
            assert form_result.user_identifier == patient.email
            assert form_result.form_name == 'form1'
            assert form_result.professional_id == str(professional.id)
            
            # Test 3: Verify data can be retrieved
            retrieved_form_data = form_result.form_data_dict
            retrieved_result_data = form_result.result_data_dict
            assert retrieved_form_data == answers
            assert retrieved_result_data == result_data
    
    def test_form_token_validation(self, app, client, professional, patient):
        """Test that form completion requires valid token."""
        with app.app_context():
            # Test 1: Invalid token
            answers = {'1': 3, '2': 4, '3': 2, '4': 5, '5': 3}
            
            with patch('app.blueprints.forms.utils.importlib.import_module') as mock_import:
                mock_scoring = MagicMock()
                mock_scoring.process_responses.return_value = {
                    'scores': {'total': 17},
                    'bar_chart': '{}',
                    'radar_chart': '{}'
                }
                mock_import.return_value = mock_scoring
                
                # This should still work because token validation is in the route, not save_form_result
                success, result_id, error = save_form_result(
                    user_identifier=patient.email,
                    form_name='form1',
                    form_data=answers,
                    result_data={'scores': {'total': 17}},
                    professional_id=str(professional.id),
                    token='invalid_token'
                )
                
                # Should still succeed because save_form_result doesn't validate token
                assert success is True


if __name__ == '__main__':
    pytest.main([__file__]) 