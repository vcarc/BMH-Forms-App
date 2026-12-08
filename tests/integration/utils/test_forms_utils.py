"""
Test forms utility functions for BMH Forms App
Tests core business logic for form handling, validation, and data management
"""

import pytest
import json
from datetime import datetime, timedelta
from app.models import UserResponse, FormResult, Patient, User
from app.extensions import db
from app.blueprints.forms.utils import (
    save_response,
    validate_answers,
    save_form_result,
    get_form_result,
    delete_form_result,
    get_user_form_results
)


class TestSaveResponse:
    """Test saving form responses to database"""


    def test_save_response_overwrites_existing(self, app_context):
        """Test that new responses overwrite existing ones"""
        # Save initial responses
        initial_answers = {"1": "1", "2": "2"}
        save_response("test@example.com", initial_answers, "form1", "123")

        # Save new responses
        new_answers = {"1": "5", "2": "4", "3": "3"}
        success, error = save_response("test@example.com", new_answers, "form1", "123")

        assert success is True

        # Verify old responses were deleted and new ones saved
        responses = UserResponse.query.filter_by(
            user_identifier="test@example.com",
            form_name="form1"
        ).all()

        assert len(responses) == 3  # Should have 3 new responses, not 5
        assert {str(row.question_id): row.answer for row in responses} == new_answers
        assert all(row.professional_id == '123' for row in responses)

    def test_save_response_database_error(self, app_context, monkeypatch):
        """Test handling of database errors during save"""
        assert save_response('test@example.com', {'1': '2'}, 'form1')[0]
        original = UserResponse.query.one()
        original_id = original.id
        # Fail the replacement commit and verify transaction rollback.
        def mock_commit():
            raise Exception("Database error")

        monkeypatch.setattr(db.session, 'commit', mock_commit)

        answers = {"1": "5"}
        success, error = save_response("test@example.com", answers, "form1")

        assert success is False
        assert "Database error" in error
        db.session.expire_all()
        remaining = UserResponse.query.one()
        assert remaining.id == original_id
        assert remaining.answer == '2'


class TestValidateAnswers:
    """Test form answer validation"""

    def test_validate_answers_complete(self, app_context):
        """Test validation with all questions answered"""
        answers = {"1": "5", "2": "4", "3": "3", "4": "2", "5": "1"}
        is_valid, error = validate_answers({int(key): value for key, value in answers.items()}, 5)

        assert is_valid is True
        assert error == ''

    def test_validate_answers_missing_question(self, app_context):
        """Test validation with missing questions"""
        answers = {"1": "5", "2": "4", "4": "2", "5": "1"}  # Missing question 3
        is_valid, error = validate_answers({int(key): value for key, value in answers.items()}, 5)

        assert is_valid is False
        assert "pergunta 3" in error

    def test_validate_answers_empty(self, app_context):
        """Test validation with no answers"""
        answers = {}
        is_valid, error = validate_answers({int(key): value for key, value in answers.items()}, 3)

        assert is_valid is False
        assert "pergunta 1" in error



class TestSaveFormResult:
    def make_pending(self, professional_id, with_answers=True):
        from app.blueprints.forms.utils import save_answer_to_database
        result = FormResult(user_identifier='result@example.test', form_name='form1',
                            professional_id=str(professional_id), form_token='test-instance',
                            submission_status='pending')
        db.session.add(result)
        db.session.commit()
        if with_answers:
            for question in range(1, 4):
                assert save_answer_to_database(result.user_identifier, 'form1', question, 3,
                                               professional_id=str(professional_id), form_token=result.form_token)
        return result

    def test_save_form_result_success(self, app_context, confirmed_user):
        result = self.make_pending(confirmed_user.id)
        success, result_id, error = save_form_result(result.user_identifier, 'form1',
            str(confirmed_user.id), {'total': 9}, form_token=result.form_token)
        assert success and result_id == result.id and error is None
        db.session.refresh(result)
        assert result.submission_status == 'completed'
        assert json.loads(result.result_data) == {'total': 9}
        assert result.get_form_answers() == {'1': '3', '2': '3', '3': '3'}

    def test_missing_answers_do_not_complete_form(self, app_context, confirmed_user):
        result = self.make_pending(confirmed_user.id, with_answers=False)
        success, result_id, error = save_form_result(result.user_identifier, 'form1',
            str(confirmed_user.id), {'total': 9}, form_token=result.form_token)
        assert not success and result_id is None and error
        assert result.submission_status == 'pending'

    def test_save_targets_specific_form_instance(self, app_context, confirmed_user):
        selected = self.make_pending(confirmed_user.id)
        other = FormResult(user_identifier=selected.user_identifier, form_name='form1',
                           professional_id=str(confirmed_user.id), form_token='another-instance',
                           submission_status='pending')
        db.session.add(other)
        db.session.commit()
        success, _, _ = save_form_result(selected.user_identifier, 'form1',
            str(confirmed_user.id), {'total': 9}, form_token=selected.form_token)
        assert success
        db.session.refresh(other)
        assert other.submission_status == 'pending'

    def test_save_form_result_database_error(self, app_context, confirmed_user, monkeypatch):
        result = self.make_pending(confirmed_user.id)
        def fail_commit():
            raise RuntimeError('Database error')
        monkeypatch.setattr(db.session, 'commit', fail_commit)
        success, result_id, error = save_form_result(result.user_identifier, 'form1',
            str(confirmed_user.id), {'total': 9}, form_token=result.form_token)
        assert not success and result_id is None and error == 'Não foi possível concluir a operação. Tente novamente.'
        db.session.refresh(result)
        assert result.submission_status == 'pending'


class TestGetFormResult:
    """Test retrieving form results"""

    def test_get_form_result_success(self, app_context, sample_form_result):
        """Test successful form result retrieval"""
        success, result, error = get_form_result(sample_form_result.id)

        assert success is True
        assert result is not None
        assert error is None

        # Verify result structure
        assert result['id'] == sample_form_result.id
        assert result['form_name'] == sample_form_result.form_name
        assert result['user_identifier'] == sample_form_result.user_identifier
        assert 'form_data' in result
        assert 'result_data' in result

    def test_get_form_result_not_found(self, app_context):
        """Test retrieving non-existent form result"""
        success, result, error = get_form_result(99999)

        assert success is False
        assert result is None
        assert "não encontrado" in error



class TestDeleteFormResult:
    """Test deleting form results"""

    def test_delete_form_result_success(self, app_context, confirmed_user):
        """Test successful form result deletion"""
        # Create a form result
        result = FormResult(
            user_identifier="delete@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )
        db.session.add(result)
        db.session.commit()
        result_id = result.id

        # Delete the result
        success, deleted_info, error = delete_form_result(result_id, confirmed_user.id)

        assert success is True
        assert error == ''

        # Verify result was deleted
        deleted_result = db.session.get(FormResult, result_id)
        assert deleted_result is None

    def test_delete_form_result_unauthorized(self, app_context, confirmed_user):
        """Test deletion by unauthorized user"""
        # Create a form result for different user
        result = FormResult(
            user_identifier="delete@example.com",
            form_name="form1",
            professional_id="999",  # Different user
            submission_status="completed"
        )
        db.session.add(result)
        db.session.commit()
        result_id = result.id

        # Try to delete with wrong user
        success, deleted_info, error = delete_form_result(result_id, confirmed_user.id)

        assert success is False

        # Verify result still exists (should not be deleted by unauthorized user)
        existing_result = db.session.get(FormResult, result_id)
        assert existing_result is not None

    def test_delete_form_result_batch(self, app_context, confirmed_user):
        """Test batch deletion of multiple form results"""
        # Create multiple form results
        results = []
        for i in range(3):
            result = FormResult(
                user_identifier=f"batch{i}@example.com",
                form_name="form1",
                professional_id=str(confirmed_user.id),
                submission_status="completed"
            )
            db.session.add(result)
            results.append(result)

        db.session.commit()
        result_ids = [r.id for r in results]

        # Delete all results in batch
        success, deleted_info, error = delete_form_result(result_ids[0], confirmed_user.id, form_ids=result_ids)

        assert success is True
        assert error == ''

        # Verify all results were deleted
        for result_id in result_ids:
            deleted_result = db.session.get(FormResult, result_id)
            assert deleted_result is None

    def test_delete_form_result_not_found(self, app_context, confirmed_user):
        """Test deleting non-existent form result"""
        success, deleted_info, error = delete_form_result(99999, confirmed_user.id)

        assert success is False


class TestGetUserFormResults:
    """Test retrieving user form results with filtering"""

    def test_get_user_form_results_as_professional(self, app_context, confirmed_user):
        """Test getting results as a professional (forms sent by user)"""
        # Create form results sent by this professional
        result1 = FormResult(
            user_identifier="patient1@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )
        result2 = FormResult(
            user_identifier="patient2@example.com",
            form_name="form2",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )
        db.session.add_all([result1, result2])
        db.session.commit()

        success, results, error = get_user_form_results(
            str(confirmed_user.id),
            is_professional=True
        )

        assert success is True
        assert len(results) >= 2  # At least our 2 results
        assert error is None

        # Verify results belong to this professional
        our_results = [r for r in results if r['professional_id'] == str(confirmed_user.id)]
        assert len(our_results) >= 2

    def test_get_user_form_results_with_form_filter(self, app_context, confirmed_user):
        """Test getting results filtered by form name"""
        # Create results for different forms
        result1 = FormResult(
            user_identifier="filter@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )
        result2 = FormResult(
            user_identifier="filter@example.com",
            form_name="form2",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )
        db.session.add_all([result1, result2])
        db.session.commit()

        # Get only form1 results
        success, results, error = get_user_form_results(
            str(confirmed_user.id),
            form_name="form1",
            is_professional=True
        )

        assert success is True
        assert error is None

        # Verify only form1 results returned
        form_names = [r['form_name'] for r in results]
        assert form_names == ["form1"]
        assert [row["id"] for row in results] == [result1.id]

    def test_get_user_form_results_as_patient(self, app_context):
        """Test getting results as a patient (forms completed by user)"""
        # Create form results completed by a patient
        result = FormResult(
            user_identifier="patient@example.com",
            form_name="form1",
            professional_id="123",
            submission_status="completed"
        )
        db.session.add(result)
        db.session.commit()

        success, results, error = get_user_form_results(
            "patient@example.com",
            is_professional=False
        )

        assert success is True
        assert len(results) >= 1
        assert error is None

        # Verify results belong to this patient
        patient_results = [r for r in results if r['user_identifier'] == "patient@example.com"]
        assert len(patient_results) >= 1
