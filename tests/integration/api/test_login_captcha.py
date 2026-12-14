"""Login and forgot password with reCAPTCHA off (the default) and on: cooldowns answer first, a passing CAPTCHA comes
before the password from the threshold, a refused CAPTCHA changes nothing, and every recovery path works."""

import re
from datetime import datetime, timedelta, timezone
from html import unescape
from uuid import uuid4

import pytest
import requests

import app.blueprints.auth.utils as auth_utils
from app.blueprints.auth.utils import generate_reset_token, get_login_attempts_db, get_reset_attempts_db
from app.extensions import db
from app.models import SecurityAttempt, SecuritySettings, User
from app.services.time_service import TimeService

PASSWORD = 'Captcha-Pass-123!'
NEW_PASSWORD = 'Captcha-New-456!'
REFUSED = 'Falha na verificação de segurança. Tente novamente.'
CONFIRMATION = 'Se um usuário com este email existir, um link de redefinição será enviado.'


@pytest.fixture
def clock(monkeypatch):
    now = [datetime(2026, 1, 15, 12, tzinfo=timezone.utc)]
    monkeypatch.setattr(TimeService, 'get_current_utc', staticmethod(lambda: now[0]))

    class Clock:
        def advance(self, **delta):
            now[0] += timedelta(**delta)
    return Clock()


class Google:
    """Stands in for Google's siteverify: 'pass', 'low', 'invalid', 'secret' (our secret refused) or 'down'."""

    def __init__(self):
        self.answer = 'pass'
        self.calls = 0

    def post(self, url, data, timeout):
        self.calls += 1
        if self.answer == 'down':
            raise requests.exceptions.ConnectionError('unreachable')
        answers = {
            'pass': {'success': True, 'score': 0.9, 'action': self.action},
            'low': {'success': True, 'score': 0.1, 'action': self.action},
            'invalid': {'success': False, 'error-codes': ['invalid-input-response']},
            'secret': {'success': False, 'error-codes': ['invalid-input-secret']},
        }
        body = answers[self.answer]
        return type('Response', (), {'json': lambda self: body})()


@pytest.fixture
def google(monkeypatch, app_context):
    fake = Google()
    fake.action = 'login'
    monkeypatch.setattr(auth_utils.requests, 'post', fake.post)
    # Keys are present in every environment; whether CAPTCHA applies is the Security panel's choice.
    monkeypatch.setitem(app_context.config, 'RECAPTCHA_SITE_KEY', 'synthetic-site-key')
    monkeypatch.setitem(app_context.config, 'RECAPTCHA_SECRET_KEY', 'synthetic-secret')
    yield fake
    SecuritySettings.query.filter_by(setting_key='recaptcha_enabled').delete()
    db.session.commit()


@pytest.fixture
def captcha_on(google):
    SecuritySettings.set_setting('recaptcha_enabled', True, 'bool')
    return google


@pytest.fixture
def account(app_context):
    user = User(email=f'captcha-{uuid4().hex}@example.test', cpf=uuid4().hex[:11], full_name='Captcha User',
                is_confirmed=True)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.commit()
    return user


def flashes(response):
    html = response.get_data(as_text=True)
    return ' | '.join(' '.join(unescape(re.sub(r'<[^>]+>', ' ', text)).split())
                      for text in re.findall(r'<div class="flash-message[^>]*>(.*?)</div>', html, re.S))


def login(client, email, password='wrong-password', token='token'):
    return client.post('/login', data={'email': email, 'password': password, 'recaptcha_token': token})


def signed_in(client):
    with client.session_transaction() as session:
        return 'user_id' in session


def wait_out(clock, email):
    state = get_login_attempts_db(email)
    if state['is_in_cooldown']:
        clock.advance(minutes=state['remaining_minutes'], seconds=state['remaining_seconds'] + 1)


def rows(email, attempt_type='login'):
    return SecurityAttempt.query.filter_by(email=email, attempt_type=attempt_type).count()


# ---- Off (the default) ----

def test_captcha_is_off_by_default_even_with_keys(client, clock, google, account):
    for _ in range(4):
        login(client, account.email, token='')
    assert get_login_attempts_db(account.email)['requires_captcha'] is False
    response = login(client, account.email, token='')
    assert 'Muitas tentativas' in flashes(response)
    wait_out(clock, account.email)
    google.answer = 'down'
    assert login(client, account.email, PASSWORD, token='').status_code == 302
    assert signed_in(client)
    assert 'data-requires-captcha' not in client.get('/esqueci-senha').get_data(as_text=True)
    for _ in range(3):
        client.post('/esqueci-senha', data={'email': account.email})
        state = get_reset_attempts_db(account.email)
        if state['is_in_cooldown']:
            clock.advance(minutes=state['remaining_minutes'], seconds=state['remaining_seconds'] + 1)
    assert rows(account.email, 'forgot_password') == 3
    assert google.calls == 0


def test_off_cooldowns_still_protect_and_a_right_password_waits(client, clock, google, account):
    for _ in range(5):
        login(client, account.email, token='')
    response = login(client, account.email, PASSWORD, token='')
    assert 'Muitas tentativas' in flashes(response) and not signed_in(client)
    assert rows(account.email) == 5
    wait_out(clock, account.email)
    assert login(client, account.email, PASSWORD, token='').status_code == 302
    assert rows(account.email) == 0 and google.calls == 0


def test_a_saved_choice_to_turn_it_off_is_respected(client, clock, google, account):
    SecuritySettings.set_setting('recaptcha_enabled', False, 'bool')
    for _ in range(4):
        login(client, account.email, token='')
    wait_out(clock, account.email)
    assert get_login_attempts_db(account.email)['requires_captcha'] is False
    assert SecuritySettings.get_setting('recaptcha_enabled') is False


# ---- On ----

def test_on_the_free_attempts_need_no_captcha(client, captcha_on, account):
    for remaining in (4, 3, 2, 1):
        assert f'Restam {remaining} tentativa' in flashes(login(client, account.email, token=''))
    assert captcha_on.calls == 0


@pytest.mark.parametrize('failure', ['missing', 'invalid', 'low', 'secret'])
def test_on_a_refused_captcha_checks_no_password_and_records_nothing(client, clock, captcha_on, account, failure):
    for _ in range(4):
        login(client, account.email)
    token = '' if failure == 'missing' else 'token'
    captcha_on.answer = 'pass' if failure == 'missing' else failure
    for _ in range(3):
        response = login(client, account.email, PASSWORD, token=token)
        assert flashes(response) == REFUSED
        assert not signed_in(client)
        clock.advance(minutes=20)
    assert rows(account.email) == 4
    assert get_login_attempts_db(account.email)['is_in_cooldown'] is False


def test_on_google_unreachable_lets_the_password_decide(client, captcha_on, account):
    for _ in range(4):
        login(client, account.email)
    captcha_on.answer = 'down'
    assert login(client, account.email, PASSWORD).status_code == 302


def test_on_a_passing_captcha_and_wrong_password_starts_the_next_cooldown(client, clock, captcha_on, account):
    for _ in range(4):
        login(client, account.email)
    response = login(client, account.email)
    assert 'Muitas tentativas' in flashes(response)
    assert rows(account.email) == 5
    calls = captcha_on.calls
    clock.advance(seconds=30)
    # During the cooldown: the countdown, without asking Google or checking the password.
    response = login(client, account.email, PASSWORD)
    assert 'Muitas tentativas' in flashes(response) and not signed_in(client)
    assert captcha_on.calls == calls and rows(account.email) == 5


def test_on_persistent_captcha_failure_never_signs_in_and_recovers_after_an_hour(client, clock, captcha_on, account):
    for _ in range(6):
        wait_out(clock, account.email)
        login(client, account.email)
    captcha_on.answer = 'invalid'
    for _ in range(8):
        wait_out(clock, account.email)
        assert flashes(login(client, account.email, PASSWORD)) == REFUSED
        clock.advance(minutes=5)
    assert rows(account.email) == 6 and not signed_in(client)
    # An hour after the last wrong password the history ends: the free attempts need no CAPTCHA again.
    clock.advance(minutes=21)
    assert login(client, account.email, PASSWORD, token='').status_code == 302
    assert rows(account.email) == 0


def test_on_the_captcha_recovering_lets_the_right_password_in(client, clock, captcha_on, account):
    for _ in range(5):
        login(client, account.email)
    wait_out(clock, account.email)
    captcha_on.answer = 'invalid'
    assert flashes(login(client, account.email, PASSWORD)) == REFUSED
    captcha_on.answer = 'pass'
    assert login(client, account.email, PASSWORD).status_code == 302
    assert rows(account.email) == 0


def test_on_a_completed_password_reset_clears_only_the_login_history(client, clock, captcha_on, account):
    for _ in range(5):
        login(client, account.email)
    captcha_on.action = 'forgot_password'
    client.post('/esqueci-senha', data={'email': account.email, 'recaptcha_token': 'token'})
    # Asking for the email and opening the page change nothing.
    token = generate_reset_token(account)
    assert client.get(f'/redefinir-senha/{token}').status_code == 200
    assert rows(account.email) == 5
    response = client.post(f'/redefinir-senha/{token}', data={'password': NEW_PASSWORD, 'confirm_password': NEW_PASSWORD})
    assert response.status_code == 302
    assert rows(account.email) == 0
    assert rows(account.email, 'forgot_password') == 1
    captcha_on.answer = 'invalid'
    captcha_on.action = 'login'
    assert login(client, account.email, NEW_PASSWORD, token='').status_code == 302


def test_on_administrator_unblock_restores_the_free_attempts(client, admin_user, clock, captcha_on, account):
    for _ in range(6):
        wait_out(clock, account.email)
        login(client, account.email)
    with client.session_transaction() as session:
        session.update(user_id=admin_user.id, user_email=admin_user.email, is_admin=True, full_name=admin_user.full_name)
    client.post('/admin/security/clear-attempts', data={'email': account.email})
    with client.session_transaction() as session:
        session.clear()
    captcha_on.answer = 'invalid'
    assert login(client, account.email, PASSWORD, token='').status_code == 302


@pytest.mark.parametrize('registered', [True, False])
def test_on_forgot_password_refuses_without_recording_and_answers_alike(client, clock, captcha_on, account, registered):
    captcha_on.action = 'forgot_password'
    email = account.email if registered else f'nobody-{uuid4().hex}@example.test'
    assert flashes(client.post('/esqueci-senha', data={'email': email, 'recaptcha_token': ''})) == CONFIRMATION
    clock.advance(minutes=2)
    for _ in range(3):
        assert flashes(client.post('/esqueci-senha', data={'email': email, 'recaptcha_token': ''})) == REFUSED
    assert rows(email, 'forgot_password') == 1
    assert get_reset_attempts_db(email)['is_in_cooldown'] is False
    assert flashes(client.post('/esqueci-senha', data={'email': email, 'recaptcha_token': 'token'})) == CONFIRMATION
    assert rows(email, 'forgot_password') == 2
