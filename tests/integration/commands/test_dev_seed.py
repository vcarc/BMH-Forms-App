"""Local fixtures are repeatable and cannot be loaded into production."""

from unittest.mock import patch

from click.testing import CliRunner
import pytest

from app.dev_seed import (
    ADMIN_CPF,
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    REGISTRATION_CPF,
    seed_dev_command,
)
from app.extensions import db
from app.models import CVSMember, User
from app.services.auth_helpers import is_recaptcha_configured, verify_recaptcha


def test_seed_creates_usable_fixtures_and_preserves_existing_password(
    app_context, monkeypatch
):
    monkeypatch.setitem(app_context.config, "APP_ENV", "development")
    runner = CliRunner()
    result = runner.invoke(seed_dev_command)
    assert result.exit_code == 0, result.output
    admin = User.query.filter_by(email=ADMIN_EMAIL).one()
    assert admin.cpf == ADMIN_CPF
    assert admin.is_admin and admin.is_confirmed and admin.is_cvs_member
    assert admin.check_password(ADMIN_PASSWORD)
    assert CVSMember.query.filter_by(cpf=REGISTRATION_CPF).one()
    admin.set_password("ChangedLocalPass123!")
    db.session.commit()
    result = runner.invoke(seed_dev_command)
    assert result.exit_code == 0, result.output
    assert User.query.count() == 1
    assert CVSMember.query.count() == 1
    assert admin.check_password("ChangedLocalPass123!")


@pytest.mark.parametrize("environment", ["production", "testing"])
def test_seed_refuses_non_development_before_querying(
    app_context, monkeypatch, environment
):
    monkeypatch.setitem(app_context.config, "APP_ENV", environment)
    with patch("app.dev_seed.User") as users, patch("app.dev_seed.CVSMember") as members:
        result = CliRunner().invoke(seed_dev_command)
        assert users.mock_calls == []
        assert members.mock_calls == []
    assert result.exit_code != 0
    assert "only in development" in result.output
    assert User.query.count() == 0
    assert CVSMember.query.count() == 0


def test_seed_refuses_reserved_email_collision_without_changing_user(
    app_context, monkeypatch
):
    monkeypatch.setitem(app_context.config, "APP_ENV", "development")
    user = User(
        email=ADMIN_EMAIL,
        cpf="111.444.777-35",
        full_name="Existing User",
        is_admin=False,
    )
    user.set_password("ExistingPass123!")
    db.session.add(user)
    db.session.commit()
    result = CliRunner().invoke(seed_dev_command)
    assert result.exit_code != 0
    assert User.query.one().check_password("ExistingPass123!")
    assert not User.query.one().is_admin
    assert CVSMember.query.count() == 0


@pytest.mark.parametrize(
    "environment,bypass",
    [
        ("development", True),
        ("development", False),
        ("production", True),
        ("testing", True),
    ],
)
def test_captcha_bypass_requires_development_and_explicit_flag(
    app_context, monkeypatch, environment, bypass
):
    for key, value in dict(
        APP_ENV=environment,
        RECAPTCHA_BYPASS=bypass,
        RECAPTCHA_SITE_KEY="synthetic-site",
        RECAPTCHA_SECRET_KEY="synthetic-secret",
    ).items():
        monkeypatch.setitem(app_context.config, key, value)
    # Turned on in the Security panel, as reCAPTCHA is off by default.
    with patch("app.models.SecuritySettings.get_setting", return_value=True), patch(
        "requests.post"
    ) as request:
        assert is_recaptcha_configured() is not (
            environment == "development" and bypass
        )
        result = verify_recaptcha(None)
        assert result[0] is (environment == "development" and bypass)
        request.assert_not_called()
