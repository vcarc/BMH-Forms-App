"""
Result persistence, identifiers and current/legacy answer recovery.
"""

import pytest
import json
import uuid
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from sqlalchemy.exc import IntegrityError
from app.models import FormResult, Patient, UserResponse
from app.extensions import db


class TestFormResultModel:
    """Test cases for FormResult model."""

    def test_form_result_creation(self, app_context, confirmed_user):
        """Test basic form result creation."""
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
        )

        before = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.add(form_result)
        db.session.commit()
        db.session.expire_all()
        after = datetime.now(timezone.utc).replace(tzinfo=None)
        assert before <= form_result.created_at <= after
        assert form_result.patient_id is None
        assert form_result.last_email_sent is None
        assert form_result.recipient_email is None
        assert form_result.id is not None
        assert form_result.form_name == "form1"
        assert form_result.user_identifier == "test@example.com"
        assert form_result.professional_id == str(confirmed_user.id)
        assert form_result.submission_status == "pending"
        assert form_result.short_id is not None
        assert len(form_result.short_id) == 8
        assert form_result.created_at is not None

    def test_short_id_generation_retries_a_collision(self, app_context, confirmed_user):
        existing = FormResult(form_name='form1', user_identifier=confirmed_user.email,
                              professional_id=str(confirmed_user.id), short_id='deadbeef')
        db.session.add(existing)
        db.session.commit()
        with patch('hashlib.sha256', side_effect=[
            Mock(hexdigest=lambda: 'deadbeef' + '0' * 56),
            Mock(hexdigest=lambda: 'cafebabe' + '0' * 56),
        ]) as digest:
            generated = existing.generate_short_id()
        assert generated == 'cafebabe'
        assert len(generated) == 8 and generated.isalnum()
        assert digest.call_count == 2
        assert FormResult.get_by_short_id('deadbeef').id == existing.id
        assert FormResult.get_by_short_id('missing') is None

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
        assert uuid.UUID(share_id).version == 4
        db.session.commit()
        db.session.expire_all()

        # Test querying by share ID
        found_result = FormResult.query.filter_by(share_id=share_id).first()
        assert found_result == form_result

    def test_form_result_get_form_answers_from_user_response(self, app_context, confirmed_user):
        """Test getting form answers from UserResponse table."""
        # Create form result
        form_result = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            form_token="test-token-123",
            form_data=json.dumps({"1": "1"}),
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

        for overrides in [
            {'form_token': 'another-instance'},
            {'professional_id': str(confirmed_user.id + 1)},
            {'form_name': 'form2'},
            {'user_identifier': 'other@example.test'},
        ]:
            fields = dict(user_identifier='test@example.com', form_name='form1', question_id=1,
                          answer='5', professional_id=str(confirmed_user.id), form_token='test-token-123')
            fields.update(overrides)
            responses.append(UserResponse(**fields))
        db.session.add_all(responses)
        db.session.commit()
        db.session.expire_all()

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
        assert answers == {"1": "1", "2": "2", "3": "3"}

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
        form_result.result_data = str(result_data)
        db.session.commit()
        db.session.expire_all()
        assert form_result.get_form_answers() == {"1": "3", "2": "4"}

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
        sent_at = datetime.now(timezone.utc).replace(tzinfo=None)
        form_result.last_email_sent = sent_at
        db.session.commit()
        db.session.expire_all()
        assert form_result.last_email_sent == sent_at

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

        with pytest.raises(IntegrityError):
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

        with pytest.raises(IntegrityError):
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

        with pytest.raises(IntegrityError):
            db.session.commit()

    def test_form_name_and_respondent_are_required(self, app_context):
        for fields in ({'form_name': 'form1'}, {'user_identifier': 'patient@example.test'}):
            db.session.add(FormResult(**fields))
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()
