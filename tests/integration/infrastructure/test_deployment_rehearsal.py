"""Opt-in real deployment-script rehearsal; only uniquely owned Docker resources.

Uses production images/Compose with isolated MySQL, Redis, test-only SSM and
local HTTPS. This is CI integration, not live AWS/staging acceptance.
"""
import http.cookiejar
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import sys
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from unittest import mock
from uuid import uuid4

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_docker
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[3]


@unittest.skipUnless(os.getenv('BMH_TEST_DEPLOYMENT_REHEARSAL') == '1',
                     'Requires explicit disposable deployment rehearsal')
class TestDeploymentRehearsal(unittest.TestCase):
    def run_command(self, command, **kwargs):
        result = subprocess.run(command, capture_output=True, text=True, check=False,
                                timeout=240, **kwargs)
        if result.returncode:
            self.fail(f'{command} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}')
        return result.stdout.strip()

    def docker(self, *args):
        return self.run_command([self.engine, *args])

    def compose(self, *args):
        return self.run_command(self.compose_command + list(args), env=self.environment,
                                cwd=self.work)

    def install_certificate_like_a_server(self):
        """What scripts/renew-certificate.sh leaves: ONE bundle (chain and key) written by Certbot's container as root, mode 0600, which the deploy user cannot read."""
        domain = 'synthetic.example.test'
        # The image the server runs these commands in.
        certbot = 'certbot/certbot:' + re.search(r'^CERTBOT_VERSION=(.+)$', (ROOT / 'versions.env').read_text(), re.M).group(1)
        issued = Path(tempfile.mkdtemp(prefix=self.project + '-issued-'))
        self.addCleanup(shutil.rmtree, issued, ignore_errors=True)
        self.run_command(['openssl', 'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-days', '1',
            '-keyout', str(issued / 'privkey.pem'), '-out', str(issued / 'fullchain.pem'), '-subj', '/CN=' + domain])
        tls_folder = self.work / 'nginx/tls'
        # Root made this file: the same container removes it, or the temporary folder cannot be deleted.
        self.addCleanup(lambda: subprocess.run([self.engine, 'run', '--rm', '--user', '0', '--entrypoint', 'sh', '-v', f'{tls_folder}:/tls',
            certbot, '-c', 'rm -f /tls/bundle.pem'], capture_output=True, check=False))
        self.docker('run', '--rm', '--user', '0', '--entrypoint', 'sh', '-v', f'{tls_folder}:/tls', '-v', f'{issued}:/in:ro', certbot,
            '-ec', 'umask 077; cat /in/fullchain.pem /in/privkey.pem > /tls/.bundle.new; mv -f /tls/.bundle.new /tls/bundle.pem')
        self.assertTrue(os.path.lexists(tls_folder / 'bundle.pem'))
        self.assertFalse(os.access(tls_folder / 'bundle.pem', os.R_OK), 'the deploy user cannot read the published bundle')

    def setUp(self):
        self.assertNotEqual(os.geteuid(), 0, 'the deploy user is not root')
        self.engine = shutil.which('docker')
        # Nginx answers only its configured name (any other TLS server name is rejected), so the test's clients name the domain and the name
        # resolves to the loopback address of the published port.
        real_getaddrinfo = socket.getaddrinfo
        patch = mock.patch('socket.getaddrinfo', lambda host, *args, **kwargs: real_getaddrinfo('127.0.0.1' if host == self.DOMAIN else host, *args, **kwargs))
        patch.start()
        self.addCleanup(patch.stop)
        self.project = 'bmh-deploy-check-' + uuid4().hex[:10]
        self.temporary = tempfile.TemporaryDirectory(prefix=self.project + '-')
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name).resolve()
        self.images = [self.project + ':' + release for release in ('release-a', 'release-b')]
        self.addCleanup(self.cleanup)
        for directory in ('bin', 'nginx/tls', 'nginx/certbot', '.deploy/assets'):
            (self.work / directory).mkdir(parents=True, exist_ok=True)
        shutil.copytree(ROOT / 'scripts', self.work / 'scripts')
        (self.work / 'host.lock').touch()  # the host lock: a file systemd-tmpfiles makes on a server
        shutil.copytree(ROOT / 'tests/stack', self.work / 'support')
        shutil.copy(ROOT / 'docker-compose.prod.yml', self.work)
        # The seccomp profile docker-compose.prod.yml gives web: part of the release, next to the Compose file.
        shutil.copytree(ROOT / 'deploy/seccomp', self.work / 'deploy/seccomp')
        shutil.copy(ROOT / 'versions.env', self.work)
        (self.work / 'support/sitecustomize.py').write_text(
            'from application import configure_test_secrets\nconfigure_test_secrets()\n')
        self.install_certificate_like_a_server()
        # The marker Ansible leaves with its placeholder: deploy.sh then checks HTTPS insecurely, as on a first deploy.
        (self.work / 'nginx/tls/.placeholder').touch()
        candidate = os.getenv('BMH_REHEARSAL_WEB_IMAGE', 'bmh-verify-web:test')
        # Use a fixture-owned local name when deriving releases, including when
        # the candidate has a private GHCR reference. No registry login is needed.
        base = 'bmh-rehearsal-base:' + self.project.rsplit('-', 1)[1]
        self.docker('image', 'tag', candidate, base)
        self.images.append(base)
        self.base = base
        for release, image in zip(('release-a',), self.images):
            recipe = self.work / 'Dockerfile.rehearsal'
            recipe.write_text(f'FROM {base}\nENV STATIC_FILE_VERSION={release}\n'
                'LABEL io.bmh.app="true"\nUSER root\n'
                f'RUN echo "{release}" > /app/app/static/rehearsal-cold.js\nUSER appuser\n')
            self.docker('build', '-f', str(recipe), '-t', image, str(self.work))
        self.environment = dict(os.environ, PATH=str(self.work / 'bin') + os.pathsep + os.environ['PATH'],
            COMPOSE_PROJECT_NAME=self.project, DOMAIN='synthetic.example.test',
            DB_USER='bmh_test', DB_PASSWORD='synthetic-test-user', DB_ROOT_PASSWORD='synthetic-test-root',
            REDIS_PASSWORD='synthetic-test-redis', SECRET_KEY='synthetic', RECAPTCHA_SITE_KEY='synthetic',
            RECAPTCHA_SECRET_KEY='synthetic', MAIL_SERVER='synthetic', MAIL_USERNAME='synthetic',
            MAIL_PASSWORD='synthetic', MAIL_DEFAULT_SENDER='synthetic', FAKE_LOG=str(self.work / 'fake-calls.jsonl'),
            FAKE_S3=str(self.work / 's3'),
            BMH_APP_IMAGE=self.images[0], BMH_NGINX_IMAGE=os.getenv('BMH_REHEARSAL_NGINX_IMAGE', 'bmh-verify-nginx:test'),
            PYTHONDONTWRITEBYTECODE='1', BMH_RELEASE_DIR=str(self.work), BMH_LOCK_FILE=str(self.work / 'host.lock'),
            GUNICORN_WORKERS='1', GUNICORN_THREADS='2')
        self.environment.update(line.split('=', 1) for line in (ROOT / 'versions.env').read_text().splitlines()
                                if line and not line.startswith('#'))
        # The settings Ansible Configure writes on a real server; no live host credentials.
        (self.work / '.env').write_text(''.join(f"{name}='{self.environment[name]}'\n" for name in (
            'DOMAIN', 'DB_USER',
            'SECRET_KEY', 'RECAPTCHA_SITE_KEY', 'RECAPTCHA_SECRET_KEY', 'MAIL_SERVER', 'MAIL_USERNAME',
            'MAIL_PASSWORD', 'MAIL_DEFAULT_SENDER')))
        # The password files Configure writes. On a server each is owned by the one container user that reads it; here the files are synthetic and
        # world-readable, because the user running this test cannot own them for uids 999 and 10001.
        secrets = self.work / '.deploy/secrets'
        secrets.mkdir(parents=True)
        secrets.chmod(0o755)
        client = lambda user, password: f'[client]\nuser={user}\npassword="{password}"\n'
        for name, content in {
                'app-db-password': 'synthetic-test-user', 'mysql-db-password': 'synthetic-test-user',
                'app-redis-password': 'synthetic-test-redis', 'db-root-password': 'synthetic-test-root',
                'db-backup-password': 'syntheticbackuppassword0123',
                'mysql-root.cnf': client('root', 'synthetic-test-root'), 'mysql-app.cnf': client('bmh_test', 'synthetic-test-user'),
                'mysql-backup.cnf': client('bmh_backup', 'syntheticbackuppassword0123'),
                'redis.acl': (ROOT / 'tests/stack/redis.acl').read_text()}.items():
            (secrets / name).write_text(content)
            (secrets / name).chmod(0o444)
        # The host settings Ansible Configure writes; backup.sh reads the bucket and region from here.
        (self.work / '.deploy/environment').write_text(
            'BMH_ENVIRONMENT=staging\nBMH_BACKUP_BUCKET=synthetic-backups\nBMH_BACKUP_REGION=us-east-1\n')
        override = self.work / 'rehearsal.yml'
        override.write_text("""services:
  db:
    volumes: !reset []
    tmpfs: [/var/lib/mysql]
    command: [mysqld, --character-set-server=utf8mb4, --collation-server=utf8mb4_unicode_ci]
  redis:
    volumes: !reset []
  web: &test-app
    environment:
      BMH_DISPOSABLE_STACK: '1'
      AWS_EC2_METADATA_DISABLED: 'true'
      PYTHONPATH: /test-support:/app
    volumes:
      - ./support:/test-support:ro
  scheduler:
    <<: *test-app
  nginx:
    ports: !override ['127.0.0.1::443']
    networks:
      bmh-network:
        aliases: [phpmyadmin]
networks:
  bmh-network:
    internal: false
""")
        self.compose_command = [self.engine, 'compose', '--project-name', self.project,
            '--env-file', '/dev/null', '-f', 'docker-compose.prod.yml', '-f', str(override)]
        (self.work / 'bin/python3').symlink_to(sys.executable)
        # Only `aws` is a double: the pre-migration backup dumps the real MySQL and uploads to a local folder.
        sys.path.insert(0, str(ROOT / 'tests/support'))
        import fake_backup_cli
        sys.path.remove(str(ROOT / 'tests/support'))
        fake_backup_cli.install(self.work / 'bin', 'aws')
        # Add the fixture override to every Compose call of the real deploy script, and constrain
        # image pruning to this fixture's namespace. Everything else reaches the real engine.
        self.stub('docker', f"""import json, os, subprocess, sys, time
args = sys.argv[1:]
with open({str(self.work / 'docker-events.jsonl')!r}, 'a') as stream:
    stream.write(json.dumps([time.time(), args]) + '\\n')
if args[:1] == ['compose'] and '-f' not in args:
    args = ['compose', '-f', {str(self.work / 'docker-compose.prod.yml')!r}, '-f', {str(override)!r}, *args[1:]]
if args[:2] == ['image', 'ls']:
    sys.exit(subprocess.call([{self.engine!r}, *args, {self.project + ':*'!r}]))
os.execv({self.engine!r}, [{self.engine!r}, *args])
""")
        # Translate the host-only TLS probe to the fixture's ephemeral loopback
        # port, avoiding the user's ports 80/443. The actual HTTPS path is used, with the configured server name.
        self.stub('curl', f"""import os, subprocess, sys
command = {self.compose_command!r} + ['port', 'nginx', '443']
port = subprocess.check_output(command, text=True).strip().rsplit(':', 1)[1]
args = sys.argv[1:]
index = args.index('--resolve')
args[index + 1] = 'synthetic.example.test:' + port + ':127.0.0.1'
args = [a.replace('https://synthetic.example.test/', 'https://synthetic.example.test:' + port + '/') for a in args]
result = subprocess.run(['/usr/bin/curl', *args], capture_output=True, text=True)
with open({str(self.work / 'curl-debug.log')!r}, 'a') as stream:
    stream.write(str(args) + '\\n' + result.stderr + '\\n')
sys.stdout.write(result.stdout)
sys.stderr.write(result.stderr)
sys.exit(result.returncode)
""")

    DOMAIN = 'synthetic.example.test'

    def stub(self, name, code):
        path = self.work / 'bin' / name
        path.write_text('#!' + sys.executable + '\n' + code)
        path.chmod(0o755)

    def cleanup(self):
        if hasattr(self, 'compose_command'):
            subprocess.run(self.compose_command + ['down', '--volumes', '--remove-orphans'],
                cwd=self.work, env=self.environment, capture_output=True, timeout=90, check=False)
        for image in self.images:
            subprocess.run([self.engine, 'image', 'rm', image], capture_output=True, timeout=30, check=False)

    def running_image(self):
        return self.docker('inspect', '-f', '{{.Config.Image}}', self.compose('ps', '-q', 'web'))

    def deploy(self, *args):
        try:
            self.run_command(['bash', str(self.work / 'scripts/deploy.sh'), *args],
                             cwd=self.work, env=self.environment)
        except AssertionError as error:
            debug = self.work / 'curl-debug.log'
            details = debug.read_text() if debug.exists() else 'No HTTPS probe reached curl'
            logs = subprocess.run(self.compose_command + ['logs', '--tail', '15', 'nginx', 'web'],
                cwd=self.work, env=self.environment, capture_output=True, text=True, timeout=30)
            raise AssertionError(str(error) + '\nHTTPS diagnostics: ' + details[-2000:] + '\n' + logs.stdout[-3000:]) from None

    def test_swap_under_post_load_retained_assets_idempotent_rerun_rollback_and_maintenance(self):
        self.deploy(self.images[0])
        # Build the next candidate only after initial deployment cleanup, just as
        # a registry candidate is pulled immediately before its own deployment.
        recipe = self.work / 'Dockerfile.rehearsal'
        recipe.write_text(f'FROM {self.base}\nENV STATIC_FILE_VERSION=release-b\n'
            'LABEL io.bmh.app="true"\nUSER root\n'
            'RUN echo "release-b" > /app/app/static/rehearsal-cold.js\nUSER appuser\n')
        self.docker('build', '-f', str(recipe), '-t', self.images[1], str(self.work))
        self.compose('run', '--rm', '--no-deps', '-T', 'web', 'python', '/test-support/seed.py')
        self.compose('run', '--rm', '--no-deps', '-T', 'web', 'python', '-c', """
from app import create_app
from app.extensions import db
from app.models import Patient, FormResult
app = create_app()
with app.app_context():
    for index in range(2):
        patient = Patient(name='Synthetic Rehearsal', email=f'rehearsal-{index}@example.test', professional_id=1)
        db.session.add(patient)
        db.session.flush()
        db.session.add(FormResult(form_name='form1', user_identifier=patient.email,
            patient_id=patient.id, professional_id='1', form_token=f'rehearsal-form-{index}',
            submission_status='pending'))
    db.session.commit()
""")
        port = self.compose('port', 'nginx', '443').rsplit(':', 1)[1]
        base = 'https://' + self.DOMAIN + ':' + port
        context = ssl._create_unverified_context()
        stop = threading.Event()
        errors, submissions = [], []

        def submit(index):
            try:
                opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context),
                    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                html = opener.open(base + '/login', timeout=15).read().decode()
                token = re.search(r'name="csrf-token" content="([^"]+)"', html)[1]
                while not stop.is_set():
                    request = urllib.request.Request(base + f'/form1/save-answer?token=rehearsal-form-{index}&prof=1',
                        data=b'{"question_id":1,"answer":3}',
                        headers={'Content-Type': 'application/json', 'X-CSRFToken': token,
                                 'Referer': 'https://' + self.DOMAIN + '/login'}, method='POST')
                    with opener.open(request, timeout=15) as response:
                        self.assertEqual(response.status, 200)
                        self.assertTrue(json.load(response)['success'])
                    submissions.append(time.monotonic())
                    stop.wait(2)
            except Exception as error:
                errors.append(str(time.time()) + ' ' + str(error) + ' location=' + str(getattr(error, 'headers', {}).get('Location', '')))

        workers = [threading.Thread(target=submit, args=(index,)) for index in range(2)]
        for worker in workers: worker.start()
        try:
            self.deploy(self.images[1])
            # Cold previous-release asset remains available after its app is gone.
            with urllib.request.urlopen(base + '/static/releases/release-a/rehearsal-cold.js',
                                        context=context, timeout=15) as response:
                self.assertEqual(response.read().strip(), b'release-a')
            self.deploy(self.images[1])
            self.docker('image', 'inspect', self.images[0])
            # A rollback is the same command with the older image, still on the server.
            self.deploy(self.images[0])
        finally:
            stop.set()
            for worker in workers: worker.join(timeout=20)
        if errors:
            logs = self.compose('logs', '--no-color', 'nginx', 'web')
            relevant = [line for line in logs.splitlines() if any(term in line for term in
                (' 302 ', ' 502 ', ' 503 ', 'upstream:', 'connect() failed', 'prematurely closed'))]
            events = [json.loads(line) for line in (self.work / 'docker-events.jsonl').read_text().splitlines()]
            changes = [event for event in events if any(part in event[1] for part in ('stop', 'reload', '--scale'))]
            self.fail(str(errors) + '\n' + '\n'.join(relevant[-40:]) + '\nCutovers: ' + str(changes))
        self.assertGreater(len(submissions), 4)
        self.assertEqual(self.running_image(), self.images[0])
        self.compose('restart', 'nginx')
        # Docker may assign a new ephemeral published port on restart.
        port = self.compose('port', 'nginx', '443').rsplit(':', 1)[1]
        base = 'https://' + self.DOMAIN + ':' + port
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(base + '/static/releases/release-b/rehearsal-cold.js',
                                            context=context, timeout=5) as response:
                    self.assertEqual(response.read().strip(), b'release-b')
                break
            except urllib.error.URLError:
                if time.monotonic() >= deadline: raise
                time.sleep(.5)
        uploaded = lambda: [p for p in (self.work / 's3').rglob('*.sql.gz')]
        before = len(uploaded())
        self.deploy(self.images[1], '--maintenance')
        self.assertEqual(self.running_image(), self.images[1])
        # The maintenance deploy backed up the database, now with tables, before touching it.
        self.assertEqual(len(uploaded()), before + 1)
        self.assertTrue(all(re.fullmatch(r'mysql/pre-migration/bmh-staging-\d{4}(-\d{2}){4}-[a-f0-9]{8}\.sql\.gz',
                                         str(p.relative_to(self.work / 's3'))) for p in uploaded()))

        # With the app stopped, Nginx itself answers every URL with the static maintenance page.
        # This is the last step and the app stays stopped: a web container that is still starting ignores the
        # stop signal of the clean-up for its whole grace period.
        self.compose('stop', 'web')
        for path in ('/login', '/anything'):
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(base + path, context=context, timeout=10)
            response = raised.exception
            self.assertEqual(response.code, 503)
            self.assertEqual(response.headers['Retry-After'], '120')
            self.assertIn('no-store', response.headers['Cache-Control'])
            self.assertIn('Serviço temporariamente indisponível', response.read().decode())

    def test_database_and_redis_setting_changes_are_applied_and_an_unchanged_definition_is_left_alone(self):
        override = self.work / 'rehearsal.yml'
        text = override.read_text()
        # Keep the database files through the restart, as the server's volume does.
        volume_text = text.replace('    volumes: !reset []\n    tmpfs: [/var/lib/mysql]\n', '    volumes: !override [db_data:/var/lib/mysql]\n', 1)
        self.assertNotEqual(volume_text, text)
        override.write_text(volume_text)
        services = ('db', 'redis', 'nginx', 'phpmyadmin')
        containers = lambda: {service: self.compose('ps', '-q', service) for service in services}
        self.deploy(self.images[0])
        first = containers()
        self.assertTrue(all(first.values()), first)
        # The same definition again: Compose's hash matches, so no service is recreated.
        self.deploy(self.images[0])
        self.assertEqual(containers(), first)

        # A new MySQL flag and a new Redis flag, with no image change.
        changed = volume_text.replace('--collation-server=utf8mb4_unicode_ci]', '--collation-server=utf8mb4_unicode_ci, --max-connections=77]')
        changed = changed.replace('  redis:\n    volumes: !reset []\n', '  redis:\n    volumes: !reset []\n'
            '    command: !override [redis-server, --aclfile, /run/secrets/redis_acl, --maxmemory, 64mb]\n', 1)
        self.assertEqual(changed.count('max-connections=77') + changed.count('64mb'), 2)
        override.write_text(changed)
        self.deploy(self.images[0])
        second = containers()
        for service in ('db', 'redis'):
            self.assertNotEqual(second[service], first[service], service)
        for service in services[2:]:
            self.assertEqual(second[service], first[service], service)
        self.assertEqual(self.docker('exec', second['db'], 'mysql', '--defaults-extra-file=/run/secrets/mysql_root_cnf', '-N',
                                     '-e', 'SELECT @@max_connections'), '77')
        # The application user cannot CONFIG GET; INFO shows the limit it runs under.
        memory = self.docker('exec', second['redis'], 'redis-cli', '--user', 'bmh', '--pass', 'synthetic-test-redis', '--no-auth-warning', 'info', 'memory')
        self.assertIn(f'maxmemory:{64 * 1024 * 1024}', memory.split())
        self.assertEqual(self.running_image(), self.images[0])
        self.deploy(self.images[0])
        self.assertEqual(containers(), second)
