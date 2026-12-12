"""Login protection settings against the real MySQL: stored rows as they exist in real databases, admin saves, then login.

Run against the disposable MySQL test container, never a production URL (BMH_TEST_MYSQL_PORT=<loopback port>).
The clock is controlled, so delays and the one-hour expiry are checked without waiting.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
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
        for index, (email, admin) in enumerate(((PROFESSIONAL, False), (OTHER, False), (ADMIN, True)), 1):
            user = User(email=email, full_name=f'Synthetic User {index}', cpf=f'3000000000{index}',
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


def store(site, row, key='rate_limit_login'):
    """Put a row exactly as a real database holds it, bypassing the application."""
    if row is None:
        return
    with site.app_context():
        db.session.execute(text('INSERT INTO security_settings (setting_key, setting_value, setting_type, updated_at) '
                                'VALUES (:key, :value, :type, :now)'),
                           {'key': key, 'value': row, 'type': 'json', 'now': START.replace(tzinfo=None)})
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
    # A colleague on the same address is not affected, and the owner's right password still works.
    assert not attempts(site, OTHER)['has_recent_request']
    assert_signed_in(site, OTHER)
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
    assert save(admin, setting_value='0', free_attempts_field='true').status_code == 302
    assert json.loads(stored(site))['free_attempts'] == 0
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
