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
    # The one thing it loads is the logo Nginx itself serves: no other file, no link, and nothing from the application or a CDN.
    assert re.findall(r'(?:src|href)="([^"]*)"', page) == ['/maintenance/logo.png']


def test_maintenance_page_has_the_branded_header_of_the_error_pages():
    page = PAGE.read_text()
    base = (ROOT / 'app' / 'templates' / 'base.html').read_text()
    # The header of base.html: a 100 px white bar with the 64 px logo and the name beside it, in the same colors and text.
    assert 'height: 100px;' in page and 'height: 4rem;' in page and '#ffffff' in page
    assert 'height: 100px;' in base and 'logo_bmh.png' in base and 'text-xl font-semibold text-[#333333]">360BMH' in base
    assert '<span>360BMH</span>' in page and 'alt="360BMH"' in page
    # The message and the watermark of errors/error.html for a 503, in the application's language.
    error = (ROOT / 'app' / 'templates' / 'errors' / 'error.html').read_text()
    assert 'Serviço temporariamente indisponível' in page and 'Serviço temporariamente indisponível' in error
    assert 'font-size: 14rem;' in page and 'font-size:14rem' in error.replace(' ', '')
    assert '© 360BMH - Todos os direitos reservados.' in page and '© 360BMH - Todos os direitos reservados.' in base
    # Nothing interactive: no link, no form, no button (login and the menus cannot work while the application is stopped).
    assert not re.search(r'<(a|form|button|input|script)\b', page, re.I)


def test_the_logo_is_served_by_nginx_from_the_application_file_copied_into_the_image():
    dockerfile = (ROOT / 'nginx' / 'prod' / 'Dockerfile').read_text()
    assert 'COPY app/static/images/logo_bmh.png /usr/share/nginx/maintenance/logo_bmh.png' in dockerfile
    assert (ROOT / 'app' / 'static' / 'images' / 'logo_bmh.png').is_file()
    location = re.search(r'location = /maintenance/logo\.png \{(.*?)\}', CONFIG, re.S).group(1)
    assert 'alias /usr/share/nginx/maintenance/logo_bmh.png;' in location
    assert 'proxy_pass' not in location and 'internal;' not in location


def test_nginx_knows_nothing_about_phpmyadmin_which_is_reached_only_through_a_tunnel_on_the_host():
    assert 'phpmyadmin' not in CONFIG.lower()
    assert 'resolver ' not in CONFIG  # it existed only to look phpMyAdmin up while its container was stopped


def test_image_ships_the_page_where_nginx_reads_it():
    dockerfile = (ROOT / 'nginx' / 'prod' / 'Dockerfile').read_text()
    root = re.search(r'root (\S+);', CONFIG[CONFIG.index('location = /maintenance.html'):]).group(1).rstrip(';')
    assert f'COPY nginx/prod/maintenance.html {root}/maintenance.html' in dockerfile
