"""Explicit Docker smoke tests for locally built runtime images, without AWS secrets.

BMH_TEST_CONTAINER_RUNTIME=1 python -m unittest tests.integration.test_container_runtime -v
"""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4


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
    def test_production_image_keeps_only_container_required_scripts(self):
        image = os.getenv('BMH_RUNTIME_WEB_IMAGE', 'bmh-upgrade-web:test')
        result = json.loads(docker(
            'run', '--rm', '--network', 'none', '--entrypoint', 'python', image, '-c',
            "import json, pathlib; print(json.dumps(sorted(p.name for p in pathlib.Path('/app/scripts').iterdir())))"
        ))
        self.assertEqual(result, ['init_database.py'])
        help_output = docker('run', '--rm', '--network', 'none', '--entrypoint', 'python',
                             image, 'scripts/init_database.py', '--help')
        self.assertIn('--validate-only', help_output)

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
        (cls.root / 'synthetic_app.py').write_text('''import time

def create_app():
    def app(environ, start_response):
        if environ.get('PATH_INFO') == '/slow':
            print('SYNTHETIC_REQUEST_STARTED', flush=True)
            time.sleep(3)
        start_response('200 OK', [('Content-Type', 'text/plain')])
        return [b'synthetic response']
    return app
''')
        cls.issue_certificate(2)
        docker('network', 'create', cls.network)
        docker('run', '--detach', '--name', cls.web, '--network', cls.network,
               '--network-alias', 'web', '--network-alias', 'phpmyadmin',
               '--mount', f'type=bind,source={cls.root}/synthetic_app.py,target=/app/app/__init__.py,readonly',
               '--env', 'GUNICORN_WORKERS=1', '--env', 'GUNICORN_THREADS=1', cls.web_image)
        eventually(lambda: 'Booting worker' in docker('logs', cls.web))
        docker('run', '--detach', '--name', cls.nginx, '--network', cls.network,
               '--mount', f'type=bind,source={cls.root}/ssl,target=/etc/nginx/ssl,readonly',
               '--mount', f'type=bind,source={cls.root}/challenge,target=/var/www/certbot,readonly',
               '--env', 'DOMAIN=synthetic.example.test', '--env', 'SSL_MODE=production', cls.nginx_image)
        eventually(lambda: 'Starting nginx...' in docker('logs', cls.nginx))

    @classmethod
    def issue_certificate(cls, days):
        docker('run', '--rm', '--entrypoint', 'openssl',
               '--mount', f'type=bind,source={cls.root}/ssl,target=/fixture', cls.nginx_image,
               'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-days', str(days),
               '-keyout', '/fixture/key.pem', '-out', '/fixture/cert.pem',
               '-subj', '/CN=synthetic.example.test')

    @classmethod
    def cleanup(cls):
        for name in (cls.nginx, cls.web):
            subprocess.run(['docker', 'rm', '--force', name], capture_output=True)
        subprocess.run(['docker', 'network', 'rm', cls.network], capture_output=True)
        cls.temporary.cleanup()

    def test_css_matches_between_production_images(self):
        web = docker('run', '--rm', '--entrypoint', 'sha256sum', self.web_image,
                     '/app/app/static/dist/css/output.css').split()[0]
        nginx = docker('run', '--rm', '--entrypoint', 'sha256sum', self.nginx_image,
                       '/app/static/dist/css/output.css').split()[0]
        self.assertEqual(web, nginx)

    def test_nginx_configuration_and_acme_challenge(self):
        docker('exec', self.nginx, 'nginx', '-t')
        challenge = docker('exec', self.nginx, 'wget', '-qO-',
                           'http://127.0.0.1/.well-known/acme-challenge/probe')
        self.assertEqual(challenge, 'synthetic-acme-probe')

    def test_replaced_certificate_triggers_automatic_reload(self):
        # Allow the watcher to record the first certificate, then replace it.
        time.sleep(1)
        self.issue_certificate(3)
        eventually(lambda: 'Certificate changed' in docker('logs', self.nginx), timeout=90)
        docker('exec', self.nginx, 'nginx', '-t')

    def test_z_gunicorn_finishes_request_during_docker_shutdown(self):
        command = json.loads(docker('image', 'inspect', self.web_image))[0]['Config']['Cmd']
        self.assertEqual(command, ['gunicorn', '--config', 'gunicorn.conf.py', 'app:create_app()'])
        self.assertIn('gunicorn', docker('exec', self.web, 'cat', '/proc/1/cmdline'))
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


if __name__ == '__main__':
    unittest.main()
