"""Logs say what was asked, never the credentials in the address: the application, Gunicorn and Nginx hide the same things."""
import datetime
import logging
import re
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

from log_redaction import CREDENTIAL_ROUTES, redact_path, redact_referer, redact_target

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('path,expected', [
    ('/reset-password/SECRET', '/reset-password/[redacted]'),
    ('/redefinir-senha/SECRET', '/redefinir-senha/[redacted]'),
    ('/confirmar-email/SECRET', '/confirmar-email/[redacted]'),
    ('/shared-result/SECRET', '/shared-result/[redacted]'),
    ('/verify-share/SHARE', '/verify-share/[redacted]'),
    ('/request-otp/SHARE', '/request-otp/[redacted]'),
    ('/view-shared-result/SHARE', '/view-shared-result/[redacted]'),
    ('/login', '/login'),
    ('/resultados/abc123', '/resultados/abc123'),
    ('/avaliacoes/', '/avaliacoes/'),
])
def test_only_the_credential_part_of_a_path_is_hidden(path, expected):
    assert redact_path(path) == expected


def test_a_query_string_is_reduced_to_a_marker_and_an_absent_one_adds_nothing():
    assert redact_target('/dashboard/', 'search=Maria+Souza&token=SECRET') == '/dashboard/?[redacted]'
    assert redact_target('/dashboard/', b'x=1') == '/dashboard/?[redacted]'
    assert redact_target('/dashboard/', '') == '/dashboard/'
    assert redact_target('/shared-result/SECRET', 'a=b') == '/shared-result/[redacted]?[redacted]'


def test_a_referer_is_reduced_to_its_origin():
    assert redact_referer('https://forms.example.test/reset-password/SECRET?x=1') == 'https://forms.example.test'
    assert redact_referer(None) == '-' and redact_referer('') == '-' and redact_referer('not an address') == '-'


def test_every_route_nginx_redacts_is_redacted_here_too():
    template = (ROOT / 'nginx/prod/templates/default.conf.template').read_text()
    nginx_routes = re.search(r'\(\?<token_route>/\(\?:([^)]*)\)\)', template).group(1).split('|')
    assert nginx_routes and set(nginx_routes) <= set(CREDENTIAL_ROUTES)


def test_gunicorns_access_log_hides_credentials_in_the_request_line_path_query_and_referer():
    config = runpy.run_path(str(ROOT / 'gunicorn.conf.py'))
    assert config['logger_class'].__name__ == 'RedactingLogger'
    from gunicorn.config import Config
    logger = config['logger_class'](Config())
    environ = {'REMOTE_ADDR': '203.0.113.9', 'REQUEST_METHOD': 'GET', 'SERVER_PROTOCOL': 'HTTP/1.1',
               'RAW_URI': '/reset-password/SECRET-TOKEN?next=/shared-result/SECRET-SHARE', 'PATH_INFO': '/reset-password/SECRET-TOKEN',
               'QUERY_STRING': 'next=/shared-result/SECRET-SHARE', 'HTTP_REFERER': 'https://forms.example.test/confirmar-email/SECRET-REFERER?a=1',
               'HTTP_USER_AGENT': 'agent'}
    response = SimpleNamespace(status='200 OK', headers=[], sent=10)
    atoms = logger.atoms(response, {}, environ, datetime.timedelta(milliseconds=5))
    line = logger.cfg.access_log_format % atoms
    assert 'SECRET' not in line
    assert 'GET /reset-password/[redacted]?[redacted] HTTP/1.1' in line
    assert '200' in line and '203.0.113.9' in line and 'https://forms.example.test' in line
