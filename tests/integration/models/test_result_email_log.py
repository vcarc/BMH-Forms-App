"""
Unit tests for ResultEmailLog model.
"""

import pytest
from app.models import ResultEmailLog, FormResult, User
from app.extensions import db


@pytest.mark.models
class TestResultEmailLog:
    """Test ResultEmailLog model."""

    def test_result_email_log_creation(self, app_context, confirmed_user, sample_form_result):
        log = ResultEmailLog(
            result_id=sample_form_result.id,
            email="recipient@example.com",
            professional_id=str(confirmed_user.id),
        )
        db.session.add(log)
        db.session.commit()
        assert log.id is not None
        assert log.result_id == sample_form_result.id
        assert log.email == "recipient@example.com"
        assert log.sent_at is not None
        assert log.professional_id == str(confirmed_user.id)

    def test_repr(self, app_context, sample_form_result):
        log = ResultEmailLog(
            result_id=sample_form_result.id,
            email="r@x-com.example.test",
            professional_id="1",
        )
        db.session.add(log)
        db.session.commit()
        r = repr(log)
        assert str(log.id) in r
        assert str(log.result_id) in r
        assert "r@x-com.example.test" in r

    def test_form_result_email_logs_relationship(self, app_context, confirmed_user, sample_form_result):
        """Test that FormResult.email_logs backref includes logs for this result."""
        log = ResultEmailLog(
            result_id=sample_form_result.id,
            email="rel@example.com",
            professional_id=str(confirmed_user.id),
        )
        db.session.add(log)
        db.session.commit()
        sample_form_result = db.session.get(FormResult, sample_form_result.id)
        assert sample_form_result is not None
        assert len(sample_form_result.email_logs) >= 1
        assert any(l.email == "rel@example.com" for l in sample_form_result.email_logs)