"""Login and forgot password with reCAPTCHA off (the default) and on: cooldowns answer first, a passing CAPTCHA comes
before the password from the threshold, a refused CAPTCHA changes nothing, and every recovery path works."""

import re
from datetime import datetime, timedelta, timezone
from html import unescape
from uuid import uuid4

import pytest
import requests

import app.services.auth_helpers as auth_utils
from app.services.auth_helpers import generate_reset_token, get_login_attempts_db, get_reset_attempts_db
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


# ---- The threshold saved in the Security panel decides, for both flows and on the page as well ----

@pytest.fixture
def save_threshold(app_context, admin_user):
    """Saves a threshold as an administrator does, in a separate session."""
    administrator = app_context.test_client()
    with administrator.session_transaction() as session:
        session.update(user_id=admin_user.id, user_email=admin_user.email, is_admin=True, full_name=admin_user.full_name)

    def save(attempt_type, threshold):
        administrator.post('/admin/security/update-setting', data={
            'setting_key': f'rate_limit_{attempt_type}', 'setting_type': 'json', 'captcha_threshold_field': 'true',
            'setting_value': str(threshold)})
        assert SecuritySettings.get_setting(f'rate_limit_{attempt_type}')['captcha_threshold'] == threshold
    yield save
    SecuritySettings.query.filter(SecuritySettings.setting_key.like('rate_limit_%')).delete(synchronize_session=False)
    db.session.commit()


def send(client, flow, email, token):
    if flow == 'login':
        return login(client, email, token=token)
    return client.post('/esqueci-senha', data={'email': email, 'recaptcha_token': token})


def wait_out_flow(clock, flow, email):
    state = get_login_attempts_db(email) if flow == 'login' else get_reset_attempts_db(email)
    if state['is_in_cooldown']:
        clock.advance(minutes=state['remaining_minutes'], seconds=state['remaining_seconds'] + 1)


@pytest.mark.parametrize('flow, page', [('login', '/login'), ('forgot_password', '/esqueci-senha')])
@pytest.mark.parametrize('threshold', [2, 3, 5, 7])
def test_on_the_captcha_is_required_from_the_saved_threshold(client, clock, captcha_on, account, save_threshold, flow, page, threshold):
    save_threshold(flow, threshold)
    captcha_on.action = flow
    for number in range(1, threshold):
        assert 'data-requires-captcha' not in client.get(f'{page}?email={account.email}').get_data(as_text=True)
        assert flashes(send(client, flow, account.email, '')) != REFUSED
        assert rows(account.email, flow) == number
        wait_out_flow(clock, flow, account.email)
    assert captcha_on.calls == 0
    assert 'data-requires-captcha="true"' in client.get(f'{page}?email={account.email}').get_data(as_text=True)
    assert flashes(send(client, flow, account.email, '')) == REFUSED
    assert rows(account.email, flow) == threshold - 1
    assert flashes(send(client, flow, account.email, 'token')) != REFUSED
    assert rows(account.email, flow) == threshold and captcha_on.calls == 1


@pytest.mark.parametrize('flow', ['login', 'forgot_password'])
def test_off_a_saved_threshold_never_asks_for_the_captcha(client, clock, google, account, save_threshold, flow):
    save_threshold(flow, 2)
    for number in range(1, 8):
        response = send(client, flow, account.email, '')
        assert flashes(response) != REFUSED and 'recaptcha/api.js' not in response.get_data(as_text=True)
        assert rows(account.email, flow) == number
        wait_out_flow(clock, flow, account.email)
    assert google.calls == 0


# ---- The first attempt never needs the CAPTCHA, also with a threshold of 0 or 1 saved by an earlier version ----

@pytest.fixture
def store_threshold(app_context):
    def store(attempt_type, threshold):
        SecuritySettings.set_setting(f'rate_limit_{attempt_type}', {'captcha_threshold': threshold}, 'json')
    yield store
    SecuritySettings.query.filter(SecuritySettings.setting_key.like('rate_limit_%')).delete(synchronize_session=False)
    db.session.commit()


@pytest.mark.parametrize('flow, page', [('login', '/login'), ('forgot_password', '/esqueci-senha')])
@pytest.mark.parametrize('stored', [0, 1])
def test_on_a_stored_threshold_below_2_applies_as_2(client, clock, captcha_on, account, store_threshold, flow, page, stored):
    store_threshold(flow, stored)
    captcha_on.action = flow
    captcha_on.answer = 'low'
    assert 'recaptcha/api.js' not in client.get(page).get_data(as_text=True)
    assert flashes(send(client, flow, account.email, 'token')) != REFUSED
    assert rows(account.email, flow) == 1 and captcha_on.calls == 0
    wait_out_flow(clock, flow, account.email)
    assert flashes(send(client, flow, account.email, 'token')) == REFUSED
    assert rows(account.email, flow) == 1


@pytest.mark.parametrize('answer', ['low', 'invalid'])
def test_on_a_stored_threshold_of_1_never_locks_out_someone_the_captcha_keeps_refusing(client, clock, captcha_on, account,
                                                                                      store_threshold, answer):
    store_threshold('login', 1)
    store_threshold('forgot_password', 1)
    captcha_on.answer = answer
    login(client, account.email)
    assert flashes(login(client, account.email, PASSWORD)) == REFUSED
    assert flashes(send(client, 'forgot_password', account.email, 'token')) == CONFIRMATION
    assert reset(client, account).status_code == 302
    assert login(client, account.email, NEW_PASSWORD).status_code == 302
    assert signed_in(client)


def test_on_persistent_captcha_failure_allows_one_recovery_request_per_hour(client, clock, captcha_on, account):
    captcha_on.action = 'forgot_password'
    captcha_on.answer = 'low'
    assert flashes(send(client, 'forgot_password', account.email, 'token')) == CONFIRMATION
    assert 'Muitas tentativas' in flashes(send(client, 'forgot_password', account.email, 'token'))
    for minutes in (2, 28, 30):
        clock.advance(minutes=minutes)
        assert flashes(send(client, 'forgot_password', account.email, 'token')) == REFUSED
        assert rows(account.email, 'forgot_password') == 1
    # The refusals did not extend the hour.
    clock.advance(minutes=1)
    assert flashes(send(client, 'forgot_password', account.email, 'token')) == CONFIRMATION


# ---- A recovery page opened without the CAPTCHA, for an address past the threshold, is submitted again once with it ----

@pytest.mark.parametrize('registered', [True, False])
def test_on_a_recovery_page_opened_without_the_captcha_is_sent_again_once(client, clock, captcha_on, account, registered):
    captcha_on.action = 'forgot_password'
    email = account.email if registered else f'nobody-{uuid4().hex}@example.test'
    page = client.get('/esqueci-senha').get_data(as_text=True)
    assert 'name="recaptcha_token"' not in page and 'data-submit-on-load' not in page
    client.post('/esqueci-senha', data={'email': email})
    # During the delay the countdown answers, as always: nothing is submitted again.
    html = client.post('/esqueci-senha', data={'email': email}).get_data(as_text=True)
    assert 'data-rate-limited="true"' in html and 'data-submit-on-load' not in html
    clock.advance(minutes=2)
    response = client.post('/esqueci-senha', data={'email': email})
    html = response.get_data(as_text=True)
    assert flashes(response) == '' and 'data-submit-on-load="true"' in html and f'value="{email}"' in html
    assert 'recaptcha/api.js' in html and 'name="recaptcha_token"' in html
    assert rows(email, 'forgot_password') == 1 and captcha_on.calls == 0
    response = client.post('/esqueci-senha', data={'email': email, 'recaptcha_token': 'token'})
    html = response.get_data(as_text=True)
    assert flashes(response) == CONFIRMATION and 'data-submit-on-load' not in html and email not in html
    assert rows(email, 'forgot_password') == 2 and captcha_on.calls == 1


@pytest.mark.parametrize('answer, token', [('low', 'token'), ('invalid', 'token'), ('secret', 'token'), ('pass', '')])
def test_on_a_refused_captcha_is_never_sent_again_automatically(client, clock, captcha_on, account, answer, token):
    captcha_on.action = 'forgot_password'
    client.post('/esqueci-senha', data={'email': account.email})
    clock.advance(minutes=2)
    captcha_on.answer = answer
    response = client.post('/esqueci-senha', data={'email': account.email, 'recaptcha_token': token})
    html = response.get_data(as_text=True)
    assert flashes(response) == REFUSED and 'data-submit-on-load' not in html and account.email not in html
    assert rows(account.email, 'forgot_password') == 1


def test_on_login_is_never_submitted_again_and_never_returns_the_password(client, captcha_on, account):
    for _ in range(4):
        login(client, account.email)
    for data in ({}, {'recaptcha_token': ''}):
        response = client.post('/login', data={'email': account.email, 'password': PASSWORD, **data})
        html = response.get_data(as_text=True)
        assert flashes(response) == REFUSED
        assert PASSWORD not in html and 'data-submit-on-load' not in html


# ---- The countdown page is the form sent after the delay: it has what that submission needs ----

@pytest.mark.parametrize('flow, page', [('login', '/login'), ('forgot_password', '/esqueci-senha')])
@pytest.mark.parametrize('enabled', [True, False])
def test_every_countdown_page_loads_the_captcha_only_when_it_is_on(client, clock, google, account, flow, page, enabled):
    SecuritySettings.set_setting('recaptcha_enabled', enabled, 'bool')
    google.action = flow
    answers = [send(client, flow, account.email, 'token') for _ in range(5 if flow == 'login' else 1)][4:]
    answers += [send(client, flow, account.email, 'token'), client.get(f'{page}?email={account.email}')]
    for answer in answers:
        html = answer.get_data(as_text=True)
        assert 'data-rate-limited="true"' in html
        assert ('data-requires-captcha="true"' in html) is enabled and ('recaptcha/api.js' in html) is enabled
    wait_out_flow(clock, flow, account.email)
    # Recorded: neither the delay nor the CAPTCHA refused it.
    send(client, flow, account.email, 'token' if enabled else '')
    assert rows(account.email, flow) == (6 if flow == 'login' else 2)


def test_on_a_countdown_before_the_threshold_does_not_load_the_captcha(client, captcha_on, account, save_threshold):
    save_threshold('login', 7)
    for _ in range(5):
        response = login(client, account.email, token='')
    html = response.get_data(as_text=True)
    assert 'data-rate-limited="true"' in html and 'recaptcha/api.js' not in html
    assert captcha_on.calls == 0


@pytest.mark.parametrize('flow', ['login', 'forgot_password'])
def test_the_countdown_shown_never_ends_before_the_delay(client, clock, google, account, flow):
    for _ in range(5 if flow == 'login' else 1):
        send(client, flow, account.email, '')
    recorded = rows(account.email, flow)
    check = get_login_attempts_db if flow == 'login' else get_reset_attempts_db
    assert (check(account.email)['remaining_minutes'], check(account.email)['remaining_seconds']) == (1, 0)
    for elapsed, shown in ((0.4, (1, 0)), (0.6, (0, 59)), (58.5, (0, 1))):
        clock.advance(seconds=elapsed)
        state = check(account.email)
        assert (state['remaining_minutes'], state['remaining_seconds']) == shown
    # The page's timer reaches 0:00 one second later, when the delay is over: that submission is taken.
    clock.advance(seconds=1)
    send(client, flow, account.email, '')
    assert rows(account.email, flow) == recorded + 1


# ---- Security panel: the badge shows what applies, the button the saved choice ----

def panel_status(admin_client):
    html = admin_client.get('/admin/seguranca').get_data(as_text=True)
    form = html[html.index('value="recaptcha_enabled"') - 1500:html.index('value="recaptcha_enabled"') + 900]
    badge = re.findall(r'>\s*(Ativo|Desativado)\s*</span>', form)[-1]
    button = re.search(r'>\s*(Ativar|Desativar)\s*</button>', form).group(1)
    return badge, button


@pytest.mark.parametrize('saved, keys, expected', [
    (None, True, ('Desativado', 'Ativar')),      # the default: off, keys or not
    (False, True, ('Desativado', 'Ativar')),
    (True, True, ('Ativo', 'Desativar')),
    (True, False, ('Desativado', 'Desativar')),  # saved as on, but a key is missing: nothing applies
])
def test_panel_badge_shows_the_effective_status_and_the_button_the_saved_choice(admin_client, google, monkeypatch, app_context,
                                                                                 saved, keys, expected):
    if saved is not None:
        SecuritySettings.set_setting('recaptcha_enabled', saved, 'bool')
    if not keys:
        monkeypatch.setitem(app_context.config, 'RECAPTCHA_SECRET_KEY', None)
    assert panel_status(admin_client) == expected


# ---- Password reset: the new password and the cleared failures are saved together ----

def reset(client, account, password=NEW_PASSWORD):
    token = generate_reset_token(account)
    return client.post(f'/redefinir-senha/{token}', data={'password': password, 'confirm_password': password})


@pytest.mark.parametrize('failures', [0, 6])
def test_a_completed_reset_saves_the_password_and_clears_the_failures(client, clock, account, failures):
    for _ in range(failures):
        wait_out(clock, account.email)
        login(client, account.email)
    wait_out(clock, account.email)
    assert reset(client, account).status_code == 302
    db.session.expire_all()
    assert account.check_password(NEW_PASSWORD) and rows(account.email) == 0
    assert login(client, account.email, NEW_PASSWORD, token='').status_code == 302


@pytest.mark.parametrize('failing', ['clearing', 'commit'])
def test_a_reset_that_fails_keeps_both_the_old_password_and_the_failures(client, clock, account, monkeypatch, failing):
    for _ in range(5):
        login(client, account.email)
    token = generate_reset_token(account)
    service = __import__('app.services.auth_service', fromlist=['x'])
    if failing == 'clearing':
        def broken(email):
            SecurityAttempt.query.filter_by(email=email, attempt_type='login').delete()
            raise RuntimeError('database unavailable')
        monkeypatch.setattr(service, 'clear_login_attempts_db', broken)
    else:
        # The commit that would save the password and the cleared failures together fails.
        real_clear = service.clear_login_attempts_db

        def fail():
            raise RuntimeError('database unavailable')

        def clear_then_fail_commit(email):
            db.session.commit = fail
            try:
                real_clear(email)
            finally:
                del db.session.commit
        monkeypatch.setattr(service, 'clear_login_attempts_db', clear_then_fail_commit)
    response = client.post(f'/redefinir-senha/{token}', data={'password': NEW_PASSWORD, 'confirm_password': NEW_PASSWORD})
    assert 'Erro ao redefinir senha' in response.get_data(as_text=True)
    db.session.rollback()
    db.session.expire_all()
    assert account.check_password(PASSWORD) and not account.check_password(NEW_PASSWORD)
    assert rows(account.email) == 5


# ---- Recovery journeys, end to end ----

def test_on_persistent_captcha_failure_recovers_through_forgot_password_and_reset(client, clock, captcha_on, account):
    for _ in range(6):
        wait_out(clock, account.email)
        login(client, account.email)
    captcha_on.answer = 'invalid'
    wait_out(clock, account.email)
    assert flashes(login(client, account.email, PASSWORD)) == REFUSED
    # The first forgot-password request needs no CAPTCHA: the email goes out although the CAPTCHA keeps failing.
    captcha_on.action = 'forgot_password'
    assert flashes(client.post('/esqueci-senha', data={'email': account.email, 'recaptcha_token': ''})) == CONFIRMATION
    clock.advance(minutes=2)
    assert flashes(client.post('/esqueci-senha', data={'email': account.email, 'recaptcha_token': ''})) == REFUSED
    assert rows(account.email, 'forgot_password') == 1
    assert reset(client, account).status_code == 302
    assert rows(account.email) == 0
    captcha_on.action = 'login'
    assert login(client, account.email, NEW_PASSWORD, token='').status_code == 302
    assert signed_in(client)


def test_off_a_forgotten_password_recovers_through_forgot_password_and_reset(client, clock, google, account):
    for _ in range(6):
        wait_out(clock, account.email)
        login(client, account.email, token='')
    assert flashes(client.post('/esqueci-senha', data={'email': account.email})) == CONFIRMATION
    assert reset(client, account).status_code == 302
    assert login(client, account.email, NEW_PASSWORD, token='').status_code == 302
    assert google.calls == 0
