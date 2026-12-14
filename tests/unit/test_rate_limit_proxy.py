"""Focused request tests without databases, AWS credentials, or a running proxy."""
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from flask import Flask, request
from werkzeug.middleware.proxy_fix import ProxyFix
from app.extensions import limiter as configured_limiter
from flask_limiter import Limiter
from config import ProductionConfig


class TestRateLimitProxy(unittest.TestCase):
    def setUp(self):
        self.assertIsNone(configured_limiter._storage_uri)
        self.limiter = Limiter(key_func=configured_limiter._key_func)

    def make_app(self, **overrides):
        app = Flask(__name__)
        app.config.update(TESTING=True, RATELIMIT_STORAGE_URI='memory://', RATELIMIT_HEADERS_ENABLED=True)
        app.config.update(overrides)
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1,
                                 x_host=0, x_port=0, x_prefix=0)

        # Like production, there is no application-wide default: only routes that name a limit are limited.
        @app.route('/normal')
        @self.limiter.limit('2 per hour')
        def normal():
            return {'ip': request.remote_addr, 'scheme': request.scheme}

        @app.route('/unlimited')
        def unlimited():
            return 'ok'

        @app.route('/sensitive')
        @self.limiter.limit('1 per minute')
        def sensitive():
            return 'ok'

        self.limiter.init_app(app)
        return app

    def test_clients_behind_same_proxy_have_independent_limits(self):
        client = self.make_app().test_client()
        headers = {'X-Forwarded-For': '198.51.100.1', 'X-Forwarded-Proto': 'https'}
        self.assertEqual(client.get('/normal', headers=headers).json,
                         {'ip': '198.51.100.1', 'scheme': 'https'})
        self.assertEqual(client.get('/normal', headers=headers).status_code, 200)
        self.assertEqual(client.get('/normal', headers=headers).status_code, 429)
        self.assertEqual(client.get('/normal', headers={
            'X-Forwarded-For': '198.51.100.2'}).status_code, 200)

    def test_only_last_forwarded_hop_is_trusted(self):
        client = self.make_app().test_client()
        response = client.get('/normal', headers={
            'X-Forwarded-For': '203.0.113.99, 198.51.100.1'})
        self.assertEqual(response.json['ip'], '198.51.100.1')

    def test_forwarded_host_and_prefix_do_not_change_routing(self):
        client = self.make_app().test_client()
        with client:
            response = client.get('/normal', headers={
                'X-Forwarded-For': '198.51.100.1',
                'X-Forwarded-Host': 'attacker.invalid',
                'X-Forwarded-Prefix': '/attacker',
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(request.host, 'localhost')
            self.assertEqual(request.script_root, '')

    def test_proxy_preserves_loopback_requests_used_for_pdf_generation(self):
        client = self.make_app().test_client()
        response = client.get('/normal', environ_overrides={'REMOTE_ADDR': '127.0.0.1'})
        self.assertEqual(response.json['ip'], '127.0.0.1')

    def test_route_limits_are_independent_and_other_routes_are_unlimited(self):
        client = self.make_app().test_client()
        self.assertEqual(client.get('/sensitive').status_code, 200)
        self.assertEqual(client.get('/sensitive').status_code, 429)
        self.assertEqual(client.get('/normal').status_code, 200)
        self.assertEqual({client.get('/unlimited').status_code for _ in range(5)}, {200})

    def test_backend_error_does_not_block_requests(self):
        client = self.make_app(
            RATELIMIT_SWALLOW_ERRORS=ProductionConfig.RATELIMIT_SWALLOW_ERRORS).test_client()
        with patch.object(self.limiter.storage, 'incr', side_effect=ConnectionError('unavailable')):
            self.assertEqual(client.get('/normal').status_code, 200)

    def test_redis_config_is_not_overridden_by_constructor(self):
        self.make_app(RATELIMIT_STORAGE_URI='redis://localhost:6379/1')
        from limits.storage import RedisStorage
        self.assertIsInstance(self.limiter.storage, RedisStorage)
        self.assertEqual(self.limiter.storage.storage.connection_pool.connection_kwargs['db'], 1)

    def test_redis_outage_falls_back_to_enforced_per_worker_limits(self):
        client = self.make_app(
            RATELIMIT_STORAGE_URI='redis://localhost:6379/1',
            RATELIMIT_IN_MEMORY_FALLBACK_ENABLED=ProductionConfig.RATELIMIT_IN_MEMORY_FALLBACK_ENABLED,
            RATELIMIT_SWALLOW_ERRORS=ProductionConfig.RATELIMIT_SWALLOW_ERRORS).test_client()
        with patch.object(self.limiter.storage, 'incr', side_effect=ConnectionError('unavailable')):
            self.assertEqual(client.get('/normal').status_code, 200)
            self.assertEqual(client.get('/normal').status_code, 200)
            self.assertEqual(client.get('/normal').status_code, 429)
            self.assertEqual(client.get('/normal', headers={
                'X-Forwarded-For': '198.51.100.2'}).status_code, 200)

    def test_nginx_overwrites_forwarded_ip_in_both_environments(self):
        root = Path(__file__).resolve().parents[2]
        for path in ('dev/nginx.conf', 'prod/templates/default.conf.template'):
            config = (root / 'nginx' / path).read_text()
            self.assertNotIn('$proxy_add_x_forwarded_for', config)
            self.assertIn('proxy_set_header X-Forwarded-For $remote_addr;', config)

    def test_a_cooldown_answers_without_checking_the_password(self):
        import app.blueprints.auth  # Match the factory's blueprint import order.
        from app.services.auth_service import AuthService
        user = MagicMock()
        user.check_password.return_value = True
        app = Flask(__name__)
        with app.test_request_context('/auth/login'), \
                patch('app.services.auth_service.User') as users, \
                patch('app.services.auth_service.get_login_attempts_db', return_value={
                    'free_attempts': 4, 'requires_captcha': False, 'remaining_minutes': 2, 'remaining_seconds': 5,
                    'is_in_cooldown': True, 'attempts_count': 10}), \
                patch('app.services.auth_service.clear_login_attempts_db') as clear, \
                patch('app.services.auth_service.record_login_attempt_db') as record:
            users.query.filter_by.return_value.first.return_value = user
            result = AuthService().authenticate_user('person@example.com', 'valid-password')
            self.assertFalse(result['success'])
            self.assertEqual(result['error_type'], 'cooldown')
            user.check_password.assert_not_called()
            clear.assert_not_called()
            record.assert_not_called()

if __name__ == '__main__':
    unittest.main()
