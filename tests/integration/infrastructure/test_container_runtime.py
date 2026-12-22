"""Explicit Docker smoke tests for locally built runtime images, without AWS secrets.

BMH_TEST_CONTAINER_RUNTIME=1 python -m unittest tests.integration.infrastructure.test_container_runtime -v
"""
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_docker
except ImportError:
    pass


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, stderr=subprocess.STDOUT).strip()


def eventually(predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.25)
    raise AssertionError('Container readiness/check timed out')


@unittest.skipUnless(os.getenv('BMH_TEST_CONTAINER_RUNTIME') == '1', 'Requires built images and Docker')
class TestRuntimePermissions(unittest.TestCase):

    def test_application_user_can_write_private_temporary_files_and_runtime_directories(self):
        result = json.loads(docker(
            'run', '--rm', '--network', 'none', '--entrypoint', 'python',
            os.getenv('BMH_RUNTIME_WEB_IMAGE', 'bmh-upgrade-web:test'), '-c', '''
import json, os, pathlib, stat, tempfile
assert os.geteuid() != 0, "Application must not run as root"
paths = [tempfile.gettempdir(), '/app/logs', '/app/app/static/tmp']
for directory in paths:
    with tempfile.NamedTemporaryFile(dir=directory) as handle:
        handle.write(b'synthetic permission probe')
        handle.flush()
        assert pathlib.Path(handle.name).read_bytes() == b'synthetic permission probe'
        assert stat.S_IMODE(os.stat(handle.name).st_mode) == 0o600
browser = pathlib.Path('/ms-playwright')
assert os.access(browser, os.R_OK | os.X_OK)
assert any(browser.iterdir())
assert not os.access(browser, os.W_OK), 'Chromium must not be writable by the application user'
print(json.dumps({'uid': os.geteuid(), 'writable': paths}))
'''))
        self.assertGreater(result['uid'], 0)
        self.assertIn('/tmp', result['writable'])


@unittest.skipUnless(os.getenv('BMH_TEST_CONTAINER_RUNTIME') == '1', 'Requires built images and Docker')
class TestContainerRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web_image = os.getenv('BMH_RUNTIME_WEB_IMAGE', 'bmh-upgrade-web:test')
        cls.nginx_image = os.getenv('BMH_RUNTIME_NGINX_IMAGE', 'bmh-upgrade-nginx:test')
        prefix = 'bmh-smoke-' + uuid4().hex[:10]
        cls.network, cls.web, cls.nginx = prefix, prefix+'-web', prefix+'-nginx'
        cls.temporary = tempfile.TemporaryDirectory(prefix='bmh-container-smoke-')
        cls.root = Path(cls.temporary.name)
        cls.addClassCleanup(cls.cleanup)
        for directory in ('tls', 'routing', 'challenge/.well-known/acme-challenge'):
            (cls.root / directory).mkdir(parents=True)
        (cls.root / 'routing/web.conf').write_text('server web:5000;\n')
        (cls.root / 'challenge/.well-known/acme-challenge/probe').write_text('synthetic-acme-probe')
        (cls.root / 'synthetic_app.py').write_text('''import json
import time

def create_app():
    def app(environ, start_response):
        path = environ.get('PATH_INFO', '')
        if path == '/slow':
            print('SYNTHETIC_REQUEST_STARTED', flush=True)
            time.sleep(3)
        if path == '/record' and environ['REQUEST_METHOD'] == 'POST':
            body = environ['wsgi.input'].read(int(environ.get('CONTENT_LENGTH') or 0))
            with open('/tmp/recorded-posts', 'ab') as log:
                log.write(body + b'\\n')
        if path.endswith('/echo'):
            names = ('HTTP_X_FORWARDED_FOR', 'HTTP_X_REAL_IP', 'HTTP_X_FORWARDED_PROTO', 'HTTP_HOST')
            start_response('200 OK', [('Content-Type', 'application/json')])
            return [json.dumps({name: environ.get(name) for name in names}).encode()]
        start_response('200 OK', [('Content-Type', 'text/plain')])
        return [b'synthetic response']
    return app
''')
        cls.issue_certificate(2)
        docker('network', 'create', cls.network)
        cls.start_web()
        cls.start_nginx(cls.nginx, cls.root / 'tls', alias=cls.domain)
        eventually(lambda: 'ready for start up' in docker('logs', cls.nginx))

    domain = 'synthetic.example.test'

    @classmethod
    def start_nginx(cls, name, tls, alias=None, routing='routing'):
        """Nginx as docker-compose.prod.yml runs it: read-only, the official image's start-up, only DOMAIN, the bundle folder mounted read-only."""
        options = ['--network-alias', alias] if alias else []
        docker('run', '--detach', '--name', name, '--network', cls.network, *options,
               '--read-only', '--tmpfs', '/etc/nginx/conf.d', '--tmpfs', '/var/cache/nginx', '--tmpfs', '/var/run', '--tmpfs', '/tmp',
               '--cap-drop', 'ALL', '--cap-add', 'CHOWN', '--cap-add', 'SETUID', '--cap-add', 'SETGID', '--cap-add', 'NET_BIND_SERVICE',
               '--security-opt', 'no-new-privileges=true',
               '--mount', f'type=bind,source={tls},target=/etc/nginx/tls,readonly',
               '--mount', f'type=bind,source={cls.root}/{routing},target=/etc/nginx/routing,readonly',
               '--mount', f'type=bind,source={cls.root}/challenge,target=/var/www/certbot,readonly',
               '--env', 'DOMAIN=' + cls.domain, cls.nginx_image)

    @classmethod
    def served_certificate(cls, host=None):
        """SHA-256 of the certificate Nginx answers with for the domain, from a client on the same network."""
        probe = ("import hashlib, socket, ssl, sys\n"
                 "context = ssl.create_default_context(); context.check_hostname = False; context.verify_mode = ssl.CERT_NONE\n"
                 "with socket.create_connection((sys.argv[1], 443), timeout=5) as raw, context.wrap_socket(raw, server_hostname=sys.argv[2]) as tls:\n"
                 "    print(hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest(), tls.version(), tls.cipher()[0])")
        return docker('run', '--rm', '--network', cls.network, '--entrypoint', 'python', cls.web_image, '-c', probe, host or cls.nginx, cls.domain).split()

    @classmethod
    def start_web(cls):
        # Nginx resolves the application's upstream name when it loads its configuration. phpMyAdmin's is looked up when it is used, so none is started here: this
        # also proves that the production configuration starts, validates and reloads without it.
        # --init is what `init: true` in Compose does: PID 1 is Docker's init, gunicorn is its child.
        docker('run', '--detach', '--init', '--name', cls.web, '--network', cls.network,
               '--network-alias', 'web',
               '--mount', f'type=bind,source={cls.root}/synthetic_app.py,target=/app/app/__init__.py,readonly',
               '--env', 'GUNICORN_WORKERS=1', '--env', 'GUNICORN_THREADS=1', cls.web_image)
        eventually(lambda: 'Booting worker' in docker('logs', cls.web))

    @classmethod
    def issue_certificate(cls, days, directory=None, key='rsa:2048'):
        """A self-signed certificate (made with the host's openssl: the Nginx image has none) published as one bundle, replaced by a rename."""
        directory = Path(directory or cls.root / 'tls')
        options = ['-pkeyopt', 'ec_paramgen_curve:prime256v1'] if key == 'ec' else []
        subprocess.run(['openssl', 'req', '-x509', '-nodes', '-newkey', key, *options, '-days', str(days), '-keyout', str(directory / '.key.pem'),
                        '-out', str(directory / '.cert.pem'), '-subj', '/CN=' + cls.domain], check=True, capture_output=True)
        (directory / '.bundle.new').write_bytes((directory / '.cert.pem').read_bytes() + (directory / '.key.pem').read_bytes())
        (directory / '.bundle.new').chmod(0o644)
        (directory / '.bundle.new').replace(directory / 'bundle.pem')

    @classmethod
    def cleanup(cls):
        for name in (cls.nginx, cls.web, cls.nginx + '-ec', cls.nginx + '-recycle', cls.web + '-recycle'):
            subprocess.run(['docker', 'rm', '--force', name], capture_output=True)
        subprocess.run(['docker', 'network', 'rm', cls.network], capture_output=True)
        cls.temporary.cleanup()

    def test_no_request_is_lost_or_repeated_while_workers_recycle(self):
        """Gunicorn replaces a worker after max_requests. The threaded worker that production runs (2 workers, 2 threads) must answer or hand on every
        connection while it stops: Gunicorn 23 closed one it had already accepted, and Nginx, with a single upstream server, showed the maintenance page.
        Recycling is forced to every 3 requests here only; production keeps its own max_requests."""
        web, nginx = self.web + '-recycle', self.nginx + '-recycle'
        (self.root / 'routing-recycle').mkdir(exist_ok=True)
        (self.root / 'routing-recycle/web.conf').write_text('server web-recycle:5000;\n')
        docker('run', '--detach', '--init', '--name', web, '--network', self.network, '--network-alias', 'web-recycle',
               '--mount', f'type=bind,source={self.root}/synthetic_app.py,target=/app/app/__init__.py,readonly',
               '--env', 'GUNICORN_WORKERS=2', '--env', 'GUNICORN_THREADS=2',
               '--env', 'GUNICORN_CMD_ARGS=--max-requests 3 --max-requests-jitter 0', self.web_image)
        eventually(lambda: docker('logs', web).count('Booting worker') >= 2)
        self.start_nginx(nginx, self.root / 'tls', routing='routing-recycle')
        eventually(lambda: 'ready for start up' in docker('logs', nginx))
        probe = r"""import http.client, json, socket, ssl, sys
from concurrent.futures import ThreadPoolExecutor
context = ssl._create_unverified_context()
address, host, first = sys.argv[1], sys.argv[2], int(sys.argv[3])
def call(number):
    post = number % 2 == 0
    try:
        connection = http.client.HTTPSConnection(host, 443, timeout=10, context=context)
        connection.sock = context.wrap_socket(socket.create_connection((address, 443), timeout=10), server_hostname=host)
        connection.request('POST' if post else 'GET', '/record' if post else '/page', body=str(number) if post else None)
        response = connection.getresponse()
        response.read()
        return number, post, response.status
    except Exception as error:
        return number, post, type(error).__name__
with ThreadPoolExecutor(8) as pool:
    print(json.dumps(list(pool.map(call, range(first, first + 45)))))
"""
        # Six clients at once, each from its own address and within the general limit's burst (50), so Nginx's rate limit never answers instead.
        clients = [subprocess.Popen(['docker', 'run', '--rm', '--network', self.network, '--entrypoint', 'python', self.web_image, '-c', probe,
                                     nginx, self.domain, str(first)], stdout=subprocess.PIPE, text=True) for first in range(0, 270, 45)]
        results = [result for client in clients for result in json.loads(client.communicate()[0])]
        failed = [result for result in results if result[2] != 200]
        self.assertEqual(failed, [], f'{len(failed)} of {len(results)} requests failed while workers recycled')
        log = docker('logs', web)
        self.assertNotIn('Control server error', log)
        self.assertGreaterEqual(log.count('Autorestarting worker'), 10, 'workers did not recycle')
        self.assertGreaterEqual(log.count('Booting worker'), 10, 'recycled workers were not replaced')
        recorded = docker('exec', web, 'cat', '/tmp/recorded-posts').split()
        sent = [str(number) for number, post, _ in results if post]
        self.assertEqual(sorted(recorded, key=int), sorted(sent, key=int), 'a state-changing request was lost or processed twice')
        # Nothing was retried behind the client's back: Nginx sent each request to the application once.
        self.assertEqual(docker('logs', nginx).count('upstream prematurely closed') + docker('logs', nginx).count('recv() failed'), 0)

    def test_access_log_hides_link_tokens_query_strings_and_referers_and_routing_is_unchanged(self):
        """Real requests through the built image: the redacting maps in the template must be accepted and must change only what is logged."""
        probe = r"""import json, ssl, sys, urllib.request, urllib.error
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None
opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
statuses = {}
for path, referer in json.loads(sys.argv[2]):
    request = urllib.request.Request(sys.argv[1] + path, headers={'Referer': referer} if referer else {})
    try:
        with opener.open(request, timeout=5) as response:
            statuses[path] = response.status
    except urllib.error.HTTPError as error:
        statuses[path] = error.code
print(json.dumps(statuses))
"""
        origin = 'https://' + self.domain
        requests = [
            ('/shared-result/SYNTHETIC-SHARED-TOKEN', None), ('/reset-password/SYNTHETIC-RESET-TOKEN', None),
            ('/redefinir-senha/SYNTHETIC-REDEFINE-TOKEN', None), ('/confirmar-email/SYNTHETIC-CONFIRM-TOKEN', None),
            ('/avaliacoes/form?token=SYNTHETIC-QUERY-TOKEN&search=Maria+Silva', None),
            ('/plain-page', None), ('/with-referer', origin + '/shared-result/SYNTHETIC-REFERER-TOKEN?x=SYNTHETIC-REFERER-QUERY'), ('/health', None)]
        statuses = json.loads(docker('run', '--rm', '--network', self.network, '--entrypoint', 'python', self.web_image, '-c', probe, origin, json.dumps(requests)))
        # Routing is untouched: the application answers every page, and Nginx still hides its own health endpoint.
        self.assertEqual(statuses, {path: 404 if path == '/health' else 200 for path, _ in requests})
        log = docker('logs', self.nginx)
        for secret in ('SYNTHETIC-SHARED-TOKEN', 'SYNTHETIC-RESET-TOKEN', 'SYNTHETIC-REDEFINE-TOKEN', 'SYNTHETIC-CONFIRM-TOKEN', 'SYNTHETIC-QUERY-TOKEN',
                       'Maria+Silva', 'SYNTHETIC-REFERER-TOKEN', 'SYNTHETIC-REFERER-QUERY'):
            self.assertNotIn(secret, log)
        for line in ('"GET /shared-result/[redacted] HTTP/1.1" 200', '"GET /reset-password/[redacted] HTTP/1.1" 200',
                     '"GET /redefinir-senha/[redacted] HTTP/1.1" 200', '"GET /confirmar-email/[redacted] HTTP/1.1" 200',
                     '"GET /avaliacoes/form?[redacted] HTTP/1.1" 200', '"GET /plain-page HTTP/1.1" 200', '"GET /health HTTP/1.1" 404'):
            self.assertIn(line, log)
        # The size is not asserted: the synthetic application sends no Content-Length, so Nginx chunks the reply and $body_bytes_sent counts the chunk
        # framing (29 bytes for the 18-byte body). It has no bearing on what is redacted.
        self.assertRegex(log, r'"GET /plain-page HTTP/1\.1" 200 \d+ "-" ')
        self.assertRegex(log, r'"GET /with-referer HTTP/1\.1" 200 \d+ "' + re.escape(origin) + '" ')

    def test_nginx_configuration_and_acme_challenge(self):
        docker('exec', self.nginx, 'nginx', '-t')
        # The configured name gets the challenge; the same request for any other name, or by address, is closed without an answer.
        challenge = docker('exec', self.nginx, 'wget', '-qO-', '--header', 'Host: ' + self.domain,
                           'http://127.0.0.1/.well-known/acme-challenge/probe')
        self.assertEqual(challenge, 'synthetic-acme-probe')
        for header in ('Host: other.example.test', 'Host: 127.0.0.1'):
            refused = subprocess.run(['docker', 'exec', self.nginx, 'wget', '-qO-', '--header', header,
                                      'http://127.0.0.1/.well-known/acme-challenge/probe'], capture_output=True, text=True)
            self.assertNotEqual(refused.returncode, 0, header)
        # The redirect goes to the configured domain, whatever the client wrote as the Host header's port or case.
        probe = ("import http.client, sys\n"
                 "connection = http.client.HTTPConnection(sys.argv[1], 80, timeout=5)\n"
                 "connection.request('GET', '/login?next=1', headers={'Host': sys.argv[2]})\n"
                 "response = connection.getresponse()\n"
                 "print(response.status, response.getheader('Location'))")
        status = docker('run', '--rm', '--network', self.network, '--entrypoint', 'python', self.web_image, '-c', probe, self.nginx, self.domain)
        self.assertEqual(status, '301 https://' + self.domain + '/login?next=1')

    def test_the_server_configuration_is_what_nginx_runs_and_the_filesystem_is_read_only(self):
        # `nginx -t` and `nginx -s reload` need no -c: they check the file Nginx runs, rendered from the template with DOMAIN only.
        rendered = docker('exec', self.nginx, 'cat', '/etc/nginx/conf.d/default.conf')
        self.assertIn('server_name ' + self.domain + ';', rendered)
        self.assertNotIn('${', rendered)
        self.assertIn('$request_uri', rendered)
        self.assertEqual(docker('exec', self.nginx, 'sh', '-c', 'touch /etc/nginx/nginx.conf 2>&1 || echo read-only').splitlines()[-1], 'read-only')
        self.assertIn('nginx: master process', docker('exec', self.nginx, 'sh', '-c', 'cat /proc/1/cmdline | tr "\\0" " "'))

    def test_a_request_for_another_name_gets_no_certificate_and_no_answer(self):
        probe = ("import socket, ssl, sys\n"
                 "context = ssl.create_default_context(); context.check_hostname = False; context.verify_mode = ssl.CERT_NONE\n"
                 "try:\n"
                 "    with socket.create_connection((sys.argv[1], 443), timeout=5) as raw: context.wrap_socket(raw, server_hostname=sys.argv[2])\n"
                 "    print('connected')\n"
                 "except ssl.SSLError as error:\n"
                 "    print('refused')")
        for name in ('other.example.test', '127.0.0.1'):
            result = docker('run', '--rm', '--network', self.network, '--entrypoint', 'python', self.web_image, '-c', probe, self.nginx, name)
            self.assertEqual(result, 'refused', name)

    def test_production_rate_limit_rejects_excess_requests(self):
        """Per address: 300 requests a minute with a burst of 100 on pages, 30 with 10 on /admin/, none on static files; excess is refused at once (429).

        One address making 100 requests at once (about 20 professionals of one clinic opening five pages each) is served in full;
        the old general limit (burst 50) refused about half. Concurrent bursts are used, so the result does not depend on the runner's speed."""
        # The earlier tests use the same probe address; at 5 a second, the general allowance is full again after 20 seconds.
        time.sleep(21)
        probe = r"""import concurrent.futures, json, ssl, sys, urllib.request, urllib.error
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None
opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
def request(path):
    try:
        with opener.open('https://' + sys.argv[1] + path, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
def burst(path, count):
    with concurrent.futures.ThreadPoolExecutor(max_workers=25) as pool:
        statuses = list(pool.map(request, [path] * count))
    return dict(accepted=sum(status != 429 for status in statuses), rejected=statuses.count(429))
print(json.dumps(dict(clinic=burst('/login', 100), excess=burst('/login', 80),
                      static=burst('/static/releases/any/app.css', 150), admin=burst('/admin/importar', 20))))
"""
        result = json.loads(self.probe(probe, self.domain))
        self.assertEqual(result['clinic'], dict(accepted=100, rejected=0), result)
        self.assertGreater(result['excess']['rejected'], 0, result)
        self.assertEqual(result['static']['rejected'], 0, result)
        self.assertGreater(result['admin']['rejected'], 0, result)
        logs = docker('logs', self.nginx)
        self.assertIn('by zone "general"', logs)
        self.assertIn('by zone "api"', logs)
        # The login page has no limit of its own: its only limit is the general one.
        self.assertNotIn('by zone "login"', logs)

    def probe(self, code, *arguments):
        """Run a Python client on the same network as the Nginx under test; its output is what the test reads."""
        return docker('run', '--rm', '--network', self.network, '--entrypoint', 'python', self.web_image, '-c', code, *arguments)

    def test_clinic_behind_one_address_is_not_limited_on_the_login_page_or_the_checks_or_admin(self):
        """What a clinic with one public address does: a dozen logins, registration checks and admin pages in a row are all served. The old login limit (5 a minute) would have refused most.

        The tests that use Nginx's limits share one probe address, so the ones that send requests sort before the 80-request burst test."""
        result = json.loads(self.probe(r"""import json, ssl, sys, urllib.request
context = ssl._create_unverified_context()
def get(path, data=None):
    request = urllib.request.Request('https://' + sys.argv[1] + path, data=data)
    with urllib.request.urlopen(request, context=context, timeout=5) as response:
        return response.status
print(json.dumps(dict(
    login=[get('/login') for _ in range(10)],
    registration_checks=[get('/verificar-cpf', b'cpf=1') for _ in range(10)],
    admin=[get('/admin/importar') for _ in range(5)])))
""", self.domain))
        for name, statuses in result.items():
            self.assertEqual(set(statuses), {200}, name)

    def test_forwarded_headers_written_by_the_client_never_reach_the_application(self):
        """Through the real Nginx, in every kind of location: the application sees the address Nginx saw and the protocol Nginx used."""
        result = json.loads(self.probe(r"""import json, socket, ssl, sys, urllib.request
context = ssl._create_unverified_context()
own = socket.gethostbyname(socket.gethostname())
spoof = {'X-Forwarded-For': '203.0.113.7, 198.51.100.9', 'X-Real-IP': '203.0.113.7', 'X-Forwarded-Proto': 'http', 'Forwarded': 'for=203.0.113.7'}
seen = {}
for path in ('/echo', '/static/echo', '/admin/echo', '/avaliacoes/echo'):
    request = urllib.request.Request('https://' + sys.argv[1] + path, headers=spoof)
    with urllib.request.urlopen(request, context=context, timeout=5) as response:
        seen[path] = json.loads(response.read())
print(json.dumps(dict(own=own, seen=seen)))
""", self.domain))
        self.assertEqual(len(result['seen']), 4)
        for path, headers in result['seen'].items():
            self.assertEqual(headers['HTTP_X_FORWARDED_FOR'], result['own'], path)
            self.assertEqual(headers['HTTP_X_REAL_IP'], result['own'], path)
            self.assertEqual(headers['HTTP_X_FORWARDED_PROTO'], 'https', path)
            self.assertEqual(headers['HTTP_HOST'], self.domain, path)

    def test_headers_security_and_permissions_policy_are_on_real_https_responses(self):
        result = json.loads(self.probe(r"""import json, ssl, sys, urllib.request, urllib.error
context = ssl._create_unverified_context()
headers = {}
for path in ('/login', '/static/echo', '/echo'):
    with urllib.request.urlopen('https://' + sys.argv[1] + path, context=context, timeout=5) as response:
        headers[path] = dict(response.headers.items())
print(json.dumps(headers))
""", self.domain))
        for path, headers in result.items():
            headers = {name.lower(): value for name, value in headers.items()}
            self.assertEqual(headers['permissions-policy'], 'camera=(), microphone=(), geolocation=(), payment=()', path)
            self.assertEqual(headers['x-frame-options'], 'SAMEORIGIN', path)
            self.assertEqual(headers['x-content-type-options'], 'nosniff', path)
            self.assertEqual(headers['referrer-policy'], 'strict-origin-when-cross-origin', path)
            self.assertEqual(headers['strict-transport-security'], 'max-age=31536000; includeSubDomains', path)
            self.assertIn("default-src 'self'", headers['content-security-policy'], path)
            self.assertIn('https://www.google.com', headers['content-security-policy'], path)  # reCAPTCHA keeps working

    def test_body_up_to_one_megabyte_reaches_the_application_and_larger_is_refused(self):
        result = json.loads(self.probe(r"""import json, ssl, sys, urllib.request, urllib.error
context = ssl._create_unverified_context()
def post(path, size):
    request = urllib.request.Request('https://' + sys.argv[1] + path, data=b'x' * size, headers={'Content-Type': 'text/csv'})
    try:
        with urllib.request.urlopen(request, context=context, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
paths = ('/admin/importar-profissionais/validar', '/admin/importar-resultados/validar', '/login')
print(json.dumps({path: [post(path, 900 * 1024), post(path, 1100 * 1024)] for path in paths}))
""", self.domain))
        for path, (inside, outside) in result.items():
            self.assertEqual((inside, outside), (200, 413), path)

    def test_tls_1_2_only_client_connects_with_rsa_and_ecdsa_certificates(self):
        # Certbot issues ECDSA certificates: a cipher list without ECDSA suites fails every TLS 1.2 handshake.
        probe = ("import socket, ssl, sys\n"
                 "context = ssl.create_default_context(); context.check_hostname = False; context.verify_mode = ssl.CERT_NONE\n"
                 "context.maximum_version = ssl.TLSVersion.TLSv1_2\n"
                 "with socket.create_connection((sys.argv[1], 443), timeout=5) as raw, context.wrap_socket(raw, server_hostname=sys.argv[2]) as tls:\n"
                 "    print(tls.version(), tls.cipher()[0])")
        ecdsa = self.nginx + '-ec'
        (self.root / 'tls-ec').mkdir()
        self.issue_certificate(2, self.root / 'tls-ec', key='ec')
        self.start_nginx(ecdsa, self.root / 'tls-ec')
        for container, suite in ((self.nginx, 'ECDHE-RSA'), (ecdsa, 'ECDHE-ECDSA')):
            with self.subTest(suite=suite):
                eventually(lambda: subprocess.run(['docker', 'exec', container, 'nc', '-z', '127.0.0.1', '443']).returncode == 0)
                result = docker('run', '--rm', '--network', self.network, '--entrypoint', 'python', self.web_image, '-c', probe, container, self.domain)
                self.assertRegex(result, rf'TLSv1\.2 {suite}-')

    def test_a_replaced_bundle_is_served_after_a_validated_graceful_reload_and_a_broken_one_is_refused(self):
        before = self.served_certificate()[0]
        self.issue_certificate(3)
        self.assertEqual(self.served_certificate()[0], before, 'a new bundle changes nothing until Nginx is reloaded')
        docker('exec', self.nginx, 'nginx', '-t')
        docker('exec', self.nginx, 'nginx', '-s', 'reload')
        eventually(lambda: self.served_certificate()[0] != before, timeout=30)
        after = self.served_certificate()[0]
        # A bundle that is not a certificate fails the test before the reload, and the running workers keep the good one.
        (self.root / 'tls/.bundle.new').write_text('not a certificate')
        (self.root / 'tls/.bundle.new').replace(self.root / 'tls/bundle.pem')
        refused = subprocess.run(['docker', 'exec', self.nginx, 'nginx', '-t'], capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(self.served_certificate()[0], after)
        self.issue_certificate(3)

    def test_z_gunicorn_finishes_request_during_docker_shutdown(self):
        self.assertIn('docker-init', docker('exec', self.web, 'cat', '/proc/1/cmdline'))
        self.assertIn('gunicorn', docker('exec', self.web, 'sh', '-c', 'cat /proc/[0-9]*/cmdline'))
        client = subprocess.Popen(['docker', 'exec', self.web, 'python', '-c',
            'import urllib.request; r=urllib.request.urlopen("http://127.0.0.1:5000/slow", timeout=15); print(r.status, r.read().decode())'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            eventually(lambda: 'SYNTHETIC_REQUEST_STARTED' in docker('logs', self.web))
            docker('stop', '--time', '10', self.web)
            output, error = client.communicate(timeout=10)
            self.assertEqual(client.returncode, 0, error)
            self.assertIn('200 synthetic response', output)
            self.assertEqual(json.loads(docker('inspect', self.web))[0]['State']['ExitCode'], 0)
        finally:
            if client.poll() is None:
                client.kill()
                client.communicate()


@unittest.skipUnless(os.getenv('BMH_TEST_CONTAINER_RUNTIME') == '1', 'Requires built images and Docker')
class TestEarlyStop(unittest.TestCase):
    """A container stopped right after it starts must exit at once, not after its grace period."""

    def test_stop_right_after_start_exits_cleanly_within_seconds(self):
        image = os.getenv('BMH_RUNTIME_WEB_IMAGE', 'bmh-upgrade-web:test')
        name = 'bmh-early-stop-' + uuid4().hex[:10]
        directory = tempfile.TemporaryDirectory(prefix='bmh-early-stop-')
        self.addCleanup(directory.cleanup)
        self.addCleanup(subprocess.run, ['docker', 'rm', '--force', name], capture_output=True)
        app = Path(directory.name) / 'app.py'
        app.write_text('def create_app():\n    return lambda environ, respond: (respond("200 OK", []), [b"ok"])[1]\n')
        docker('create', '--init', '--name', name, '--mount', f'type=bind,source={app},target=/app/app/__init__.py,readonly', image)
        for delay in (0, .3, .6, 1):
            docker('start', name)
            time.sleep(delay)
            started = time.monotonic()
            # The 25 s limit only bounds the test: a stop that needs it has failed.
            docker('stop', '--time', '25', name)
            took = time.monotonic() - started
            code = json.loads(docker('inspect', name))[0]['State']['ExitCode']
            self.assertLess(took, 8, f'stop {delay} s after start took {took:.1f} s')
            # 0: gunicorn drained and exited; 143: stopped by SIGTERM before it installed a handler.
            # 137 is the failure: killed after the grace period.
            self.assertIn(code, (0, 143), f'stop {delay} s after start exited {code}')

    def test_a_worker_that_is_still_starting_is_stopped_at_once(self):
        # Gunicorn installs a worker's own signal handlers only after it has set the process up; a SIGTERM before that used to be lost, and the worker ran on until
        # graceful_timeout. A worker that takes five seconds to start (a hook that sleeps after the production one) is stopped two seconds after the start:
        # without the production hook the stop takes the whole graceful_timeout (10 s here).
        image = os.getenv('BMH_RUNTIME_WEB_IMAGE', 'bmh-upgrade-web:test')
        name = 'bmh-slow-start-' + uuid4().hex[:10]
        directory = tempfile.TemporaryDirectory(prefix='bmh-slow-start-')
        self.addCleanup(directory.cleanup)
        self.addCleanup(subprocess.run, ['docker', 'rm', '--force', name], capture_output=True)
        app = Path(directory.name) / 'app.py'
        app.write_text('def create_app():\n    return lambda environ, respond: (respond("200 OK", []), [b"ok"])[1]\n')
        slow = Path(directory.name) / 'slow.conf.py'
        slow.write_text("import time\nexec(open('/app/gunicorn.conf.py').read())\n_production_hook = post_fork\n\n\n"
                        "def post_fork(server, worker):\n    _production_hook(server, worker)\n    time.sleep(5)\n")
        docker('create', '--init', '--name', name, '--mount', f'type=bind,source={app},target=/app/app/__init__.py,readonly',
               '--mount', f'type=bind,source={slow},target=/slow.conf.py,readonly', image,
               'gunicorn', '--config', '/slow.conf.py', '--graceful-timeout', '10', 'app:create_app()')
        docker('start', name)
        time.sleep(2)
        started = time.monotonic()
        docker('stop', '--time', '25', name)
        took = time.monotonic() - started
        code = json.loads(docker('inspect', name))[0]['State']['ExitCode']
        self.assertLess(took, 5, f'stop of a worker that was still starting took {took:.1f} s')
        # 0: the master stopped cleanly; 143: it was stopped by SIGTERM before it installed its own handler; 137 is the failure (killed after the grace period).
        self.assertIn(code, (0, 143), f'exited {code}')


if __name__ == '__main__':
    unittest.main()
