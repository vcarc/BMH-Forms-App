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
        (cls.root / 'synthetic_app.py').write_text('''import os, socket, time

def create_app():
    def app(environ, start_response):
        path = environ.get('PATH_INFO', '')
        if path == '/slow':
            print('SYNTHETIC_REQUEST_STARTED', flush=True)
            time.sleep(3)
        if path == '/static/whoami':
            start_response('200 OK', [('Content-Type', 'text/plain')])
            return [socket.gethostname().encode()]
        if path.startswith('/static/releases/'):
            if path.split('/')[3] != os.environ.get('SYNTHETIC_RELEASE'):
                start_response('404 Not Found', [('Content-Type', 'text/plain')])
                return [b'other release']
        start_response('200 OK', [('Content-Type', 'text/plain')])
        return [b'synthetic response']
    return app
''')
        for release in ('old', 'new'):
            directory = cls.root / 'assets' / release
            directory.mkdir(parents=True)
            for index in range(2):
                (directory / f'asset-{index}.js').write_text('synthetic response')
            (directory / 'cold.js').write_text('retained ' + release)
        cls.issue_certificate(2)
        docker('network', 'create', cls.network)
        cls.start_web(cls.web, 'old', 'phpmyadmin')
        docker('run', '--detach', '--name', cls.nginx, '--network', cls.network,
               '--mount', f'type=bind,source={cls.root}/ssl,target=/etc/nginx/ssl,readonly',
               '--mount', f'type=bind,source={cls.root}/assets,target=/srv/bmh-releases,readonly',
               '--mount', f'type=bind,source={cls.root}/challenge,target=/var/www/certbot,readonly',
               '--env', 'DOMAIN=synthetic.example.test', '--env', 'SSL_MODE=production', cls.nginx_image)
        eventually(lambda: 'Starting nginx...' in docker('logs', cls.nginx))

    @classmethod
    def start_web(cls, name, release, *aliases):
        options = [option for alias in aliases for option in ('--network-alias', alias)]
        # --init is what `init: true` in Compose does: PID 1 is Docker's init, gunicorn is its child.
        docker('run', '--detach', '--init', '--name', name, '--network', cls.network,
               '--network-alias', 'web', *options,
               '--mount', f'type=bind,source={cls.root}/synthetic_app.py,target=/app/app/__init__.py,readonly',
               '--env', 'GUNICORN_WORKERS=1', '--env', 'GUNICORN_THREADS=1',
               '--env', f'SYNTHETIC_RELEASE={release}', cls.web_image)
        eventually(lambda: 'Booting worker' in docker('logs', name))

    def fetch(self, path):
        result = subprocess.run(['docker', 'exec', self.nginx, 'wget', '-qO-', '--no-check-certificate',
                                 f'https://127.0.0.1{path}'], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None

    @classmethod
    def issue_certificate(cls, days):
        docker('run', '--rm', '--entrypoint', 'openssl',
               '--mount', f'type=bind,source={cls.root}/ssl,target=/fixture', cls.nginx_image,
               'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-days', str(days),
               '-keyout', '/fixture/key.pem', '-out', '/fixture/cert.pem',
               '-subj', '/CN=synthetic.example.test')

    @classmethod
    def cleanup(cls):
        for name in (cls.nginx, cls.web, cls.web + '-next'):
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

    def test_replaced_certificate_triggers_automatic_reload(self):
        # Allow the watcher to record the first certificate, then replace it.
        time.sleep(1)
        self.issue_certificate(3)
        eventually(lambda: 'Certificate changed' in docker('logs', self.nginx), timeout=90)
        docker('exec', self.nginx, 'nginx', '-t')

    def test_y_rolling_update_serves_both_releases_and_survives_old_container_stop(self):
        old_host = self.fetch('/static/whoami')
        self.assertIsNotNone(old_host)
        following = self.web + '-next'
        self.start_web(following, 'new')
        new_host = docker('inspect', '-f', '{{.Config.Hostname}}', following)
        # A reload re-resolves the shared "web" name to both containers.
        docker('exec', self.nginx, 'nginx', '-s', 'reload')
        eventually(lambda: self.fetch('/static/whoami') == new_host, timeout=30)
        # Both versions come from retained files, independently of app routing.
        for index in range(2):
            for release in ('old', 'new'):
                self.assertEqual(self.fetch(f'/static/releases/{release}/asset-{index}.js'),
                                 'synthetic response', f'{release} asset {index}')
        # Stopping one copy must not fail requests, even before the reload that
        # drops its address: nginx retries the remaining container.
        docker('stop', '--time', '10', following)
        answers = [self.fetch('/static/whoami') for _ in range(2)]
        docker('exec', self.nginx, 'nginx', '-s', 'reload')
        answers += [self.fetch('/static/whoami') for _ in range(5)]
        self.assertEqual(answers, [old_host] * 7)
        # These paths were never fetched: retention must not rely on warm caches.
        self.assertEqual(self.fetch('/static/releases/new/cold.js'), 'retained new')
        self.assertEqual(self.fetch('/static/releases/old/cold.js'), 'retained old')

    def test_z_gunicorn_finishes_request_during_docker_shutdown(self):
        command = json.loads(docker('image', 'inspect', self.web_image))[0]['Config']['Cmd']
        self.assertEqual(command, ['gunicorn', '--config', 'gunicorn.conf.py', 'app:create_app()'])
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
