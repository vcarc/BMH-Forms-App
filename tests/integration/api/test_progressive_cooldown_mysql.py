"""Failure histories and the scheduled cleanup on MySQL, the production engine: naive DATETIME columns, whole-second
timestamps and the grouped delete per email and attempt type.
Run against the disposable MySQL test container, never a production URL (BMH_TEST_MYSQL_PORT=<loopback port>).
"""
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL

from app import create_app
from app.blueprints.auth.utils import get_login_attempts_db, get_reset_attempts_db, record_login_attempt_db
from app.extensions import db
from app.models import SecurityAttempt
from app.services.time_service import TimeService
from config import ProductionConfig

pytestmark = [pytest.mark.needs_mysql,
              pytest.mark.skipif(not os.getenv('BMH_TEST_MYSQL_PORT'), reason='Requires disposable MySQL test port')]

NOW = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)


@pytest.fixture(scope='module')
def mysql_app():
    url = URL.create('mysql+pymysql', username='bmh_test', password='synthetic-test-user', host='127.0.0.1',
                     port=int(os.environ['BMH_TEST_MYSQL_PORT']), database='bmh_cooldown_test')
    application = create_app({
        'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'SQLALCHEMY_DATABASE_URI': url,
        'SQLALCHEMY_ENGINE_OPTIONS': ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS, 'SQLALCHEMY_TRACK_MODIFICATIONS': False,
        'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False, 'SESSION_SQLALCHEMY_TABLE': 'cooldown_test_sessions',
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
def mysql(mysql_app, monkeypatch):
    monkeypatch.setattr(TimeService, 'get_current_utc', staticmethod(lambda: NOW))
    with mysql_app.app_context():
        db.session.execute(text('DELETE FROM security_attempts'))
        db.session.commit()
        yield
        db.session.remove()


def add(email, attempt_type, minutes_ago, number=1):
    db.session.add(SecurityAttempt(email=email, attempt_type=attempt_type, attempt_count=number,
                                   attempted_at=(NOW - timedelta(minutes=minutes_ago)).replace(tzinfo=None)))


def test_cleanup_deletes_ended_histories_per_email_and_type(mysql):
    for email, attempt_type, minutes_ago in [('ended@example.test', 'login', 90), ('ended@example.test', 'login', 70),
                                             ('ended@example.test', 'forgot_password', 30),
                                             ('active@example.test', 'login', 170), ('active@example.test', 'login', 100),
                                             ('active@example.test', 'login', 50), ('other@example.test', 'forgot_password', 61)]:
        add(email, attempt_type, minutes_ago)
    db.session.commit()

    assert SecurityAttempt.cleanup_old_attempts(hours_to_keep=1) == 3

    remaining = sorted((row.email, row.attempt_type) for row in SecurityAttempt.query.all())
    assert remaining == [('active@example.test', 'login')] * 3 + [('ended@example.test', 'forgot_password')]
    # The active history is the uninterrupted run: 50 and 100 minutes ago; the row 170 minutes ago is behind a gap of 70.
    assert get_login_attempts_db('active@example.test')['attempts_count'] == 2
    assert get_reset_attempts_db('ended@example.test')['attempts_count'] == 1


def test_whole_second_timestamps_keep_the_order_of_failures(mysql):
    # MySQL DATETIME keeps whole seconds: failures in the same second are still counted once each, in order.
    for _ in range(6):
        record_login_attempt_db('same-second@example.test')
    rows = SecurityAttempt.query.filter_by(email='same-second@example.test').order_by(SecurityAttempt.id).all()
    assert [row.attempt_count for row in rows] == [1, 2, 3, 4, 5, 6]
    state = get_login_attempts_db('same-second@example.test')
    assert state['is_in_cooldown'] is True and state['delay_minutes'] == 1


def test_a_new_history_replaces_the_rows_of_an_ended_one(mysql):
    for minutes_ago in (130, 125, 120):
        add('returning@example.test', 'login', minutes_ago)
    add('returning@example.test', 'forgot_password', 120)
    db.session.commit()
    record_login_attempt_db('returning@example.test')
    assert [row.attempt_count for row in SecurityAttempt.query.filter_by(email='returning@example.test', attempt_type='login')] == [1]
    assert SecurityAttempt.query.filter_by(email='returning@example.test', attempt_type='forgot_password').count() == 1


def test_a_new_history_never_deletes_a_parallel_requests_fresh_failure(mysql, monkeypatch):
    import app.blueprints.auth.utils as utils
    add('parallel@example.test', 'login', 120)   # an ended history
    add('parallel@example.test', 'login', 0)     # a parallel request's failure, recorded a moment ago
    db.session.commit()
    # This request read the history before that failure existed: it found none and starts a new one.
    monkeypatch.setattr(utils, 'attempt_history', lambda *args: [])
    record_login_attempt_db('parallel@example.test')
    minutes_ago = sorted(round((NOW.replace(tzinfo=None) - row.attempted_at).total_seconds() / 60)
                         for row in SecurityAttempt.query.filter_by(email='parallel@example.test'))
    assert minutes_ago == [0, 0]
