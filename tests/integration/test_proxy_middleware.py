"""
Integration tests for proxy middleware (X-Forwarded-Proto handling).
Tests that Flask correctly handles HTTPS URLs when behind a reverse proxy (nginx).

This ensures email links and external URLs use the correct scheme (http/https)
based on the X-Forwarded-Proto header from nginx.
"""

import pytest
from flask import request, url_for


class TestProxyMiddleware:
    """Test proxy middleware functionality for HTTPS URL generation"""

    def test_real_factory_uses_forwarded_client_address(self, client):
        with client:
            response = client.get('/health', headers={
                'X-Forwarded-For': '198.51.100.42',
                'X-Forwarded-Proto': 'https',
            })
            assert response.status_code == 200
            assert request.remote_addr == '198.51.100.42'
            assert request.scheme == 'https'

    def test_real_factory_ignores_untrusted_prefix_in_forwarded_chain(self, client):
        with client:
            client.get('/health', headers={
                'X-Forwarded-For': '203.0.113.99, 198.51.100.42',
            })
            assert request.remote_addr == '198.51.100.42'

    def test_middleware_with_https_header(self, client):
        """Test that middleware correctly sets scheme to https when X-Forwarded-Proto is https"""
        # Simulate request from nginx with HTTPS
        response = client.get(
            '/debug/proxy-scheme',
            headers={'X-Forwarded-Proto': 'https'}
        )

        assert response.status_code == 200
        data = response.get_json()

        # Verify middleware processed the header
        assert data['request.scheme'] == 'https'
        assert data['X-Forwarded-Proto header'] == 'https'
        assert data['wsgi.url_scheme (from environ)'] == 'https'
        assert data['request.url'].startswith('https://')
        assert data['request.url_root'].startswith('https://')
        assert data['request.host_url'].startswith('https://')
        assert data['url_for test (external)'].startswith('https://')
        assert data['middleware_status'] == '✅ Working'

    def test_middleware_with_http_header(self, client):
        """Test that middleware correctly sets scheme to http when X-Forwarded-Proto is http"""
        # Simulate request from nginx with HTTP (dev environment)
        response = client.get(
            '/debug/proxy-scheme',
            headers={'X-Forwarded-Proto': 'http'}
        )

        assert response.status_code == 200
        data = response.get_json()

        # Verify middleware processed the header
        assert data['request.scheme'] == 'http'
        assert data['X-Forwarded-Proto header'] == 'http'
        assert data['wsgi.url_scheme (from environ)'] == 'http'
        assert data['request.url'].startswith('http://')
        assert data['request.url_root'].startswith('http://')
        assert data['request.host_url'].startswith('http://')
        assert data['url_for test (external)'].startswith('http://')
        assert data['middleware_status'] == '✅ Working'

    def test_middleware_without_header(self, client):
        """Test that middleware handles requests without X-Forwarded-Proto header"""
        # Request without proxy header (direct connection, not through nginx)
        response = client.get('/debug/proxy-scheme')

        assert response.status_code == 200
        data = response.get_json()

        # Without header, should use default scheme (usually http in test environment)
        assert data['X-Forwarded-Proto header'] == 'not present'
        # Scheme should still be set (defaults to http in test client)
        assert data['request.scheme'] in ['http', 'https']

    def test_url_for_external_with_https(self, client, app):
        """Test that url_for generates HTTPS URLs when X-Forwarded-Proto is https"""
        # Use test_client which goes through WSGI middleware
        response = client.get(
            '/debug/proxy-scheme',
            headers={'X-Forwarded-Proto': 'https'}
        )
        data = response.get_json()
        # Verify url_for generated HTTPS URL
        assert data['url_for test (external)'].startswith('https://')

    def test_url_for_external_with_http(self, client, app):
        """Test that url_for generates HTTP URLs when X-Forwarded-Proto is http"""
        # Use test_client which goes through WSGI middleware
        response = client.get(
            '/debug/proxy-scheme',
            headers={'X-Forwarded-Proto': 'http'}
        )
        data = response.get_json()
        # Verify url_for generated HTTP URL
        assert data['url_for test (external)'].startswith('http://')

    def test_email_link_generation_with_https(self, client, app):
        """Test that form email links use HTTPS when behind HTTPS proxy"""
        # Use test_client which goes through WSGI middleware
        response = client.get(
            '/debug/proxy-scheme',
            headers={'X-Forwarded-Proto': 'https'}
        )
        data = response.get_json()

        # Get the base_url from the response (simulating what routes.py does)
        base_url = data['request.url_root'].rstrip('/')

        # Verify base_url is HTTPS
        assert base_url.startswith('https://')

        # Simulate form link generation (as done in routes.py)
        form_name = 'form1'
        token = 'test-token-123'
        user_id = '1'
        form_link = f"{base_url}/{form_name}?token={token}&prof={user_id}"

        assert form_link.startswith('https://')
        assert 'form1' in form_link
        assert token in form_link

    def test_email_link_generation_with_http(self, client, app):
        """Test that form email links use HTTP when behind HTTP proxy (dev)"""
        # Use test_client which goes through WSGI middleware
        response = client.get(
            '/debug/proxy-scheme',
            headers={'X-Forwarded-Proto': 'http'}
        )
        data = response.get_json()

        # Get the base_url from the response (simulating what routes.py does)
        base_url = data['request.url_root'].rstrip('/')

        # Verify base_url is HTTP
        assert base_url.startswith('http://')

        # Simulate form link generation (as done in routes.py)
        form_name = 'form1'
        token = 'test-token-123'
        user_id = '1'
        form_link = f"{base_url}/{form_name}?token={token}&prof={user_id}"

        assert form_link.startswith('http://')
        assert 'form1' in form_link
        assert token in form_link

    def test_middleware_preserves_other_headers(self, client):
        """Test that middleware doesn't interfere with other request headers"""
        response = client.get(
            '/debug/proxy-scheme',
            headers={
                'X-Forwarded-Proto': 'https',
                'X-Custom-Header': 'test-value',
                'User-Agent': 'test-agent'
            }
        )

        assert response.status_code == 200
        data = response.get_json()

        # Verify scheme is still set correctly
        assert data['request.scheme'] == 'https'
        # Verify other headers are accessible (if needed)
        assert 'request.url' in data

    def test_multiple_proxy_headers(self, client):
        """Test middleware handles X-Forwarded-Proto correctly even with multiple values"""
        # Some proxies might send multiple values, middleware should use the first one
        response = client.get(
            '/debug/proxy-scheme',
            headers={'X-Forwarded-Proto': 'https,http'}  # Multiple values
        )

        assert response.status_code == 200
        data = response.get_json()

        # Middleware receives the raw header value
        assert data['X-Forwarded-Proto header'] == 'https,http'
        # Only the final value from the one trusted proxy controls the scheme.
        # A client-supplied prefix must not turn an HTTP request into HTTPS.
        assert data['request.scheme'] == 'http'

    def test_debug_endpoint_exists(self, client):
        """Test that debug endpoint is accessible and returns valid JSON"""
        response = client.get('/debug/proxy-scheme')

        assert response.status_code == 200
        assert response.is_json

        data = response.get_json()
        required_keys = [
            'request.scheme',
            'request.url',
            'request.url_root',
            'request.host_url',
            'X-Forwarded-Proto header',
            'wsgi.url_scheme (from environ)',
            'url_for test (external)',
            'middleware_status'
        ]

        for key in required_keys:
            assert key in data, f"Missing key: {key}"
