"""Parallel login and forgot-password requests on MySQL: the account's row lock makes the second request wait and see the
first one's failure, so a cooldown cannot be passed by sending requests together. Unknown emails take no lock.
Run against the disposable MySQL test container, never a production URL (BMH_TEST_MYSQL_PORT=<loopback port>).
"""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL

import importlib

from app import create_app
from app.extensions import db
from app.models import SecurityAttempt, User
from app.services.time_service import TimeService
from config import ProductionConfig

pytestmark = [pytest.mark.needs_mysql,
              pytest.mark.skipif(not os.getenv('BMH_TEST_MYSQL_PORT'), reason='Requires disposable MySQL test port')]

NOW = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
EMAIL = 'parallel@example.test'
PASSWORD = 'Parallel-Pass-123!'


@pytest.fixture(scope='module')
def mysql_app():
    url = URL.create('mysql+pymysql', username='bmh_test', password='synthetic-test-user', host='127.0.0.1',
                     port=int(os.environ['BMH_TEST_MYSQL_PORT']), database='bmh_cooldown_test')
    application = create_app({
        'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'SQLALCHEMY_DATABASE_URI': url,
        'SQLALCHEMY_ENGINE_OPTIONS': ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS, 'SQLALCHEMY_TRACK_MODIFICATIONS': False,
        'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False, 'SESSION_SQLALCHEMY_TABLE': 'concurrency_test_sessions',
        'CACHE_TYPE': 'NullCache', 'RATELIMIT_ENABLED': False, 'WTF_CSRF_ENABLED': False,
    })
    with application.app_context():
        db.drop_all()
        db.create_all()
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


@pytest.fixture
def site(mysql_app, monkeypatch):
    monkeypatch.setattr(TimeService, 'get_current_utc', staticmethod(lambda: NOW))
    with mysql_app.app_context():
        for table in ('security_attempts', 'password_reset_tokens', 'email_verification_tokens', 'user'):
            db.session.execute(text(f'DELETE FROM `{table}`'))
        user = User(email=EMAIL, full_name='Parallel User', cpf='401.002.009-15', is_confirmed=True)
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.commit()
        db.session.remove()
    return mysql_app


@pytest.fixture(params=['captcha off', 'captcha on'])
def mode(request, site, monkeypatch):
    """Both modes: off (the default) and turned on in the Security panel, with Google answering a passing score."""
    from app.models import SecuritySettings
    if request.param == 'captcha on':
        utils = importlib.import_module('app.services.auth_helpers')
        monkeypatch.setitem(site.config, 'RECAPTCHA_SITE_KEY', 'synthetic-site-key')
        monkeypatch.setitem(site.config, 'RECAPTCHA_SECRET_KEY', 'synthetic-secret')

        def google(url, data, timeout):
            body = {'success': True, 'score': 0.9, 'action': data_action[0]}
            return type('Response', (), {'json': lambda self: body})()
        monkeypatch.setattr(utils.requests, 'post', google)
        with site.app_context():
            SecuritySettings.set_setting('recaptcha_enabled', True, 'bool')
            db.session.remove()
    yield request.param
    with site.app_context():
        SecuritySettings.query.filter_by(setting_key='recaptcha_enabled').delete()
        db.session.commit()
        db.session.remove()


data_action = ['login']


def failures(app, email, minutes_ago, count):
    with app.app_context():
        for n in range(count):
            db.session.add(SecurityAttempt(email=email, attempt_type='login', attempt_count=n + 1,
                                           attempted_at=(NOW - timedelta(minutes=minutes_ago)).replace(tzinfo=None)))
        db.session.commit()
        db.session.remove()


def rows(app, email, attempt_type='login'):
    with app.app_context():
        count = SecurityAttempt.query.filter_by(email=email, attempt_type=attempt_type).count()
        db.session.remove()
        return count


def together(app, read_name, send):
    """Both requests read the account's failures before either goes on, as when they arrive at the same moment."""
    auth_service = importlib.import_module('app.services.auth_service')
    barrier = threading.Barrier(2, timeout=10)
    first_read = threading.local()
    original = getattr(auth_service, read_name)

    def read(email):
        state = original(email)
        if not getattr(first_read, 'done', False):
            first_read.done = True
            barrier.wait()
        return state

    def run(_):
        with app.test_client() as client:
            return send(client)

    with patch.object(auth_service, read_name, read), ThreadPoolExecutor(2) as pool:
        return list(pool.map(run, range(2)))


def test_parallel_wrong_passwords_at_the_end_of_a_cooldown_record_one_failure(site, mode):
    failures(site, EMAIL, minutes_ago=2, count=5)  # the 1-minute cooldown has ended
    responses = together(site, 'get_login_attempts_db',
                         lambda client: client.post('/login', data={'email': EMAIL, 'password': 'wrong', 'recaptcha_token': 'token'}))
    assert all(response.status_code == 200 for response in responses)
    assert rows(site, EMAIL) == 6
    assert all('Muitas tentativas' in response.get_data(as_text=True) for response in responses)


def test_a_parallel_right_password_waits_for_the_wrong_one_and_meets_its_cooldown(site, mode):
    failures(site, EMAIL, minutes_ago=2, count=5)
    passwords = iter(['wrong', PASSWORD])
    lock = threading.Lock()

    def send(client):
        with lock:
            password = next(passwords)
        return client.post('/login', data={'email': EMAIL, 'password': password, 'recaptcha_token': 'token'})

    responses = together(site, 'get_login_attempts_db', send)
    # Whichever ran first, the other saw its result. Wrong first: its failure starts a cooldown, which the right
    # password then meets. Right first: it signs in and clears the history, and the wrong one starts a new history.
    signed_in = [response.status_code == 302 for response in responses]
    assert (rows(site, EMAIL), sum(signed_in)) in ((6, 0), (1, 1))


def test_the_lock_is_released_after_each_answer(site):
    failures(site, EMAIL, minutes_ago=2, count=5)
    together(site, 'get_login_attempts_db', lambda client: client.post('/login', data={'email': EMAIL, 'password': 'wrong'}))
    started = time.monotonic()
    with site.test_client() as client, patch.object(importlib.import_module('app.services.auth_service'), 'send_reset_email'):
        client.post('/login', data={'email': EMAIL, 'password': 'wrong'})
        assert client.post('/esqueci-senha', data={'email': EMAIL}).status_code == 200
    assert time.monotonic() - started < 5


def test_unknown_emails_take_no_lock_and_answer_like_known_ones(site):
    unknown = 'nobody@example.test'
    responses = together(site, 'get_login_attempts_db',
                         lambda client: client.post('/login', data={'email': unknown, 'password': 'wrong'}))
    # No row to lock: both are counted (neither can guess a password), and the answers match a known email's.
    assert rows(site, unknown) == 2
    assert all('E-mail ou senha inválidos' in response.get_data(as_text=True) for response in responses)


def test_parallel_password_reset_requests_send_one_email(site, mode):
    data_action[0] = 'forgot_password'
    with patch.object(importlib.import_module('app.services.auth_service'), 'send_reset_email') as sent:
        together(site, 'get_reset_attempts_db',
                 lambda client: client.post('/esqueci-senha', data={'email': EMAIL, 'recaptcha_token': 'token'}))
    data_action[0] = 'login'
    assert sent.call_count == 1
    assert rows(site, EMAIL, 'forgot_password') == 1


@pytest.mark.parametrize('clearing', ['works', 'fails'])
def test_a_password_reset_and_its_cleared_failures_are_saved_together(site, monkeypatch, clearing):
    from app.services.auth_helpers import generate_reset_token
    failures(site, EMAIL, minutes_ago=0, count=5)
    with site.app_context():
        token = generate_reset_token(User.query.filter_by(email=EMAIL).first())
        db.session.remove()
    service = importlib.import_module('app.services.auth_service')
    if clearing == 'fails':
        def broken(email):
            SecurityAttempt.query.filter_by(email=email, attempt_type='login').delete()
            raise RuntimeError('database unavailable')
        monkeypatch.setattr(service, 'clear_login_attempts_db', broken)
    with site.test_client() as client:
        client.post(f'/redefinir-senha/{token}', data={'password': 'Reset-Pass-456!', 'confirm_password': 'Reset-Pass-456!'})
    with site.app_context():
        user = User.query.filter_by(email=EMAIL).first()
        saved = user.check_password('Reset-Pass-456!'), user.check_password(PASSWORD)
        db.session.remove()
    if clearing == 'works':
        assert saved == (True, False) and rows(site, EMAIL) == 0
    else:
        assert saved == (False, True) and rows(site, EMAIL) == 5
