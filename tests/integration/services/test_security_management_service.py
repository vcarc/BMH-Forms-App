"""
Unit tests for SecurityManagementService.
"""

import pytest
from unittest.mock import patch, MagicMock
from datetime import datetime, timezone
from app.services.security_management_service import SecurityManagementService
from app.models import User, SecurityAttempt, SecuritySettings
from app.extensions import db


@pytest.mark.services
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

    def test_clear_security_attempts_by_type(self, service, app_context):
        SecurityAttempt.query.delete()
        db.session.commit()
        db.session.add(SecurityAttempt(
            email="u@x-com.example.test", attempt_type="login", attempt_count=1
        ))
        db.session.commit()
        success, msg, count = service.clear_security_attempts("u@x-com.example.test", attempt_type="login")
        assert success is True
        assert count >= 1
        assert SecurityAttempt.query.filter_by(email="u@x-com.example.test").count() == 0

    def test_clear_security_attempts_all_types(self, service, app_context):
        SecurityAttempt.query.delete()
        db.session.commit()
        db.session.add(SecurityAttempt(
            email="u2@x-com.example.test", attempt_type="login", attempt_count=1
        ))
        db.session.commit()
        success, msg, count = service.clear_security_attempts("u2@x-com.example.test", attempt_type=None)
        assert success is True
        assert SecurityAttempt.query.filter_by(email="u2@x-com.example.test").count() == 0

    def test_update_security_setting_success(self, service, app_context):
        with patch.object(SecuritySettings, "set_setting") as mock_set:
            mock_set.return_value = MagicMock()
            success, msg = service.update_security_setting("recaptcha_enabled", True, "bool", admin_id=1)
        assert success is True
        assert "sucesso" in msg.lower() or "atualizada" in msg.lower()

    def test_update_security_setting_failure(self, service, app_context):
        with patch.object(SecuritySettings, "set_setting", side_effect=RuntimeError("db error")):
            success, msg = service.update_security_setting("key", "v", "string")
        assert success is False
        assert "Erro" in msg or "erro" in msg

    def test_get_blocked_users_empty(self, service, app_context):
        with patch("app.services.security_management_service.get_rate_limit_config", return_value={"free_attempts": 4, "delay_schedule": {}}):
            with patch("app.services.security_management_service.get_db_attempts", return_value={"is_in_cooldown": False}):
                with patch.object(db.session.query(SecurityAttempt.email), "filter_by") as mock_filter:
                    mock_distinct = MagicMock()
                    mock_distinct.all.return_value = []
                    mock_filter.return_value.distinct.return_value = mock_distinct
                    result = service.get_blocked_users(limit=10)
        assert result == []

    def test_get_security_statistics(self, service, app_context):
        with patch.object(service, "get_blocked_users", return_value=[]):
            stats = service.get_security_statistics()
        assert "total_blocked_users" in stats
        assert "total_security_attempts_24h" in stats
        assert "failed_logins_24h" in stats
        assert isinstance(stats["total_blocked_users"], int)

    def test_mask_key_short(self, service):
        assert service._mask_key("ab") == "**"
        assert service._mask_key("") == ""

    def test_mask_key_long(self, service):
        masked = service._mask_key("abcdefghijk", visible_chars=4)
        assert masked.startswith("abcd")
        assert masked.endswith("ijk")
        assert "..." in masked