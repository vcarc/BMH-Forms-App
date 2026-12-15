"""Login protection settings against the real MySQL: stored rows as they exist in real databases, admin saves, then login.

Run against the disposable MySQL test container, never a production URL (BMH_TEST_MYSQL_PORT=<loopback port>).
The clock is controlled, so delays and the one-hour expiry are checked without waiting.
"""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import requests
from sqlalchemy import text
from sqlalchemy.engine import URL

from app import create_app
from app.extensions import db
from app.models import User
from app.services.time_service import TimeService
from config import ProductionConfig

pytestmark = [pytest.mark.needs_mysql,
              pytest.mark.skipif(not os.getenv('BMH_TEST_MYSQL_PORT'), reason='Requires disposable MySQL test port')]

PASSWORD = 'Synthetic-Pass-123!'
PROFESSIONAL, OTHER, ADMIN = 'professional@example.test', 'colleague@example.test', 'admin@example.test'
# Professionals of one clinic, signing in at the same time from one address.
CLINIC = [f'clinic{number}@example.test' for number in range(12)]
COOLDOWN = 'Muitas tentativas. Aguarde antes de tentar novamente.'
# Written by a panel save on staging on 2026-12-11: no delay schedule, so every login failed with KeyError.
STAGING_ROW = '{"free_attempts": 4, "session_key": "login_attempts"}'
# A complete custom row, as JSON stores it: the attempt numbers are text.
CUSTOM_ROW = '{"free_attempts": 2, "delay_schedule": {"3": 2, "4": 5, "5": 15}, "captcha_threshold": 4, "session_key": "login_attempts"}'
DEFAULT_SCHEDULE = {'5': 1, '6': 3, '7': 10}
# (stored row, free attempts, delay schedule) as login should apply them
ROWS = {
    'no row': (None, 4, {5: 1, 6: 3, 7: 10}),
    'staging row': (STAGING_ROW, 4, {5: 1, 6: 3, 7: 10}),
    'custom row': (CUSTOM_ROW, 2, {3: 2, 4: 5, 5: 15}),
    'zero free attempts': ('{"free_attempts": 0, "delay_schedule": {"1": 1, "2": 3}, "captcha_threshold": 5}', 0, {1: 1, 2: 3}),
}
START = datetime(2026, 12, 12, 9, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(scope='module')
def mysql_app():
    url = URL.create('mysql+pymysql', username='bmh_test', password='synthetic-test-user', host='127.0.0.1',
                     port=int(os.environ['BMH_TEST_MYSQL_PORT']), database='bmh_security_settings_test')
    application = create_app({
        'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'SQLALCHEMY_DATABASE_URI': url,
        'SQLALCHEMY_ENGINE_OPTIONS': ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS, 'SQLALCHEMY_TRACK_MODIFICATIONS': False,
        'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False, 'SESSION_SQLALCHEMY_TABLE': 'security_settings_test_sessions',
        'CACHE_TYPE': 'NullCache', 'RATELIMIT_ENABLED': False, 'WTF_CSRF_ENABLED': False,
        'RECAPTCHA_SITE_KEY': None, 'RECAPTCHA_SECRET_KEY': None,
    })
    with application.app_context():
        db.drop_all()
        db.create_all()
        people = [(PROFESSIONAL, False), (OTHER, False), (ADMIN, True)] + [(email, False) for email in CLINIC]
        for index, (email, admin) in enumerate(people, 1):
            user = User(email=email, full_name=f'Synthetic User {index}', cpf=f'300000000{index:02d}',
                        is_confirmed=True, is_cvs_member=True, is_admin=admin)
            user.set_password(PASSWORD)
            db.session.add(user)
        db.session.commit()
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


@pytest.fixture
def clock():
    """The application's clock, moved by the test; whole seconds, as MySQL stores them."""
    now = {'value': START}
    with patch.object(TimeService, 'get_current_utc', side_effect=lambda: now['value']):
        yield now


@pytest.fixture
def site(mysql_app, clock):
    with mysql_app.app_context():
        db.session.execute(text('DELETE FROM security_settings'))
        db.session.execute(text('DELETE FROM security_attempts'))
        db.session.commit()
        db.session.remove()
    return mysql_app


def store(site, row, key='rate_limit_login', setting_type='json'):
    """Put a row exactly as a real database holds it, bypassing the application."""
    if row is None:
        return
    with site.app_context():
        db.session.execute(text('INSERT INTO security_settings (setting_key, setting_value, setting_type, updated_at) '
                                'VALUES (:key, :value, :type, :now)'),
                           {'key': key, 'value': row, 'type': setting_type, 'now': START.replace(tzinfo=None)})
        db.session.commit()
        db.session.remove()


def stored(site, key='rate_limit_login'):
    with site.app_context():
        value = db.session.execute(text('SELECT setting_value FROM security_settings WHERE setting_key = :key'),
                                   {'key': key}).scalar()
        db.session.remove()
    return value


def log_in(site, email, password=PASSWORD):
    client = site.test_client()
    response = client.post('/login', data={'email': email, 'password': password})
    return client, response


def assert_signed_in(site, email):
    """Login reached the application: redirected home, and a page behind login opens for this account."""
    client, response = log_in(site, email)
    assert response.status_code == 302, response.get_data(as_text=True)[:500]
    page = client.get('/admin/seguranca' if email == ADMIN else '/dashboard/')
    assert page.status_code == 200
    assert 'Entrar' not in page.get_data(as_text=True).split('<main', 1)[-1][:200]
    return client


def attempts(site, email):
    from app.blueprints.auth.utils import get_login_attempts_db
    with site.app_context():
        info = get_login_attempts_db(email)
        db.session.remove()
    return info


@pytest.mark.parametrize('name', ROWS)
def test_regular_users_and_admins_log_in_with_each_stored_row(site, name):
    store(site, ROWS[name][0])
    assert_signed_in(site, PROFESSIONAL)
    assert_signed_in(site, ADMIN)


def fail(site, clock, email=PROFESSIONAL):
    """A wrong password, a second after the previous request, as a person typing."""
    clock['value'] += timedelta(seconds=1)
    _, response = log_in(site, email, 'wrong-password')
    assert response.status_code == 200
    return response.get_data(as_text=True)


@pytest.mark.parametrize('name', ROWS)
def test_wrong_passwords_follow_the_stored_schedule_and_expire(site, clock, name):
    row, free, schedule = ROWS[name]
    store(site, row)
    for _ in range(free):
        assert COOLDOWN not in fail(site, clock)
    assert not attempts(site, PROFESSIONAL).get('is_in_cooldown')
    # The first attempt past the free ones starts the first delay of the schedule.
    first = min(schedule)
    assert COOLDOWN in fail(site, clock)
    info = attempts(site, PROFESSIONAL)
    assert info['is_in_cooldown'] and info['delay_minutes'] == schedule[first]
    assert COOLDOWN in fail(site, clock)
    # A colleague on the same address is not affected; the owner's right password waits for the delay, then works.
    assert not attempts(site, OTHER)['has_recent_request']
    assert_signed_in(site, OTHER)
    _, response = log_in(site, PROFESSIONAL)
    assert COOLDOWN in response.get_data(as_text=True)
    clock['value'] += timedelta(minutes=schedule[first])
    assert_signed_in(site, PROFESSIONAL)
    # Signing in clears the failures; fail again to check how the delay ends.
    for _ in range(free + 1):
        fail(site, clock)
    clock['value'] += timedelta(minutes=schedule[first], seconds=-2)
    assert attempts(site, PROFESSIONAL)['is_in_cooldown']
    clock['value'] += timedelta(seconds=2)
    assert not attempts(site, PROFESSIONAL)['is_in_cooldown']
    # After an hour every attempt has expired.
    clock['value'] += timedelta(hours=1, seconds=1)
    info = attempts(site, PROFESSIONAL)
    assert not info['has_recent_request'] and not info['is_in_cooldown']
    assert_signed_in(site, PROFESSIONAL)


@pytest.mark.parametrize('row, threshold', [
    (STAGING_ROW, 5),
    ('{"free_attempts": 4, "delay_schedule": {"5": 1}, "captcha_threshold": 3}', 3),
])
def test_the_captcha_is_asked_from_the_stored_threshold(site, clock, row, threshold):
    store(site, row)
    with patch('app.blueprints.auth.utils.is_recaptcha_configured', return_value=True):
        for _ in range(threshold - 2):
            fail(site, clock)
        assert not attempts(site, PROFESSIONAL)['requires_captcha']
        with patch('app.services.auth_service.verify_recaptcha', return_value=(True, 0.9, None)):
            fail(site, clock)
        assert attempts(site, PROFESSIONAL)['requires_captcha']


def save(client, **fields):
    data = {'setting_key': 'rate_limit_login', 'setting_type': 'json', **fields}
    return client.post('/admin/security/update-setting', data=data)


def test_saving_one_field_stores_the_complete_settings_and_login_keeps_working(site):
    store(site, STAGING_ROW)
    admin = assert_signed_in(site, ADMIN)
    response = save(admin, setting_value='6', free_attempts_field='true')
    assert response.status_code == 302
    assert 'Configuração atualizada com sucesso.' in admin.get(response.location).get_data(as_text=True)
    assert json.loads(stored(site)) == {'free_attempts': 6, 'delay_schedule': DEFAULT_SCHEDULE,
                                       'captcha_threshold': 5, 'session_key': 'login_attempts'}
    # The panel shows the saved value after reloading, with the whole schedule.
    page = admin.get('/admin/seguranca').get_data(as_text=True)
    assert 'value="6"' in page and page.count('name="delay_minutes"') == 6
    assert_signed_in(site, PROFESSIONAL)
    assert_signed_in(site, ADMIN)


def test_repeated_delay_saves_keep_one_key_per_attempt_and_the_other_fields(site):
    store(site, CUSTOM_ROW)
    admin = assert_signed_in(site, ADMIN)
    for minutes in ('7', '8', '8'):
        assert save(admin, delay_schedule_field='true', attempt_number='4', delay_minutes=minutes).status_code == 302
    raw = stored(site)
    assert raw.count('"4"') == 1
    assert json.loads(raw) == {'free_attempts': 2, 'delay_schedule': {'3': 2, '4': 8, '5': 15},
                               'captcha_threshold': 4, 'session_key': 'login_attempts'}
    # An explicit zero, where the panel allows it (password reset), is stored as zero, not replaced by a default.
    assert save(admin, setting_key='rate_limit_forgot_password', setting_value='0', free_attempts_field='true').status_code == 302
    assert json.loads(stored(site, 'rate_limit_forgot_password'))['free_attempts'] == 0
    assert json.loads(stored(site))['delay_schedule'] == {'3': 2, '4': 8, '5': 15}
    assert_signed_in(site, PROFESSIONAL)


@pytest.mark.parametrize('fields', [
    {'setting_value': 'four', 'free_attempts_field': 'true'},
    {'setting_value': '', 'free_attempts_field': 'true'},
    {'setting_value': '21', 'free_attempts_field': 'true'},
    {'setting_value': '-1', 'free_attempts_field': 'true'},
    {'setting_value': '0', 'captcha_threshold_field': 'true'},
    {'delay_schedule_field': 'true', 'attempt_number': '5', 'delay_minutes': '0'},
    {'delay_schedule_field': 'true', 'attempt_number': '5', 'delay_minutes': '61'},
    {'delay_schedule_field': 'true', 'attempt_number': 'x', 'delay_minutes': '5'},
    {'setting_value': '3'},
    {'setting_key': 'rate_limit_login', 'setting_type': 'string', 'setting_value': 'broken'},
    {'setting_key': 'anything_else', 'setting_value': '1'},
    {'setting_key': 'recaptcha_minimum_score', 'setting_type': 'float', 'setting_value': '2'},
    {'setting_key': 'recaptcha_minimum_score', 'setting_type': 'float', 'setting_value': 'high'},
    {'setting_key': 'recaptcha_enabled', 'setting_type': 'bool', 'setting_value': 'maybe'},
    {'setting_key': 'password_policy', 'setting_type': 'json', 'min_length_field': 'true', 'setting_value': 'abc'},
], ids=lambda fields: '-'.join(f'{k}={v}' for k, v in fields.items() if k not in ('setting_type',)))
def test_a_malformed_submission_changes_nothing(site, fields):
    store(site, CUSTOM_ROW)
    admin = assert_signed_in(site, ADMIN)
    before = {key: stored(site, key) for key in ('rate_limit_login', 'recaptcha_minimum_score', 'recaptcha_enabled',
                                               'password_policy', 'anything_else')}
    response = save(admin, **fields)
    assert response.status_code == 302
    assert 'Nada foi alterado.' in admin.get(response.location).get_data(as_text=True)
    assert {key: stored(site, key) for key in before} == before
    assert_signed_in(site, PROFESSIONAL)


@pytest.mark.parametrize('who', [None, PROFESSIONAL])
def test_only_administrators_can_change_settings(site, who):
    store(site, STAGING_ROW)
    client = assert_signed_in(site, who) if who else site.test_client()
    response = save(client, setting_value='9', free_attempts_field='true')
    assert response.status_code == 302 and '/admin' not in response.location
    assert stored(site) == STAGING_ROW


def test_saving_a_password_policy_field_keeps_the_other_fields(site):
    admin = assert_signed_in(site, ADMIN)
    assert save(admin, setting_key='password_policy', min_length_field='true', setting_value='10').status_code == 302
    assert json.loads(stored(site, 'password_policy')) == {
        'min_length': 10, 'max_length': 128, 'requires_uppercase': True, 'requires_lowercase': True,
        'requires_number': True, 'requires_special': True}
    assert save(admin, setting_key='password_policy', requires_special_field='true', setting_value='false').status_code == 302
    assert json.loads(stored(site, 'password_policy'))['min_length'] == 10
    assert json.loads(stored(site, 'password_policy'))['requires_special'] is False


@pytest.mark.parametrize('row, healthy', [
    (None, True), (STAGING_ROW, True), (CUSTOM_ROW, True),
    ('{"free_attempts": "four", "delay_schedule": {"5": 1}}', False),
    ('{"delay_schedule": {}}', False),
    ('{"delay_schedule": {"five": 1}}', False),
    ('not json at all', False),
    ('[4, 5]', False),
])
def test_health_reports_whether_the_stored_settings_can_be_read(site, row, healthy):
    store(site, row)
    site.config['TESTING'] = False
    try:
        response = site.test_client().get('/health')
    finally:
        site.config['TESTING'] = True
    assert response.status_code == (200 if healthy else 503)
    assert set(response.get_json()) <= {'status', 'timestamp', 'version'}
    assert 'four' not in response.get_data(as_text=True)
    if not healthy:
        # Login still works on the defaults for the field it cannot read.
        assert_signed_in(site, PROFESSIONAL)


# ---- CAPTCHA before the password, once protection is active ----
# Google's verification is replaced by these answers, so the tests decide every score and failure. A token reads
# "pass:<score>:<action>:<unique>"; Google accepts each token once, as the real service does.

class FakeGoogle:
    def __init__(self):
        self.used, self.lock, self.calls = set(), threading.Lock(), 0

    def __call__(self, url, data, timeout):
        token = data['response']
        with self.lock:
            self.calls += 1
            reused = token in self.used
            self.used.add(token)
        if token == 'outage':
            raise requests.exceptions.ConnectionError('Google unreachable')
        if token == 'bad-gateway':
            return Answer(None)
        if reused:
            return Answer({'success': False, 'error-codes': ['timeout-or-duplicate']})
        if token.startswith('pass:'):
            _, score, action, _ = token.split(':')
            return Answer({'success': True, 'score': float(score), 'action': action})
        return Answer({'success': False, 'error-codes': ['invalid-input-response']})


class Answer:
    def __init__(self, body):
        self.body = body

    def json(self):
        if self.body is None:
            raise json.JSONDecodeError('not JSON', '<html>', 0)
        return self.body


TOKENS = iter(range(10 ** 6))
REFUSED = 'Falha na verificação de segurança. Tente novamente.'


def token(score=0.9, action='login'):
    return f'pass:{score}:{action}:{next(TOKENS)}'


@pytest.fixture
def google(site):
    site.config.update(RECAPTCHA_SITE_KEY='synthetic-site-key', RECAPTCHA_SECRET_KEY='synthetic-secret')
    # reCAPTCHA is off unless an administrator turns it on: these tests run with it on.
    store(site, 'true', key='recaptcha_enabled', setting_type='bool')
    fake = FakeGoogle()
    try:
        with patch('app.blueprints.auth.utils.requests.post', side_effect=fake):
            yield fake
    finally:
        site.config.update(RECAPTCHA_SITE_KEY=None, RECAPTCHA_SECRET_KEY=None)


def submit(site, email, password=PASSWORD, captcha=None):
    client = site.test_client()
    data = {'email': email, 'password': password}
    if captcha:
        data['recaptcha_token'] = captcha
    response = client.post('/login', data=data)
    return client, response


def signed_in(response):
    return response.status_code == 302 and response.location.endswith('/home/')


def failures(site, email=PROFESSIONAL):
    with site.app_context():
        rows = db.session.execute(text('SELECT attempt_count, attempted_at FROM security_attempts WHERE email = :email '
                                       'ORDER BY attempt_count'), {'email': email}).all()
        db.session.remove()
    return [tuple(row) for row in rows]


def reach_threshold(site, clock, email=PROFESSIONAL):
    """The default threshold (5): four wrong passwords make the next attempt need the CAPTCHA."""
    for _ in range(4):
        clock['value'] += timedelta(seconds=1)
        _, response = submit(site, email, 'wrong-password')
        assert response.status_code == 200
    assert attempts(site, email)['requires_captcha']


def test_before_the_threshold_no_captcha_is_asked(site, clock, google):
    for _ in range(3):
        clock['value'] += timedelta(seconds=1)
        submit(site, PROFESSIONAL, 'wrong-password')
    _, response = submit(site, PROFESSIONAL)
    assert signed_in(response) and google.calls == 0
    _, response = submit(site, ADMIN)
    assert signed_in(response)


@pytest.mark.parametrize('captcha', [None, 'invalid-token', 'reused', token(action='forgot_password'), token(score=0.4)],
                         ids=['missing', 'invalid', 'reused', 'other-action', 'score-below-minimum'])
def test_past_the_threshold_a_right_password_without_a_passing_captcha_is_refused_unchecked(site, clock, google, captcha):
    reach_threshold(site, clock)
    if captcha == 'reused':
        # Google has already answered for this token once.
        captcha = token()
        google.used.add(captcha)
    before = failures(site)
    with patch.object(User, 'check_password', autospec=True, side_effect=User.check_password) as checked:
        _, response = submit(site, PROFESSIONAL, captcha=captcha)
    assert response.status_code == 200 and REFUSED in response.get_data(as_text=True)
    assert PASSWORD not in response.get_data(as_text=True)
    assert checked.call_count == 0, 'the password must not be checked without a passing CAPTCHA'
    # Nothing is recorded: no new failure, no new or longer delay.
    assert failures(site) == before
    # The refusal page loads the CAPTCHA, so the next submission gets a fresh token and signs in.
    assert 'data-requires-captcha="true"' in response.get_data(as_text=True)
    _, response = submit(site, PROFESSIONAL, captcha=token())
    assert signed_in(response)


def test_the_stored_permissive_minimum_score_is_used_and_an_equal_score_passes(site, clock, google):
    store(site, '0.1', key='recaptcha_minimum_score')
    with site.app_context():
        db.session.execute(text("UPDATE security_settings SET setting_type = 'float' WHERE setting_key = 'recaptcha_minimum_score'"))
        db.session.commit()
        db.session.remove()
    reach_threshold(site, clock)
    assert REFUSED in submit(site, PROFESSIONAL, captcha=token(score=0.09))[1].get_data(as_text=True)
    assert signed_in(submit(site, PROFESSIONAL, captcha=token(score=0.1))[1])
    reach_threshold(site, clock, OTHER)
    # 0.3 is below the configuration's own default (0.5) but above the stored 0.1.
    assert signed_in(submit(site, OTHER, captcha=token(score=0.3))[1])


def test_a_score_at_the_default_minimum_passes(site, clock, google):
    reach_threshold(site, clock)
    assert signed_in(submit(site, PROFESSIONAL, captcha=token(score=0.5))[1])


@pytest.mark.parametrize('captcha', ['outage', 'bad-gateway'])
def test_google_unavailable_lets_the_password_decide(site, clock, google, captcha):
    reach_threshold(site, clock)
    assert REFUSED not in submit(site, PROFESSIONAL, 'wrong-password', captcha=captcha)[1].get_data(as_text=True)
    # That wrong password started the first delay; once it has passed, the right password signs in.
    clock['value'] += timedelta(minutes=1, seconds=1)
    assert signed_in(submit(site, PROFESSIONAL, captcha=captcha)[1])


def test_during_a_delay_only_the_countdown_answers_and_after_it_the_right_password_signs_in(site, clock, google):
    reach_threshold(site, clock)
    clock['value'] += timedelta(seconds=1)
    _, response = submit(site, PROFESSIONAL, 'wrong-password', captcha=token())
    assert COOLDOWN in response.get_data(as_text=True)
    delay = attempts(site, PROFESSIONAL)
    assert delay['is_in_cooldown'] and delay['requires_captcha']
    before = failures(site)
    # A wrong password with a passing CAPTCHA is still refused by the delay, and not recorded.
    assert COOLDOWN in submit(site, PROFESSIONAL, 'wrong-password', captcha=token())[1].get_data(as_text=True)
    # The right password with a failed or a passing CAPTCHA gets the countdown too: nothing recorded, the end unchanged.
    for captcha in ('invalid-token', token()):
        assert COOLDOWN in submit(site, PROFESSIONAL, captcha=captcha)[1].get_data(as_text=True)
    assert failures(site) == before
    assert attempts(site, PROFESSIONAL)['remaining_seconds'] == delay['remaining_seconds']
    # Another account is not affected.
    assert signed_in(submit(site, OTHER)[1])
    # After the delay, the right password with a passing CAPTCHA signs in.
    clock['value'] += timedelta(minutes=1, seconds=1)
    assert signed_in(submit(site, PROFESSIONAL, captcha=token())[1])
    assert failures(site) == []


def test_a_threshold_above_the_free_attempts_is_reached(site, clock, google):
    store(site, '{"free_attempts": 2, "delay_schedule": {"3": 1}, "captcha_threshold": 4}')
    for _ in range(3):
        clock['value'] += timedelta(seconds=1)
        submit(site, PROFESSIONAL, 'wrong-password', captcha=token())
    # The delay ends; the three failures of the hour still count towards the threshold.
    clock['value'] += timedelta(minutes=1, seconds=1)
    info = attempts(site, PROFESSIONAL)
    assert not info['is_in_cooldown'] and info['requires_captcha']
    assert REFUSED in submit(site, PROFESSIONAL)[1].get_data(as_text=True)
    assert signed_in(submit(site, PROFESSIONAL, captcha=token())[1])


def test_an_administrator_clearing_the_attempts_restores_login_without_captcha(site, clock, google):
    reach_threshold(site, clock)
    admin = submit(site, ADMIN)[0]
    response = admin.post('/admin/security/clear-attempts', data={'email': PROFESSIONAL})
    assert response.status_code == 302 and failures(site) == []
    assert signed_in(submit(site, PROFESSIONAL)[1])


def test_with_recaptcha_disabled_the_password_decides_as_before(site, clock, google):
    with site.app_context():
        db.session.execute(text("UPDATE security_settings SET setting_value = 'false' WHERE setting_key = 'recaptcha_enabled'"))
        db.session.commit()
        db.session.remove()
    for _ in range(4):
        clock['value'] += timedelta(seconds=1)
        submit(site, PROFESSIONAL, 'wrong-password')
    assert not attempts(site, PROFESSIONAL)['requires_captcha']
    assert signed_in(submit(site, PROFESSIONAL)[1]) and google.calls == 0


def test_a_clinic_signs_in_at_once_while_one_account_is_protected(site, clock, google):
    reach_threshold(site, clock)
    with ThreadPoolExecutor(max_workers=6) as pool:
        clinic = list(pool.map(lambda email: signed_in(submit(site, email)[1]), CLINIC))
        # Concurrent guesses at the protected account, each without a passing CAPTCHA: none is checked or recorded.
        before = failures(site)
        guesses = list(pool.map(lambda _: submit(site, PROFESSIONAL, captcha='invalid-token')[1].get_data(as_text=True), range(8)))
    assert all(clinic)
    assert all(REFUSED in page for page in guesses)
    assert failures(site) == before


def test_one_token_sent_concurrently_signs_in_at_most_once(site, clock, google):
    reach_threshold(site, clock)
    shared = token()
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: signed_in(submit(site, PROFESSIONAL, captcha=shared)[1]), range(5)))
    assert results.count(True) == 1


# ---- Free login attempts: 4 to 20 when an administrator saves; stored values below 4 still apply ----

@pytest.mark.parametrize('value', ['0', '1', '2', '3', '21', '3.5', 'abc', ''])
def test_free_login_attempts_outside_4_to_20_are_refused_and_change_nothing(site, value):
    store(site, CUSTOM_ROW)
    admin = assert_signed_in(site, ADMIN)
    # A direct request, without the panel's form validation.
    response = save(admin, setting_value=value, free_attempts_field='true')
    assert 'Nada foi alterado.' in admin.get(response.location).get_data(as_text=True)
    assert stored(site) == CUSTOM_ROW
    assert_signed_in(site, PROFESSIONAL)


@pytest.mark.parametrize('value', [4, 20])
def test_free_login_attempts_of_4_and_20_are_saved_and_login_works(site, value):
    store(site, STAGING_ROW)
    admin = assert_signed_in(site, ADMIN)
    assert save(admin, setting_value=str(value), free_attempts_field='true').status_code == 302
    assert json.loads(stored(site))['free_attempts'] == value
    assert_signed_in(site, PROFESSIONAL)
    assert_signed_in(site, ADMIN)


def test_the_panel_field_asks_for_4_to_20(site):
    page = assert_signed_in(site, ADMIN).get('/admin/seguranca').get_data(as_text=True)
    # The login form comes first; its number input is the last one before its free_attempts_field marker.
    login_field = page.split('name="free_attempts_field"', 1)[0].rsplit('<input type="number"', 1)[1]
    assert 'min="4"' in login_field and 'max="20"' in login_field


def test_a_stored_value_below_4_still_applies_and_other_settings_stay_editable(site, clock):
    row = '{"free_attempts": 2, "delay_schedule": {"3": 1}, "captcha_threshold": 5}'
    store(site, row)
    for _ in range(2):
        assert COOLDOWN not in fail(site, clock)
    assert COOLDOWN in fail(site, clock)
    admin = assert_signed_in(site, ADMIN)
    assert save(admin, setting_value='6', captcha_threshold_field='true').status_code == 302
    assert json.loads(stored(site)) == {'free_attempts': 2, 'delay_schedule': {'3': 1}, 'captcha_threshold': 6,
                                        'session_key': 'login_attempts'}
    assert save(admin, delay_schedule_field='true', attempt_number='3', delay_minutes='2').status_code == 302
    assert json.loads(stored(site))['free_attempts'] == 2


@pytest.mark.parametrize('free', [4, 6])
def test_login_messages_follow_the_configured_attempts_and_delay(site, clock, free):
    store(site, json.dumps({'free_attempts': free, 'delay_schedule': {str(free + 1): 7}, 'captcha_threshold': 20}))
    for remaining in range(free, 0, -1):
        page = fail(site, clock)
        word = 'tentativa' if remaining == 1 else 'tentativas'
        assert f'Restam {remaining} {word}.' in page and COOLDOWN not in page
    # The next failure starts the configured delay; the countdown shows exactly it.
    page = fail(site, clock)
    assert COOLDOWN in page
    assert 'data-remaining-minutes="7"' in page and 'data-remaining-seconds="0"' in page
    assert '<span id="countdown">7:00</span>' in page
    clock['value'] += timedelta(minutes=7, seconds=1)
    assert not attempts(site, PROFESSIONAL)['is_in_cooldown']
    assert_signed_in(site, PROFESSIONAL)


@pytest.mark.parametrize('key', ['rate_limit_login', 'rate_limit_forgot_password'])
def test_a_stored_captcha_threshold_of_1_is_shown_as_2_and_the_row_is_preserved(site, key):
    row = '{"free_attempts": 5, "delay_schedule": {"6": 1}, "captcha_threshold": 1}'
    store(site, row, key=key)
    admin = assert_signed_in(site, ADMIN)
    assert stored(site, key) == row

    def threshold_field():
        page = admin.get('/admin/seguranca').get_data(as_text=True)
        # The login form comes first; each number input is the last one before its captcha_threshold_field marker.
        part = page.split('name="captcha_threshold_field"')[0 if key == 'rate_limit_login' else 1]
        return part.rsplit('<input type="number"', 1)[1]
    assert 'value="2"' in threshold_field() and 'min="2"' in threshold_field() and 'max="20"' in threshold_field()
    # A direct request, without the panel's form validation.
    for value in ('1', '0', '21'):
        response = save(admin, setting_key=key, setting_value=value, captcha_threshold_field='true')
        assert 'Nada foi alterado.' in admin.get(response.location).get_data(as_text=True)
        assert stored(site, key) == row
    # Saving another field keeps the stored threshold; saving the threshold itself replaces it.
    save(admin, setting_key=key, setting_value='6', free_attempts_field='true')
    saved = json.loads(stored(site, key))
    assert (saved['free_attempts'], saved['captcha_threshold']) == (6, 1)
    save(admin, setting_key=key, setting_value='2', captcha_threshold_field='true')
    assert json.loads(stored(site, key))['captcha_threshold'] == 2
