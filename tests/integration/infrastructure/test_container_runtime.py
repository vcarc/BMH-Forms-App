"""Explicit Docker smoke tests for locally built runtime images, without AWS secrets.

BMH_TEST_CONTAINER_RUNTIME=1 python -m unittest tests.integration.infrastructure.test_container_runtime -v
"""
import json
import os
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
        for directory in ('ssl', 'challenge/.well-known/acme-challenge'):
            (cls.root / directory).mkdir(parents=True)
        (cls.root / 'challenge/.well-known/acme-challenge/probe').write_text('synthetic-acme-probe')
        (cls.root / 'synthetic_app.py').write_text('''import time

def create_app():
    def app(environ, start_response):
        path = environ.get('PATH_INFO', '')
        if path == '/slow':
            print('SYNTHETIC_REQUEST_STARTED', flush=True)
            time.sleep(3)
        start_response('200 OK', [('Content-Type', 'text/plain')])
        return [b'synthetic response']
    return app
''')
        cls.issue_certificate(2)
        docker('network', 'create', cls.network)
        cls.start_web()
        docker('run', '--detach', '--name', cls.nginx, '--network', cls.network,
               '--mount', f'type=bind,source={cls.root}/ssl,target=/etc/nginx/ssl,readonly',
               '--mount', f'type=bind,source={cls.root}/challenge,target=/var/www/certbot,readonly',
               '--env', 'DOMAIN=synthetic.example.test', '--env', 'SSL_MODE=production', cls.nginx_image)
        eventually(lambda: 'Starting nginx...' in docker('logs', cls.nginx))

    @classmethod
    def start_web(cls):
        # Nginx resolves both upstream names when it loads its configuration.
        # --init is what `init: true` in Compose does: PID 1 is Docker's init, gunicorn is its child.
        docker('run', '--detach', '--init', '--name', cls.web, '--network', cls.network,
               '--network-alias', 'web', '--network-alias', 'phpmyadmin',
               '--mount', f'type=bind,source={cls.root}/synthetic_app.py,target=/app/app/__init__.py,readonly',
               '--env', 'GUNICORN_WORKERS=1', '--env', 'GUNICORN_THREADS=1', cls.web_image)
        eventually(lambda: 'Booting worker' in docker('logs', cls.web))

    @classmethod
    def issue_certificate(cls, days, directory=None, key='rsa:2048'):
        directory = directory or cls.root / 'ssl'
        options = ['-pkeyopt', 'ec_paramgen_curve:prime256v1'] if key == 'ec' else []
        docker('run', '--rm', '--entrypoint', 'openssl',
               '--mount', f'type=bind,source={directory},target=/fixture', cls.nginx_image,
               'req', '-x509', '-nodes', '-newkey', key, *options, '-days', str(days),
               '-keyout', '/fixture/key.pem', '-out', '/fixture/cert.pem',
               '-subj', '/CN=synthetic.example.test')

    @classmethod
    def cleanup(cls):
        for name in (cls.nginx, cls.web, cls.nginx + '-ec'):
            subprocess.run(['docker', 'rm', '--force', name], capture_output=True)
        subprocess.run(['docker', 'network', 'rm', cls.network], capture_output=True)
        cls.temporary.cleanup()

    def test_nginx_configuration_and_acme_challenge(self):
        docker('exec', self.nginx, 'nginx', '-t')
        challenge = docker('exec', self.nginx, 'wget', '-qO-',
                           'http://127.0.0.1/.well-known/acme-challenge/probe')
        self.assertEqual(challenge, 'synthetic-acme-probe')

    def test_production_rate_limit_rejects_excess_requests(self):
        # A concurrent burst exceeds the configured allowance even on a slow runner.
        probe = r"""import concurrent.futures, json, ssl, sys, urllib.request, urllib.error
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None
opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
def request(_):
    try:
        with opener.open(sys.argv[1], timeout=3) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
    statuses = list(pool.map(request, range(80)))
# Rate limited requests are rejected with status 429.
print(json.dumps(dict(accepted=statuses.count(200), rejected=statuses.count(429))))
"""
        result = json.loads(docker('run', '--rm', '--network', self.network, '--entrypoint', 'python',
                                  self.web_image, '-c', probe, 'https://' + self.nginx + '/login'))
        self.assertGreater(result['accepted'], 0, result)
        self.assertGreater(result['rejected'], 0, result)
        self.assertIn('by zone "general"', docker('logs', self.nginx))

    def test_tls_1_2_only_client_connects_with_rsa_and_ecdsa_certificates(self):
        # Certbot issues ECDSA certificates: a cipher list without ECDSA suites fails every TLS 1.2 handshake.
        def handshake(container):
            eventually(lambda: subprocess.run(['docker', 'exec', container, 'nc', '-z', '127.0.0.1', '443']).returncode == 0)
            return subprocess.run(
                ['docker', 'exec', container, 'sh', '-c', 'openssl s_client -tls1_2 -connect 127.0.0.1:443 </dev/null'],
                capture_output=True, text=True)

        ecdsa = self.nginx + '-ec'
        (self.root / 'ssl-ec').mkdir()
        self.issue_certificate(2, self.root / 'ssl-ec', key='ec')
        docker('run', '--detach', '--name', ecdsa, '--network', self.network,
               '--mount', f'type=bind,source={self.root}/ssl-ec,target=/etc/nginx/ssl,readonly',
               '--env', 'DOMAIN=synthetic.example.test', '--env', 'SSL_MODE=production', self.nginx_image)
        for container, suite in ((self.nginx, 'ECDHE-RSA'), (ecdsa, 'ECDHE-ECDSA')):
            with self.subTest(suite=suite):
                result = handshake(container)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertRegex(result.stdout, rf'TLSv1\.2, Cipher is {suite}-')

    def test_replaced_certificate_triggers_automatic_reload(self):
        # Allow the watcher to record the first certificate, then replace it.
        time.sleep(1)
        self.issue_certificate(3)
        eventually(lambda: 'Certificate changed' in docker('logs', self.nginx), timeout=90)
        docker('exec', self.nginx, 'nginx', '-t')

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


if __name__ == '__main__':
    unittest.main()
