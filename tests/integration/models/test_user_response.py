"""
Unit tests for UserResponse model.
"""

import pytest
from app.models import UserResponse
from app.extensions import db


@pytest.mark.models
class TestUserResponse:
    """Test UserResponse model."""

    def test_user_response_creation(self, app_context):
        resp = UserResponse(
            user_identifier="user@example.com",
            form_name="form1",
            question_id=1,
            answer="3",
            professional_id="1",
        )
        db.session.add(resp)
        db.session.commit()
        assert resp.id is not None
        assert resp.user_identifier == "user@example.com"
        assert resp.form_name == "form1"
        assert resp.question_id == 1
        assert resp.answer == "3"
        assert resp.professional_id == "1"
        assert resp.form_token is None

    def test_user_response_with_form_token(self, app_context):
        resp = UserResponse(
            user_identifier="u@x-com.example.test",
            form_name="form2",
            question_id=2,
            answer="2",
            form_token="token-abc",
        )
        db.session.add(resp)
        db.session.commit()
        assert resp.form_token == "token-abc"

    def test_repr(self, app_context):
        resp = UserResponse(
            user_identifier="u@x-com.example.test",
            form_name="form1",
            question_id=1,
            answer="1",
        )
        db.session.add(resp)
        db.session.commit()
        r = repr(resp)
        assert "u@x-com.example.test" in r
        assert "form1" in r
        assert "1" in r

    def test_user_response_required_fields(self, app_context):
        """Test that missing required fields raise on commit."""
        resp = UserResponse(
            user_identifier="u@x-com.example.test",
            form_name="form1",
            question_id=1,
            # answer missing
        )
        db.session.add(resp)
        with pytest.raises(Exception):
            db.session.commit()
        db.session.rollback()