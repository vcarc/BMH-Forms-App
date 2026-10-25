"""Verify forwarding behavior through the real application factory."""
from flask import request, url_for


def test_forwarding_preserves_client_identity_and_https_urls(client):
    with client:
        response = client.get('/health', headers={
            'X-Forwarded-For': '198.51.100.42', 'X-Forwarded-Proto': 'https'})
        assert response.status_code == 200
        assert request.remote_addr == '198.51.100.42'
        assert request.scheme == 'https'
        assert request.url_root.startswith('https://')
        assert url_for('health_check', _external=True).startswith('https://')


def test_forwarding_trusts_only_the_final_proxy_value(client):
    with client:
        response = client.get('/health', headers={
            'X-Forwarded-For': '203.0.113.99, 198.51.100.42',
            'X-Forwarded-Proto': 'https,http'})
        assert response.status_code == 200
        assert request.remote_addr == '198.51.100.42'
        assert request.scheme == 'http'


def test_direct_http_requests_work_without_forwarding_headers(client):
    with client:
        response = client.get('/health')
        assert response.status_code == 200
        assert request.remote_addr == '127.0.0.1'
        assert request.scheme == 'http'
