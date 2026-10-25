"""Administrator creation uses the real CLI and disposable application database."""

from unittest.mock import patch

import pytest

from app.extensions import db
from app.models import User


IDENTITY = ["--email", "admin@example.test", "--name", "Admin Name", "--cpf", "529.982.247-25"]
PASSWORD = "Synthetic $:@ admin password"


@pytest.mark.parametrize("mode", ["legacy", "stdin", "preregister", "preregister-confirmed"])
def test_create_admin_preserves_registration_and_password_behavior(runner, app_context, mode):
    args = ["create-admin", *IDENTITY]
    if mode in ("legacy", "stdin"):
        args += ["--cvs-member"]
    if mode == "legacy":
        args += ["--password", PASSWORD]
    elif mode == "stdin":
        args += ["--password-stdin"]
    elif mode == "preregister-confirmed":
        args += ["--skip-confirmation"]
    result = runner.invoke(args=args, input=PASSWORD + "\n" if mode == "stdin" else None)
    assert result.exit_code == 0, result.output
    user = User.query.one()
    assert user.is_admin is True
    assert user.is_cvs_member is (mode in ("legacy", "stdin"))
    has_password = mode in ("legacy", "stdin")
    assert user.is_preregistered == (not has_password)
    assert user.is_confirmed == (has_password or mode == "preregister-confirmed")
    if has_password:
        assert user.check_password(PASSWORD)
        assert user.password_hash != PASSWORD
        assert "can login immediately" in result.output
        assert "needs to confirm" not in result.output
    if not has_password:
        assert user.password_hash is None
    assert PASSWORD not in result.output


@pytest.mark.parametrize("duplicate", ["email", "cpf"])
def test_duplicate_admin_is_rejected_without_changing_existing_account(runner, app_context, duplicate):
    original = runner.invoke(args=["create-admin", *IDENTITY, "--password", PASSWORD])
    assert original.exit_code == 0, original.output
    original_id, original_hash = User.query.one().id, User.query.one().password_hash
    args = IDENTITY.copy()
    if duplicate == "email":
        args[-1] = "111.444.777-35"
    else:
        args[1] = "other@example.test"
    result = runner.invoke(args=["create-admin", *args, "--password", "Replacement password"])
    assert result.exit_code != 0
    assert "already exists" in result.output
    user = User.query.one()
    assert user.email == "admin@example.test"
    assert user.id == original_id
    assert user.password_hash == original_hash


@pytest.mark.parametrize("case", ["email", "cpf", "empty-stdin", "conflicting-passwords"])
def test_invalid_admin_input_creates_no_user(runner, app_context, case):
    args = IDENTITY.copy()
    if case == "email":
        args[1] = "invalid-email"
    elif case == "cpf":
        args[-1] = "invalid-cpf"
    elif case == "empty-stdin":
        args += ["--password-stdin"]
    else:
        args += ["--password", PASSWORD, "--password-stdin"]
    result = runner.invoke(args=["create-admin", *args], input="\n")
    assert result.exit_code != 0
    assert User.query.count() == 0
    assert PASSWORD not in result.output


def test_database_failure_rolls_back_and_does_not_print_sensitive_error(runner, app_context):
    with patch.object(db.session, "commit", side_effect=RuntimeError("sensitive database parameters")):
        result = runner.invoke(args=["create-admin", *IDENTITY, "--password", PASSWORD])
    assert result.exit_code != 0
    assert "transaction rolled back" in result.output
    assert "sensitive database parameters" not in result.output
    assert PASSWORD not in result.output
    assert User.query.count() == 0
