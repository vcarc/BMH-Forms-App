"""Password reset through the real CLI and disposable application database."""

from datetime import timedelta
from unittest.mock import patch

import pytest

from app.extensions import db
from app.models import PasswordResetToken, User
from app.services.time_service import TimeService

OLD, NEW = 'Old!Synthetic1', 'New!Synthetic $:@ 2'


@pytest.fixture
def user(app_context):
    user = User(email='person@example.test', full_name='Person Name', cpf='529.982.247-25',
                is_admin=True, is_cvs_member=True, is_confirmed=True)
    user.set_password(OLD)
    db.session.add(user)
    db.session.commit()
    db.session.add(PasswordResetToken(user.id, 'synthetic-hash', TimeService.get_current_utc() + timedelta(hours=1)))
    db.session.commit()
    return user


def snapshot():
    db.session.expire_all()
    return dict(db.session.execute(User.__table__.select()).mappings().one())


@pytest.mark.parametrize('mode', ['prompt', 'stdin'])
def test_reset_changes_only_the_password_and_retires_reset_links(runner, user, mode, caplog):
    before = snapshot()
    args = ['reset-password', '--email', 'person@example.test']
    if mode == 'stdin':
        result = runner.invoke(args=[*args, '--password-stdin'], input=NEW + '\n')
    else:
        result = runner.invoke(args=args, input=NEW + '\n' + NEW + '\n')

    assert result.exit_code == 0, result.output
    after = snapshot()
    assert {key for key in before if before[key] != after[key]} == {'password_hash'}
    user = User.query.one()
    assert user.check_password(NEW) and not user.check_password(OLD)
    assert PasswordResetToken.query.one().is_used is True
    for secret in (NEW, before['password_hash'], after['password_hash']):
        assert secret not in result.output + caplog.text


@pytest.mark.parametrize('email,stdin,message', [
    ('nobody@example.test', NEW, 'not found'),
    ('person@example.test', 'weak', 'Senha') ,
    ('person@example.test', '', 'Senha é obrigatória'),
    ('person@example.test', ' ' + NEW, 'spaces'),
])
def test_rejected_reset_changes_nothing(runner, user, email, stdin, message):
    before = snapshot()
    result = runner.invoke(args=['reset-password', '--email', email, '--password-stdin'], input=stdin + '\n')

    assert result.exit_code != 0 and message.lower() in result.output.lower(), result.output
    assert snapshot() == before and User.query.count() == 1
    assert PasswordResetToken.query.one().is_used is False
    assert not stdin or stdin not in result.output


def test_a_preregistered_user_is_left_to_the_registration_flow(runner, user):
    user.password_hash = None
    db.session.commit()
    result = runner.invoke(args=['reset-password', '--email', user.email, '--password-stdin'], input=NEW + '\n')

    assert result.exit_code != 0 and 'registration' in result.output
    assert snapshot()['password_hash'] is None


def test_database_failure_rolls_back_without_printing_details(runner, user):
    before = snapshot()
    with patch.object(db.session, 'commit', side_effect=RuntimeError('sensitive database parameters')):
        result = runner.invoke(args=['reset-password', '--email', user.email, '--password-stdin'], input=NEW + '\n')

    assert result.exit_code != 0 and 'rolled back' in result.output
    assert 'sensitive' not in result.output and NEW not in result.output
    assert snapshot() == before


@pytest.mark.parametrize('email,stdin', [
    ('nobody@example.test', NEW), ('person@example.test', 'weak'), ('person@example.test', ' ' + NEW),
])
def test_refusals_say_error_once(runner, user, email, stdin):
    result = runner.invoke(args=['reset-password', '--email', email, '--password-stdin'], input=stdin + '\n')
    assert result.exit_code != 0
    assert 'Error: Error' not in result.output
    assert result.output.count('Error:') == 1, result.output


def test_a_preregistered_user_refusal_says_error_once(runner, user):
    user.password_hash = None
    db.session.commit()
    result = runner.invoke(args=['reset-password', '--email', user.email, '--password-stdin'], input=NEW + '\n')
    assert 'Error: Error' not in result.output and result.output.count('Error:') == 1, result.output
