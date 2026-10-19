"""
Unit tests for FormResult model.
Tests all FormResult model functionality including form data handling, sharing, and lifecycle.
"""

import pytest
import json
import uuid
from datetime import datetime, timedelta
from app.models import FormResult, User, Patient, UserResponse
from app.extensions import db


class TestFormResultModel:
    """Test cases for FormResult model."""

    def test_form_result_creation(self, app_context, confirmed_user):
        """Test basic form result creation."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        assert form_result.id is not None
        assert form_result.form_name == "form1"
        assert form_result.user_identifier == "test@example.com"
        assert form_result.professional_id == str(confirmed_user.id)
        assert form_result.submission_status == "pending"
        assert form_result.short_id is not None
        assert len(form_result.short_id) == 8
        assert form_result.created_at is not None

    def test_short_id_generation(self, app_context, confirmed_user):
        """Test short ID generation and uniqueness."""
        # Create multiple form results
        form_results = []
        for i in range(5):
            form_result = FormResult(
                form_name="form1",
                user_identifier=f"test{i}@example.com",
                professional_id=str(confirmed_user.id),
                submission_status="pending"
            )
            form_results.append(form_result)
            db.session.add(form_result)

        db.session.commit()

        # Verify all short IDs are unique
        short_ids = [fr.short_id for fr in form_results]
        assert len(set(short_ids)) == 5  # All unique

        # Verify all short IDs are 8 characters
        for short_id in short_ids:
            assert len(short_id) == 8
            assert short_id.isalnum()  # Should be alphanumeric

    def test_form_result_with_patient_relationship(self, app_context, confirmed_user):
        """Test form result with patient relationship."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create form result with patient
        form_result = FormResult(
            form_name="form1",
            user_identifier="patient@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=patient.id,
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        assert form_result.patient_id == patient.id
        assert form_result.patient == patient

    def test_form_result_with_form_token(self, app_context, confirmed_user):
        """Test form result with unique form token."""
        form_token = "unique-form-token-123"

        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            form_token=form_token,
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        assert form_result.form_token == form_token

        # Test querying by form token
        found_result = FormResult.get_by_form_token(form_token)
        assert found_result == form_result

    def test_form_result_sharing_functionality(self, app_context, confirmed_user):
        """Test form result sharing functionality."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Generate share ID
        share_id = form_result.generate_share_id()
        assert share_id is not None
        assert len(share_id) == 36  # UUID length
        assert form_result.share_id == share_id

        # Test querying by share ID
        found_result = FormResult.query.filter_by(share_id=share_id).first()
        assert found_result == form_result

    def test_form_result_status_transitions(self, app_context, confirmed_user):
        """Test form result status transitions."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        # Test status transitions
        assert form_result.submission_status == "pending"

        # Complete the form
        form_result.submission_status = "completed"
        db.session.commit()
        assert form_result.submission_status == "completed"

        # Cancel the form
        form_result.submission_status = "cancelled"
        db.session.commit()
        assert form_result.submission_status == "cancelled"

    def test_form_result_data_storage(self, app_context, confirmed_user):
        """Test form result data storage and retrieval."""
        form_data = {
            "responses": [1, 2, 3, 4, 5],
            "form_name": "form1"
        }

        result_data = {
            "score": 15,
            "category": "Normal",
            "recommendations": ["Continue monitoring"]
        }

        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            form_data=json.dumps(form_data),
            result_data=json.dumps(result_data),
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Test data retrieval
        assert form_result.form_data == json.dumps(form_data)
        assert form_result.result_data == json.dumps(result_data)

    def test_form_result_get_form_answers_from_user_response(self, app_context, confirmed_user):
        """Test getting form answers from UserResponse table."""
        # Create form result
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            form_token="test-token-123",
            submission_status="completed"
        )
        db.session.add(form_result)
        db.session.commit()

        # Create user responses
        responses = [
            UserResponse(
                user_identifier="test@example.com",
                form_name="form1",
                question_id=1,
                answer="3",
                professional_id=str(confirmed_user.id),
                form_token="test-token-123"
            ),
            UserResponse(
                user_identifier="test@example.com",
                form_name="form1",
                question_id=2,
                answer="4",
                professional_id=str(confirmed_user.id),
                form_token="test-token-123"
            )
        ]

        for response in responses:
            db.session.add(response)
        db.session.commit()

        # Test getting answers
        answers = form_result.get_form_answers()
        assert answers == {"1": "3", "2": "4"}

    def test_form_result_get_form_answers_fallback_json(self, app_context, confirmed_user):
        """Test getting form answers from JSON fallback."""
        form_data = {"1": "3", "2": "4", "3": "5"}

        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            form_data=json.dumps(form_data),
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Test getting answers from JSON
        answers = form_result.get_form_answers()
        assert answers == form_data

    def test_form_result_get_form_answers_invalid_json_form_data_returns_empty(self, app_context, confirmed_user):
        """Test get_form_answers when form_data is invalid JSON returns empty dict."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            form_data="not valid json {{{",
            submission_status="completed"
        )
        db.session.add(form_result)
        db.session.commit()
        answers = form_result.get_form_answers()
        assert answers == {}

    def test_form_result_get_form_answers_result_data_answers_key(self, app_context, confirmed_user):
        """Test get_form_answers when result_data has 'answers' key (legacy format)."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            result_data=json.dumps({"answers": {"1": "5", "2": "4"}, "score": 10}),
            submission_status="completed"
        )
        db.session.add(form_result)
        db.session.commit()
        answers = form_result.get_form_answers()
        assert answers == {"1": "5", "2": "4"}

    def test_form_result_get_form_answers_result_data_form1_subscale_scores(self, app_context, confirmed_user):
        """Test get_form_answers when result_data has form1 scores.subscale_scores (reconstruct path)."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            result_data=json.dumps({
                "scores": {
                    "subscale_scores": {
                        "precontemplation": [1, 2],
                        "contemplation": [3],
                    }
                }
            }),
            submission_status="completed"
        )
        db.session.add(form_result)
        db.session.commit()
        answers = form_result.get_form_answers()
        assert "1" in answers
        assert answers["1"] == "1"
        assert answers["2"] == "2"
        assert answers["3"] == "3"

    def test_form_result_get_form_answers_no_data_returns_empty_dict(self, app_context, confirmed_user):
        """Test get_form_answers when no UserResponse, no form_data, no result_data returns {}."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )
        db.session.add(form_result)
        db.session.commit()
        answers = form_result.get_form_answers()
        assert answers == {}

    def test_form_result_get_form_answers_invalid_result_data_returns_empty(self, app_context, confirmed_user):
        """Test get_form_answers when result_data is neither valid JSON nor ast.literal_eval."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            result_data="not valid json or dict",
            submission_status="completed"
        )
        db.session.add(form_result)
        db.session.commit()
        answers = form_result.get_form_answers()
        assert answers == {}

    def test_form_result_get_form_answers_from_result_data(self, app_context, confirmed_user):
        """Test getting form answers from result_data field."""
        result_data = {
            "form_data": {"1": "3", "2": "4"},
            "score": 15
        }

        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            result_data=json.dumps(result_data),
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Test getting answers from result_data
        answers = form_result.get_form_answers()
        assert answers == {"1": "3", "2": "4"}

    def test_form_result_get_result_summary(self, app_context, confirmed_user):
        """Test getting result summary."""
        result_data = "Score: 15, Category: Normal"

        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            result_data=result_data,
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Test getting result summary
        summary = form_result.get_result_summary()
        assert summary == result_data

        # Test with no result data
        form_result.result_data = None
        summary = form_result.get_result_summary()
        assert summary is None

    def test_form_result_reconstruct_form1_answers(self, app_context, confirmed_user):
        """Test reconstructing form1 answers from subscale scores."""
        subscale_scores = {
            "subscale1": [1, 2, 3],
            "subscale2": [4, 5, 6]
        }

        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )

        # Test reconstruction
        answers = form_result._reconstruct_form1_answers(subscale_scores)
        expected = {"1": "1", "2": "2", "3": "3", "4": "4", "5": "5", "6": "6"}
        assert answers == expected

    def test_form_result_query_methods(self, app_context, confirmed_user):
        """Test form result query methods."""
        # Create test form results
        form_result1 = FormResult(
            form_name="form1",
            user_identifier="user1@example.com",
            professional_id=str(confirmed_user.id),
            short_id="abc12345",
            submission_status="completed"
        )

        form_result2 = FormResult(
            form_name="form2",
            user_identifier="user2@example.com",
            professional_id=str(confirmed_user.id),
            short_id="def67890",
            submission_status="pending"
        )

        db.session.add_all([form_result1, form_result2])
        db.session.commit()

        # Test querying by short_id
        found_result = FormResult.get_by_short_id("abc12345")
        assert found_result == form_result1

        # Test querying by form_name
        form1_results = FormResult.query.filter_by(form_name="form1").all()
        assert len(form1_results) == 1
        assert form1_results[0] == form_result1

        # Test querying by submission_status
        completed_results = FormResult.query.filter_by(submission_status="completed").all()
        assert len(completed_results) == 1
        assert completed_results[0] == form_result1

        pending_results = FormResult.query.filter_by(submission_status="pending").all()
        assert len(pending_results) == 1
        assert pending_results[0] == form_result2

    def test_form_result_email_logging(self, app_context, confirmed_user):
        """Test form result email logging functionality."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Test email log relationship
        assert hasattr(form_result, 'email_logs')
        assert form_result.email_logs is not None

    def test_form_result_created_at_timestamp(self, app_context, confirmed_user):
        """Test that created_at is automatically set."""
        before_creation = datetime.utcnow()

        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        after_creation = datetime.utcnow()

        assert form_result.created_at is not None
        assert before_creation <= form_result.created_at <= after_creation

    def test_form_result_last_email_sent(self, app_context, confirmed_user):
        """Test last_email_sent field functionality."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        # Initially should be None
        assert form_result.last_email_sent is None

        # Set last email sent
        now = datetime.utcnow()
        form_result.last_email_sent = now
        db.session.commit()

        assert form_result.last_email_sent == now

    def test_form_result_recipient_email(self, app_context, confirmed_user):
        """Test recipient_email field functionality."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            recipient_email="recipient@example.com",
            submission_status="completed"
        )

        db.session.add(form_result)
        db.session.commit()

        assert form_result.recipient_email == "recipient@example.com"

    def test_form_result_repr(self, app_context, confirmed_user):
        """Test form result string representation."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        expected_repr = f"<FormResult {form_result.id}: form1 for test@example.com>"
        assert repr(form_result) == expected_repr

    def test_form_result_deletion(self, app_context, confirmed_user):
        """Test form result deletion."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        form_result_id = form_result.id
        assert form_result_id is not None

        # Delete form result
        db.session.delete(form_result)
        db.session.commit()

        # Verify form result is deleted
        deleted_result = db.session.get(FormResult, form_result_id)
        assert deleted_result is None

    def test_form_result_update(self, app_context, confirmed_user):
        """Test form result update operations."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending"
        )

        db.session.add(form_result)
        db.session.commit()

        # Update form result
        form_result.submission_status = "completed"
        form_result.result_data = json.dumps({"score": 15})
        form_result.recipient_email = "updated@example.com"

        db.session.commit()

        # Verify updates
        assert form_result.submission_status == "completed"
        assert form_result.result_data == json.dumps({"score": 15})
        assert form_result.recipient_email == "updated@example.com"

    def test_form_result_unique_constraints(self, app_context, confirmed_user):
        """Test unique constraints on form result fields."""
        # Create first form result
        form_result1 = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            short_id="unique123",
            form_token="unique-token-123",
            share_id=str(uuid.uuid4()),
            submission_status="pending"
        )

        db.session.add(form_result1)
        db.session.commit()

        # Try to create form result with same short_id
        form_result2 = FormResult(
            form_name="form2",
            user_identifier="test2@example.com",
            professional_id=str(confirmed_user.id),
            short_id="unique123",  # Same short_id
            submission_status="pending"
        )

        db.session.add(form_result2)

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()

        db.session.rollback()

        # Try to create form result with same form_token
        form_result3 = FormResult(
            form_name="form3",
            user_identifier="test3@example.com",
            professional_id=str(confirmed_user.id),
            form_token="unique-token-123",  # Same form_token
            submission_status="pending"
        )

        db.session.add(form_result3)

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()

        db.session.rollback()

        # Try to create form result with same share_id
        form_result4 = FormResult(
            form_name="form4",
            user_identifier="test4@example.com",
            professional_id=str(confirmed_user.id),
            share_id=form_result1.share_id,  # Same share_id
            submission_status="pending"
        )

        db.session.add(form_result4)

        with pytest.raises(Exception):  # Should raise integrity error
            db.session.commit()
