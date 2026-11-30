"""Production Nginx answers itself when the application is unreachable."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONFIG = (ROOT / 'nginx' / 'prod' / 'templates' / 'default.conf.template').read_text()
PAGE = ROOT / 'nginx' / 'prod' / 'maintenance.html'


def test_upstream_failures_are_served_by_nginx_not_redirected_to_the_app():
    assert not re.search(r'error_page\s+(?:\d+\s+)*50[23]\s+=302', CONFIG)
    assert 'error_page 502 503 504 =503 /maintenance.html;' in CONFIG
    location = re.search(r'location = /maintenance\.html \{(.*?)\}', CONFIG, re.S).group(1)
    assert 'internal;' in location
    assert 'add_header Retry-After 120 always;' in location
    assert 'add_header Cache-Control "no-store" always;' in location
    # The 403 handling for phpMyAdmin still shows the app's page, because the app is up then.
    assert 'error_page 403 @error_403;' in CONFIG


def test_rate_limit_rejections_are_not_shown_as_maintenance():
    assert 'limit_req_status 429;' in CONFIG


def test_maintenance_page_is_self_contained():
    page = PAGE.read_text()
    assert '<style>' in page
    assert not re.search(r'https?://', page)
    assert '<script' not in page.lower()
    assert not re.search(r'(?:src|href)=', page)


def test_image_ships_the_page_where_nginx_reads_it():
    dockerfile = (ROOT / 'nginx' / 'prod' / 'Dockerfile').read_text()
    root = re.search(r'root (\S+);', CONFIG[CONFIG.index('location = /maintenance.html'):]).group(1).rstrip(';')
    assert f'COPY nginx/prod/maintenance.html {root}/maintenance.html' in dockerfile
