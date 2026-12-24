"""
Integration tests for AuthService (focused on logic that can be tested in isolation).
"""

import subprocess
import sys

import pytest
from unittest.mock import patch
from app.models import User
from app.extensions import db
from app.services.auth_service import AuthService


@pytest.mark.parametrize("module", ["auth_service", "auth_helpers"])
def test_the_auth_services_load_before_any_blueprint(module):
    """In a new process, because here another test may already have loaded the blueprints."""
    code = f"import sys, app.services.{module}; sys.exit(any(name.startswith('app.blueprints') for name in sys.modules))"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


class TestAuthService:
    """Test AuthService."""

    @pytest.fixture
    def service(self, app):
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
        from app.services.auth_helpers import get_login_attempts_db

        result = service.authenticate_user(confirmed_user.email, "WrongPassword")
        assert result["success"] is False
        assert result["user"] is None
        assert result["error_type"] == "invalid_credentials"
        assert get_login_attempts_db(confirmed_user.email)["attempts_count"] == 1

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
        db.session.expire_all()
        assert db.session.get(User, unconfirmed_user.id).is_confirmed is True
