"""
Integration tests for SecurityManagementService.
"""

import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from app.services.security_management_service import SecurityManagementService
from app.models import SecurityAttempt, SecuritySettings
from app.extensions import db


class TestSecurityManagementService:
    """Test SecurityManagementService."""

    @pytest.fixture
    def service(self):
        return SecurityManagementService()

    def test_clear_security_attempts_empty_email(self, service):
        success, msg, count = service.clear_security_attempts("")
        assert success is False
        assert "obrigatório" in msg
        assert count == 0

    @pytest.mark.parametrize("attempt_type,remaining", [("login", 1), (None, 0)])
    def test_clear_security_attempts_preserves_unrelated_records(self, service, app_context, attempt_type, remaining):
        email = "blocked@example.test"
        other = "unrelated@example.test"
        db.session.add_all([
            SecurityAttempt(email=email, attempt_type="login", attempt_count=1),
            SecurityAttempt(email=email, attempt_type="forgot_password", attempt_count=1),
            SecurityAttempt(email=other, attempt_type="login", attempt_count=1),
        ])
        db.session.commit()
        success, message, count = service.clear_security_attempts(email, attempt_type=attempt_type)
        assert success is True
        assert count == 2 - remaining
        assert SecurityAttempt.query.filter_by(email=email).count() == remaining
        assert SecurityAttempt.query.filter_by(email=other).count() == 1
        if remaining:
            assert SecurityAttempt.query.filter_by(email=email).one().attempt_type == "forgot_password"

    def test_update_security_setting_success(self, service, app_context, admin_user):
        success, message = service.update_security_setting(
            "recaptcha_enabled", True, "bool", admin_id=admin_user.id)
        assert success is True
        db.session.expire_all()
        assert SecuritySettings.get_setting("recaptcha_enabled") is True
        setting = SecuritySettings.query.filter_by(setting_key="recaptcha_enabled").one()
        assert setting.updated_by == admin_user.id

    def test_update_security_setting_failure(self, service, app_context):
        with patch.object(SecuritySettings, "set_setting", side_effect=RuntimeError("db error")):
            success, msg = service.update_security_setting("key", "v", "string")
        assert success is False
        assert msg == "Não foi possível atualizar a configuração. Tente novamente."

    def test_get_blocked_users_empty(self, service, app_context):
        assert service.get_blocked_users(limit=10) == []

    def test_get_security_statistics_counts_recent_failed_logins(self, service, app_context):
        now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
        db.session.add_all([
            SecurityAttempt(email="recent@example.test", attempt_type="login",
                            attempt_count=1, attempted_at=now, was_successful=False),
            SecurityAttempt(email="success@example.test", attempt_type="login",
                            attempt_count=1, attempted_at=now, was_successful=True),
            SecurityAttempt(email="reset@example.test", attempt_type="forgot_password",
                            attempt_count=1, attempted_at=now, was_successful=False),
            SecurityAttempt(email="old@example.test", attempt_type="login",
                            attempt_count=1, attempted_at=now - timedelta(hours=25), was_successful=False),
        ])
        db.session.commit()
        with patch.object(service.time_service, "get_current_utc", return_value=now), \
                patch.object(service, "get_blocked_users", return_value=[]):
            stats = service.get_security_statistics()
        assert stats == {
            "total_blocked_users": 0,
            "total_security_attempts_24h": 3,
            "failed_logins_24h": 1,
        }

    def test_mask_key_hides_secrets(self, service):
        assert service._mask_key("ab") == "**"
        assert service._mask_key("") == ""

        masked = service._mask_key("abcdefghijk", visible_chars=4)
        assert masked.startswith("abcd")
        assert masked.endswith("hijk")
        assert "..." in masked
