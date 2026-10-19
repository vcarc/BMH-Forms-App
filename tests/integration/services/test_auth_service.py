"""
Unit tests for AuthService (focused on logic that can be tested in isolation).
Import AuthService inside fixture (after app is created) to avoid circular import
when collecting tests.
"""

import pytest
from unittest.mock import patch, MagicMock
from app.models import User
from app.extensions import db
from werkzeug.security import generate_password_hash


@pytest.mark.services
class TestAuthService:
    """Test AuthService."""

    @pytest.fixture
    def service(self, app):
        """Lazy import after app is created so AuthService is already loaded via blueprints."""
        from app.services.auth_service import AuthService
        return AuthService()

    def test_create_user_session(self, service, confirmed_user):
        data = service.create_user_session(confirmed_user)
        assert data["user_email"] == confirmed_user.email
        assert data["user_id"] == confirmed_user.id
        assert data["is_cvs_member"] == confirmed_user.is_cvs_member
        assert data["is_admin"] == confirmed_user.is_admin
        assert data["full_name"] == confirmed_user.full_name

    def test_authenticate_user_empty_password(self, service, app_context):
        result = service.authenticate_user("test@example.com", "")
        assert result["success"] is False
        assert result["error_type"] == "validation_error"
        assert "obrigat" in result["error_message"].lower()

    def test_authenticate_user_invalid_email(self, service, app_context):
        result = service.authenticate_user("not-an-email", "password")
        assert result["success"] is False
        assert result["error_type"] == "validation_error"

    def test_authenticate_user_correct_password(self, service, app_context, confirmed_user):
        result = service.authenticate_user(
            confirmed_user.email,
            "ConfirmedPass123!",
        )
        assert result["success"] is True
        assert result["user"] is not None
        assert result["user"].id == confirmed_user.id

    def test_authenticate_user_wrong_password(self, service, app_context, confirmed_user):
        with patch("app.services.auth_service.get_login_attempts_db") as mock_attempts:
            mock_attempts.return_value = {
                "attempts_count": 0,
                "is_in_cooldown": False,
                "remaining_minutes": 0,
                "remaining_seconds": 0,
                "free_attempts": 4,
                "requires_captcha": False,
            }
            with patch("app.services.auth_service.record_login_attempt_db"):
                with patch("app.services.auth_service.check_rate_limit_cooldown", return_value=(False, None, 0, 0)):
                    result = service.authenticate_user(confirmed_user.email, "WrongPassword")
        assert result["success"] is False
        assert result["user"] is None
        assert result["error_type"] == "invalid_credentials"

    def test_get_login_page_context_empty(self, service):
        ctx = service.get_login_page_context()
        assert ctx["prefill_email"] == ""

    def test_register_user_password_mismatch(self, service, app_context):
        with patch("app.services.auth_service.validate_email_format", return_value={"valid": True, "email": "a@b-com.example.test"}):
            with patch("app.services.auth_service.validate_name_format", return_value={"valid": True, "name": "Test"}):
                with patch("app.services.auth_service.validate_password_strength", return_value={"valid": True}):
                    result = service.register_user(
                        "a@b-com.example.test", "Pass123!@#", "DifferentPass123!@#",
                        "Test User", "123.456.789-09", False,
                    )
        assert result["success"] is False
        assert "senhas" in result["error_message"].lower() or "coincidem" in result["error_message"].lower()

    def test_verify_email_invalid_token(self, service, app_context):
        with patch("app.services.auth_service.validate_email_verification_token", return_value=(False, None)):
            result = service.verify_email("bad-token")
        assert result["success"] is False
        assert result["user"] is None
        assert "inválido" in result["error_message"].lower() or "expirado" in result["error_message"].lower()

    def test_verify_email_success(self, service, app_context, unconfirmed_user):
        with patch("app.services.auth_service.validate_email_verification_token") as mock_val:
            mock_val.return_value = (True, unconfirmed_user)
            result = service.verify_email("valid-token")
        assert result["success"] is True
        assert result["user"] is not None