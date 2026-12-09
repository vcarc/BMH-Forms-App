"""Administrator cache clearing against the disposable Redis service: only the intended keys are removed.

BMH_TEST_REDIS_PORT=<loopback port> python -m unittest tests.integration.infrastructure.test_cache_clearing_redis -v
Loopback only, fixed synthetic credentials, only this test's own keys; no FLUSHDB/FLUSHALL by the test.
"""
import os
import socket
import tempfile
import unittest
from uuid import uuid4

from redis import Redis

from app import create_app
from app.extensions import cache, db, limiter
from app.models import User

try:
    import pytest
    pytestmark = pytest.mark.needs_redis
except ImportError:
    pass


def closed_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


@unittest.skipUnless(os.getenv('BMH_TEST_REDIS_PORT'), 'Requires disposable Redis test service')
class TestCacheClearingKeepsUnrelatedKeys(unittest.TestCase):
    def setUp(self):
        self.port = int(os.environ['BMH_TEST_REDIS_PORT'])
        self.url = f'redis://bmh:synthetic-test-redis@127.0.0.1:{self.port}/15'
        self.prefix = 'bmh-test-' + uuid4().hex + ':'
        self.redis = Redis.from_url(self.url, socket_connect_timeout=1, socket_timeout=1)
        self.addCleanup(self.cleanup)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = self.make_app(self.url)
        self.unrelated = self.prefix + 'unrelated-application-key'
        self.redis.set(self.unrelated, 'keep me')

    def cleanup(self):
        keys = list(self.redis.scan_iter(match='*' + self.prefix + '*'))
        if keys:
            self.redis.delete(*keys)
        self.redis.close()

    def make_app(self, redis_url):
        limiter._storage_uri, limiter._key_prefix, limiter._storage_options = None, '', {}
        app = create_app({
            'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + os.path.join(self.directory.name, 'cache.sqlite'),
            'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False,
            'SESSION_SQLALCHEMY_TABLE': 'sessions_' + uuid4().hex[:12],
            'CACHE_TYPE': 'RedisCache', 'CACHE_REDIS_URL': redis_url, 'CACHE_KEY_PREFIX': self.prefix + 'cache:',
            'CACHE_DEFAULT_TIMEOUT': 300,
            'RATELIMIT_ENABLED': True, 'RATELIMIT_STORAGE_URI': redis_url, 'RATELIMIT_KEY_PREFIX': self.prefix + 'limits',
            'RATELIMIT_SWALLOW_ERRORS': True, 'RATELIMIT_IN_MEMORY_FALLBACK_ENABLED': True,
            'RATELIMIT_STORAGE_OPTIONS': {'socket_connect_timeout': 1, 'socket_timeout': 1},
        })
        with app.app_context():
            db.create_all()
            admin = User(email=f'{uuid4().hex}@example.test', cpf=uuid4().hex[:11], full_name='Synthetic Admin',
                         is_confirmed=True, is_admin=True)
            admin.set_password('synthetic-valid-password')
            db.session.add(admin)
            db.session.commit()
            app.admin_identity = (admin.id, admin.email)
        return app

    def admin_client(self, app=None):
        app = app or self.app
        client = app.test_client()
        with client.session_transaction() as session:
            session['user_id'], session['user_email'] = app.admin_identity
            session['is_admin'] = True
        return client

    def populate(self):
        with self.app.app_context():
            cache.set('get_cached_patients_data', {'patients': 3})
            cache.set('members_all_data', {'members': 2})
            cache.set('form_questions_form1', {'q': 1})
        # A real rate-limit counter, made by a real request.
        self.app.test_client().post('/verify-share/unknown', data={'email': 'a@example.test', 'otp': '000000'})
        counters = [k for k in self.redis.scan_iter(match='*' + self.prefix + 'limits*')]
        self.assertTrue(counters)
        return counters

    def cache_keys(self):
        return sorted(k.decode() for k in self.redis.scan_iter(match=self.prefix + 'cache:*'))

    def row_counts(self):
        with self.app.app_context():
            return User.query.count()

    def test_unsupported_targets_leave_every_key_and_counter_in_place(self):
        counters = self.populate()
        before = (self.cache_keys(), self.row_counts())
        self.assertEqual(len(before[0]), 3)
        client = self.admin_client()
        for path in ('/admin/cache/clear/component/unknown_component', '/admin/cache/clear/component/MEMBERS',
                     '/admin/cache/clear/url/nao-existe'):
            self.assertEqual(client.post(path).status_code, 400, path)
        self.assertEqual((self.cache_keys(), self.row_counts()), before)
        self.assertEqual(self.redis.get(self.unrelated), b'keep me')
        self.assertTrue(all(self.redis.exists(c) for c in counters))

    def test_a_supported_component_removes_only_its_own_cache_entry(self):
        counters = self.populate()
        client = self.admin_client()
        self.assertEqual(client.post('/admin/cache/clear/component/patients').status_code, 200)
        keys = self.cache_keys()
        self.assertFalse(any(k.endswith('get_cached_patients_data') for k in keys), keys)
        self.assertEqual(len(keys), 2)                       # the other cached entries are untouched
        self.assertEqual(self.redis.get(self.unrelated), b'keep me')
        self.assertTrue(all(self.redis.exists(c) for c in counters))

    def test_clear_all_removes_cache_entries_but_not_rate_limit_counters_or_foreign_keys(self):
        counters = self.populate()
        self.assertEqual(self.admin_client().post('/admin/cache/clear/all').status_code, 200)
        self.assertEqual(self.cache_keys(), [])
        self.assertEqual(self.redis.get(self.unrelated), b'keep me')
        self.assertTrue(all(self.redis.exists(c) for c in counters))

    def test_stats_report_the_real_redis(self):
        self.populate()
        response = self.admin_client().get('/admin/cache/stats')
        self.assertEqual(response.status_code, 200)
        self.assertIn('keys_count', response.get_data(as_text=True))

    def assert_no_infrastructure_details(self, response):
        text = response.get_data(as_text=True)
        for detail in ('Traceback', 'Connection refused', '127.0.0.1', 'redis://', 'synthetic-test-redis'):
            self.assertNotIn(detail, text)

    def test_with_redis_unreachable_every_clear_that_needs_it_says_so_and_nothing_else_changes(self):
        app = self.make_app(f'redis://bmh:synthetic-test-redis@127.0.0.1:{closed_port()}/15')
        client = self.admin_client(app)
        before = self.row_counts()
        for path in ('/admin/cache/clear/all', '/admin/cache/clear/component/members',
                     '/admin/cache/clear/component/patients', '/admin/cache/clear/component/generated_pdfs',
                     '/admin/cache/clear/url/admin/database-manager'):
            response = client.post(path)
            self.assertEqual(response.status_code, 500, path)             # never a success while nothing was cleared
            self.assertEqual(response.json, {'success': False, 'message': 'Não foi possível limpar o cache. Tente novamente.'})
            self.assert_no_infrastructure_details(response)
        # Targets that have no cache to clear stay the harmless no-ops they always were.
        self.assertEqual(client.post('/admin/cache/clear/component/form_questions').status_code, 200)
        # Statistics say plainly that they are unavailable instead of inventing numbers.
        stats = client.get('/admin/cache/stats')
        self.assertEqual(stats.json['stats'], {'error': 'Não foi possível obter as estatísticas do cache.'})
        self.assert_no_infrastructure_details(stats)
        self.assertEqual(self.redis.get(self.unrelated), b'keep me')
        self.assertEqual(self.row_counts(), before)

    def test_clearing_works_again_when_redis_comes_back(self):
        from redis import Redis as RedisClient
        self.populate()
        client = self.admin_client()
        backend = cache.cache
        working = (backend._write_client, backend._read_client)
        broken = RedisClient(host='127.0.0.1', port=closed_port(), socket_connect_timeout=1, socket_timeout=1)
        backend._write_client = backend._read_client = broken          # the outage
        try:
            self.assertEqual(client.post('/admin/cache/clear/component/patients').status_code, 500)
            self.assertEqual(len(self.cache_keys()), 3)                # nothing was cleared while it was down
        finally:
            backend._write_client, backend._read_client = working      # recovery
        self.assertEqual(client.post('/admin/cache/clear/component/patients').status_code, 200)
        self.assertFalse(any(k.endswith('get_cached_patients_data') for k in self.cache_keys()))
        self.assertEqual(len(self.cache_keys()), 2)
        self.assertEqual(client.get('/admin/cache/stats').status_code, 200)
        self.assertIn('keys_count', client.get('/admin/cache/stats').get_data(as_text=True))
