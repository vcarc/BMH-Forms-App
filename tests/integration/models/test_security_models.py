"""
Unit tests for SecurityAttempt and SecuritySettings models.
"""

import pytest
from datetime import datetime, timezone
from app.models import SecurityAttempt, SecuritySettings
from app.extensions import db


@pytest.mark.models
class TestSecurityAttempt:
    """Test SecurityAttempt model."""

    def test_security_attempt_creation(self, app_context):
        attempt = SecurityAttempt(
            email="user@example.com",
            attempt_type="login",
            attempt_count=1,
            was_successful=False,
        )
        db.session.add(attempt)
        db.session.commit()
        assert attempt.id is not None
        assert attempt.email == "user@example.com"
        assert attempt.attempt_type == "login"
        assert attempt.attempt_count == 1
        assert attempt.attempted_at is not None

    def test_cleanup_old_attempts_returns_int(self, app_context):
        n = SecurityAttempt.cleanup_old_attempts(hours_to_keep=1)
        assert isinstance(n, int)
        assert n >= 0

    def test_repr(self, app_context):
        attempt = SecurityAttempt(
            email="a@b-com.example.test",
            attempt_type="forgot_password",
            attempt_count=2,
        )
        db.session.add(attempt)
        db.session.commit()
        r = repr(attempt)
        assert "a@b-com.example.test" in r
        assert "forgot_password" in r


@pytest.mark.models
class TestSecuritySettings:
    """Test SecuritySettings model."""

    def test_get_setting_missing_returns_default(self, app_context):
        val = SecuritySettings.get_setting("nonexistent_key", default="default")
        assert val == "default"

    def test_set_setting_and_get_string(self, app_context):
        SecuritySettings.set_setting("test_key_str", "hello", "string")
        val = SecuritySettings.get_setting("test_key_str", default=None)
        assert val == "hello"

    def test_set_setting_and_get_bool(self, app_context):
        SecuritySettings.set_setting("test_key_bool", True, "bool")
        val = SecuritySettings.get_setting("test_key_bool", default=None)
        assert val is True

    def test_set_setting_and_get_int(self, app_context):
        SecuritySettings.set_setting("test_key_int", 42, "int")
        val = SecuritySettings.get_setting("test_key_int", default=None)
        assert val == 42

    def test_set_setting_and_get_float(self, app_context):
        SecuritySettings.set_setting("test_key_float", 0.5, "float")
        val = SecuritySettings.get_setting("test_key_float", default=None)
        assert val == 0.5

    def test_set_setting_and_get_json(self, app_context):
        SecuritySettings.set_setting("test_key_json", {"a": 1, "b": 2}, "json")
        val = SecuritySettings.get_setting("test_key_json", default=None)
        assert val == {"a": 1, "b": 2}

    def test_repr(self, app_context):
        SecuritySettings.set_setting("repr_key", "v", "string")
        setting = SecuritySettings.query.filter_by(setting_key="repr_key").first()
        assert setting is not None
        assert "repr_key" in repr(setting)