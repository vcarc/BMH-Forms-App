"""HTTP coverage for cooldowns and administrator-managed security attempts."""

import re
from datetime import datetime, timedelta, timezone
from html import unescape
from uuid import uuid4

import pytest

from app.services.auth_helpers import (
    get_login_attempts_db,
    get_reset_attempts_db,
    record_login_attempt_db,
    record_reset_attempt_db,
)
from app.models import SecurityAttempt
from app.services.time_service import TimeService


@pytest.fixture
def blocked_email(app_context):
    email = f'blocked-{uuid4().hex}@example.test'
    for _ in range(5):
        record_login_attempt_db(email)
    for _ in range(3):
        record_reset_attempt_db(email)
    return email


def test_a_valid_password_waits_for_the_cooldown_and_then_signs_in(client, confirmed_user, monkeypatch):
    now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(TimeService, "get_current_utc", staticmethod(lambda: now))
    email = confirmed_user.email
    for _ in range(5):
        record_login_attempt_db(email)
    assert get_login_attempts_db(email)['is_in_cooldown'] is True

    response = client.post('/login', data={'email': email, 'password': 'ConfirmedPass123!'})

    assert response.status_code == 200
    assert 'Muitas tentativas' in response.get_data(as_text=True)
    assert get_login_attempts_db(email)['attempts_count'] == 5
    with client.session_transaction() as session:
        assert 'user_id' not in session

    now += timedelta(minutes=1, seconds=1)
    response = client.post('/login', data={'email': email, 'password': 'ConfirmedPass123!'})

    assert response.status_code == 302
    assert response.location == '/home/'
    assert get_login_attempts_db(email)['attempts_count'] == 0
    with client.session_transaction() as session:
        assert session['user_id'] == confirmed_user.id


def test_forgot_password_cooldown_expires_without_retries_extending_it(client, monkeypatch):
    now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(TimeService, "get_current_utc", staticmethod(lambda: now))
    email = f'recovery-{uuid4().hex}@example.test'
    assert client.post('/esqueci-senha', data={'email': email}).status_code == 200
    state = get_reset_attempts_db(email)
    assert state['is_in_cooldown'] is True
    assert state['attempts_count'] == 1
    before = [(row.id, row.attempted_at) for row in
              SecurityAttempt.query.filter_by(email=email).order_by(SecurityAttempt.id).all()]

    now += timedelta(seconds=59)
    response = client.post('/esqueci-senha', data={'email': email})

    assert response.status_code == 200
    assert 'Aguarde' in response.get_data(as_text=True)
    after = [(row.id, row.attempted_at) for row in
             SecurityAttempt.query.filter_by(email=email).order_by(SecurityAttempt.id).all()]
    assert after == before

    now += timedelta(seconds=1)
    response = client.post('/esqueci-senha', data={'email': email})
    assert response.status_code == 200
    assert 'Se um usuário com este email existir, um link de redefinição será enviado.' in response.get_data(as_text=True)
    assert SecurityAttempt.query.filter_by(email=email).count() == 2


def test_security_panel_displays_each_attempt_type_and_account(admin_client, confirmed_user, blocked_email):
    for _ in range(5):
        record_login_attempt_db(confirmed_user.email)

    response = admin_client.get('/admin/seguranca?tab=blocked')

    assert response.status_code == 200
    rows = []
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', response.get_data(as_text=True), re.S):
        cells = [unescape(re.sub(r'<[^>]+>', '', cell)).strip()
                 for cell in re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.S)]
        if cells:
            rows.append([' '.join(cell.split()) for cell in cells])
    actual = {(row[0], row[2]): row for row in rows}
    assert set(actual) == {
        (confirmed_user.email, 'Login'),
        (blocked_email, 'Login'),
        (blocked_email, 'Esqueci Senha'),
    }
    registered = actual[(confirmed_user.email, 'Login')]
    assert registered[1] == confirmed_user.full_name
    assert registered[3] == '5'
    for kind, count in [('Login', '5'), ('Esqueci Senha', '3')]:
        row = actual[(blocked_email, kind)]
        assert row[1] == 'Não registrado'
        assert row[3] == count
        assert row[4] == 'Cooldown'
        assert row[5] == 'Desbloquear'


def test_admin_unblock_clears_both_types_and_preserves_other_accounts(admin_client, blocked_email):
    other = f'unrelated-{uuid4().hex}@example.test'
    record_login_attempt_db(other)
    original = SecurityAttempt.query.filter_by(email=other).one().id
    assert blocked_email in admin_client.get('/admin/seguranca?tab=blocked').get_data(as_text=True)

    response = admin_client.post('/admin/security/clear-attempts', data={'email': blocked_email})

    assert response.status_code == 302
    assert response.location == '/admin/seguranca#blocked'
    assert SecurityAttempt.query.filter_by(email=blocked_email).count() == 0
    assert SecurityAttempt.query.filter_by(email=other).one().id == original
    assert get_login_attempts_db(blocked_email)['is_in_cooldown'] is False
    assert get_reset_attempts_db(blocked_email)['is_in_cooldown'] is False
    page = admin_client.get('/admin/seguranca?tab=blocked').get_data(as_text=True)
    assert blocked_email not in page
    assert other in page


@pytest.mark.parametrize('logged_in', [False, True], ids=['anonymous', 'non-admin'])
def test_security_endpoints_require_admin(client, confirmed_user, blocked_email, logged_in):
    if logged_in:
        assert client.post('/login', data={
            'email': confirmed_user.email, 'password': 'ConfirmedPass123!'
        }).status_code == 302
    ids = {row.id for row in SecurityAttempt.query.filter_by(email=blocked_email).all()}
    panel = client.get('/admin/seguranca?tab=blocked')
    clear = client.post('/admin/security/clear-attempts', data={'email': blocked_email})
    expected = '/home/' if logged_in else '/login'
    for response in (panel, clear):
        assert response.status_code == 302
        assert response.location == expected
        assert blocked_email not in response.get_data(as_text=True)
    assert {row.id for row in SecurityAttempt.query.filter_by(email=blocked_email).all()} == ids


def test_unblock_without_email_preserves_attempts(admin_client, blocked_email):
    ids = {row.id for row in SecurityAttempt.query.filter_by(email=blocked_email).all()}

    response = admin_client.post('/admin/security/clear-attempts', data={})

    assert response.status_code == 302
    assert response.location == '/admin/seguranca#blocked'
    with admin_client.session_transaction() as session:
        assert [tuple(message) for message in session['_flashes']] == [('error', 'Email é obrigatório.')]
    assert {row.id for row in SecurityAttempt.query.filter_by(email=blocked_email).all()} == ids
