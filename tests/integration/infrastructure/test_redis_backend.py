"""Real Redis tests: loopback only, fixed synthetic credentials, owned keys only.

Set BMH_TEST_REDIS_PORT to the disposable test Redis port. Never accepts a
production hostname, URL or password. No FLUSHDB/FLUSHALL operations are used.
"""
import os
import unittest
from uuid import uuid4

from flask import Flask
from flask_caching import Cache
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from redis import Redis
from redis.exceptions import AuthenticationError

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_redis
except ImportError:
    pass


@unittest.skipUnless(os.getenv('BMH_TEST_REDIS_PORT'), 'Requires disposable Redis test service')
class TestRedisBackend(unittest.TestCase):
    def setUp(self):
        port = int(os.environ['BMH_TEST_REDIS_PORT'])
        self.url = f'redis://bmh:synthetic-test-redis@127.0.0.1:{port}/15'
        self.client = Redis.from_url(self.url, socket_connect_timeout=1, socket_timeout=1)
        self.prefix = 'bmh-test-' + uuid4().hex + ':'
        self.addCleanup(self.cleanup)
        self.assertTrue(self.client.ping())

    def cleanup(self):
        keys = list(self.client.scan_iter(match='*' + self.prefix + '*'))
        if keys:
            self.client.delete(*keys)
        self.client.close()

    def make_cache(self):
        app = Flask(__name__)
        app.config.update(CACHE_TYPE='RedisCache', CACHE_REDIS_URL=self.url,
                          CACHE_KEY_PREFIX=self.prefix, CACHE_DEFAULT_TIMEOUT=300)
        return app, Cache(app)

    def test_cache_writes_are_shared_across_application_instances(self):
        first, cache_one = self.make_cache()
        second, cache_two = self.make_cache()
        with first.app_context():
            self.assertTrue(cache_one.set('draft', {'answer': 2}))
        with second.app_context():
            self.assertEqual(cache_two.get('draft'), {'answer': 2})

    def test_expiry_and_invalidation_apply_to_actual_redis_keys(self):
        app, cache = self.make_cache()
        with app.app_context():
            cache.set('temporary', 'value', timeout=30)
            self.assertGreater(self.client.ttl(self.prefix + 'temporary'), 0)
            self.client.expire(self.prefix + 'temporary', 0)
            self.assertIsNone(cache.get('temporary'))
            cache.set('result', 'stale')
            cache.delete('result')
            self.assertIsNone(self.client.get(self.prefix + 'result'))

    def test_add_lets_exactly_one_of_simultaneous_requests_through_until_it_expires(self):
        """The resend guard of "Enviar link" (cache.add): two workers, several threads, one Redis key."""
        from concurrent.futures import ThreadPoolExecutor
        caches = [self.make_cache() for _ in range(2)]

        def attempt(index):
            app, cache = caches[index % 2]
            with app.app_context():
                return cache.add('account-link:401.002.003-20', True, timeout=60)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(16)))
        self.assertEqual(results.count(True), 1)
        self.assertGreater(self.client.ttl(self.prefix + 'account-link:401.002.003-20'), 0)
        self.client.expire(self.prefix + 'account-link:401.002.003-20', 0)
        self.assertTrue(attempt(0))

    def test_wrong_credentials_are_rejected(self):
        invalid = Redis(host='127.0.0.1', port=self.client.connection_pool.connection_kwargs['port'],
                        password='wrong-synthetic-password', socket_timeout=1)
        self.addCleanup(invalid.close)
        with self.assertRaises(AuthenticationError):
            invalid.ping()

    def test_rate_limit_counters_are_shared_between_workers_and_separate_clients(self):
        def application(name):
            app = Flask(name)
            limiter = Limiter(get_remote_address, storage_uri=self.url,
                              key_prefix=self.prefix, default_limits=['2 per minute'])
            limiter.init_app(app)
            app.add_url_rule('/limited', 'limited', lambda: 'ok')
            return app.test_client()
        first, second = application('first'), application('second')
        self.assertEqual(first.get('/limited').status_code, 200)
        self.assertEqual(second.get('/limited').status_code, 200)
        self.assertEqual(first.get('/limited').status_code, 429)
        self.assertEqual(second.get('/limited', environ_overrides={'REMOTE_ADDR': '198.51.100.2'}).status_code, 200)
