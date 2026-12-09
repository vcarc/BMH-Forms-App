"""The existing per-address limit on code verification, against the disposable Redis service and when it is unreachable.

BMH_TEST_REDIS_PORT=<loopback port> python -m unittest tests.integration.infrastructure.test_otp_ip_limit_redis -v
Loopback only, fixed synthetic credentials, only this test's own keys; production limiter settings.
"""
import os
import socket
import tempfile
import unittest
from datetime import timedelta
from uuid import uuid4

from redis import Redis

from app import create_app
from app.extensions import db, limiter
from app.models import FormResult, OTPCode
from app.services.time_service import TimeService

try:
    import pytest
    pytestmark = pytest.mark.needs_redis
except ImportError:
    pass

AJAX = {'X-Requested-With': 'XMLHttpRequest'}


def closed_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


@unittest.skipUnless(os.getenv('BMH_TEST_REDIS_PORT'), 'Requires disposable Redis test service')
class TestVerificationLimitPerAddress(unittest.TestCase):
    def setUp(self):
        self.url = f"redis://bmh:synthetic-test-redis@127.0.0.1:{int(os.environ['BMH_TEST_REDIS_PORT'])}/15"
        self.prefix = 'bmh-test-' + uuid4().hex
        self.redis = Redis.from_url(self.url, socket_connect_timeout=1, socket_timeout=1)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        keys = list(self.redis.scan_iter(match='*' + self.prefix + '*'))
        if keys:
            self.redis.delete(*keys)
        self.redis.close()
        self.directory.cleanup()

    def make_app(self, storage_url):
        # The shared limiter keeps the storage and prefix of its first initialisation: forget them so this application
        # really uses the storage under test.
        limiter._storage_uri, limiter._key_prefix, limiter._storage_options = None, '', {}
        app = create_app({
            'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + os.path.join(self.directory.name, 'otp.sqlite'),
            'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False,
            'SESSION_SQLALCHEMY_TABLE': 'sessions_' + uuid4().hex[:12], 'CACHE_TYPE': 'NullCache',
            'RATELIMIT_ENABLED': True, 'RATELIMIT_STORAGE_URI': storage_url, 'RATELIMIT_KEY_PREFIX': self.prefix,
            'RATELIMIT_SWALLOW_ERRORS': True, 'RATELIMIT_IN_MEMORY_FALLBACK_ENABLED': True,
            'RATELIMIT_STORAGE_OPTIONS': {'socket_connect_timeout': 1, 'socket_timeout': 1},
        })
        with app.app_context():
            db.create_all()
            self.share, self.email = uuid4().hex, f'{uuid4().hex}@example.test'
            db.session.add(FormResult(form_name='form1', user_identifier=self.email, share_id=self.share,
                                      recipient_email=self.email, submission_status='completed'))
            db.session.add(OTPCode(share_id=self.share, email=self.email, code='004321',
                                   expires_at=TimeService.get_current_utc() + timedelta(minutes=10)))
            db.session.commit()
        return app

    def attempt(self, app, ip, code='000000'):
        return app.test_client().post(f'/verify-share/{self.share}', data={'email': self.email, 'otp': code},
                                      headers=AJAX, environ_base={'REMOTE_ADDR': ip}).status_code

    def test_ten_attempts_a_minute_per_address_with_the_counter_in_redis(self):
        app = self.make_app(self.url)
        self.assertEqual([self.attempt(app, '198.51.100.7') for _ in range(10)], [400] * 10)
        self.assertEqual(self.attempt(app, '198.51.100.7'), 429)
        self.assertEqual(self.attempt(app, '198.51.100.8'), 400)          # another address has its own budget
        self.assertTrue(list(self.redis.scan_iter(match='*' + self.prefix + '*')))

    def test_the_same_limit_still_applies_through_the_in_memory_fallback_when_redis_is_unreachable(self):
        app = self.make_app(f'redis://bmh:synthetic-test-redis@127.0.0.1:{closed_port()}/15')
        self.assertEqual([self.attempt(app, '198.51.100.7') for _ in range(10)], [400] * 10)   # no error page
        self.assertEqual(self.attempt(app, '198.51.100.7'), 429)
        self.assertEqual(self.attempt(app, '198.51.100.8', code='004321'), 302)  # legitimate access is not blocked
