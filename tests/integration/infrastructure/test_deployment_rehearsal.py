"""Opt-in real deployment-script rehearsal; only uniquely owned Docker resources.

Runs the real scripts/deploy.sh from an installed release folder (ROOT/releases/<revision>, read-only, state in ROOT) with the production Compose
file, the production images, a real MySQL and Redis, and the real Ansible tasks that provision what the containers read: the password files
(tasks/configuration.yml) and the placeholder certificate (tasks/release.yml), run through sudo as on a server. This is CI integration, not live
AWS/staging acceptance.

What the fixture still replaces, and what that leaves for staging (each is needed to run safely outside AWS):
- MySQL's data directory is a tmpfs and Redis has no volume: the data is disposable. The second test restores a MySQL volume. Not validated here:
  the server's real volumes and their ownership.
- Nginx publishes 443 on a loopback port of Docker's choosing (the runner's 80 and 443 are not ours), and the client's name lookup is mapped to it.
  Not validated: the firewall, the public address, DNS.
- web and scheduler get a read-only test-support mount and BMH_DISPOSABLE_STACK, which load synthetic application secrets (no Parameter Store).
  Not validated: the real values of the application's secrets.
- Only `aws` is a double (backups go to a folder). Not validated: IAM, S3, SNS, CloudWatch.
- The Certbot-style publication is made with Certbot's image and a self-signed certificate. Not validated: public ACME issuance.
- `.env` and `.deploy/environment` are written by the test with synthetic values; the rest of what Configure writes is not run here.
Everything else is the production configuration: capabilities, users, read-only filesystems, mounts, health checks and file ownership are not overridden.
"""
import getpass
import hashlib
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
ANSIBLE = ROOT / 'infra/ansible'
# The two release folders the scenarios deploy from, as Ansible's source.yml installs them: ROOT/releases/<revision>.
REVISIONS = ('a' * 40, 'b' * 40)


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
        # The installed layout: one folder per revision, read-only, and everything they share (state, certificates, .env) in the folder above them.
        self.releases = [self.install_release(revision) for revision in REVISIONS]
        (self.work / 'host.lock').touch()  # the host lock: a file systemd-tmpfiles makes on a server
        shutil.copytree(ROOT / 'tests/stack', self.work / 'support')
        (self.work / 'support/sitecustomize.py').write_text(
            'from application import configure_test_secrets\nconfigure_test_secrets()\n')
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
            PYTHONDONTWRITEBYTECODE='1', BMH_RELEASE_DIR=str(self.releases[0]), BMH_LOCK_FILE=str(self.work / 'host.lock'),
            GUNICORN_WORKERS='1', GUNICORN_THREADS='2')
        self.environment.update(line.split('=', 1) for line in (ROOT / 'versions.env').read_text().splitlines()
                                if line and not line.startswith('#'))
        # The settings Ansible Configure writes on a real server; no live host credentials.
        (self.work / '.env').write_text(''.join(f"{name}='{self.environment[name]}'\n" for name in (
            'DOMAIN', 'DB_USER',
            'SECRET_KEY', 'RECAPTCHA_SITE_KEY', 'RECAPTCHA_SECRET_KEY', 'MAIL_SERVER', 'MAIL_USERNAME',
            'MAIL_PASSWORD', 'MAIL_DEFAULT_SENDER')))
        # The password files, the MySQL option files and the Redis users file: the real Configure tasks, with the owners and modes they set on a server.
        self.provision_secrets()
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
        self.compose_command = [self.engine, 'compose', '--project-name', self.project, '--project-directory', str(self.work),
            '--env-file', '/dev/null', '-f', str(self.releases[0] / 'docker-compose.prod.yml'), '-f', str(override)]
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
    # deploy.sh names the Compose files in COMPOSE_FILE (the release's, then the logging override); the fixture's override goes last.
    if os.environ.get('COMPOSE_FILE'):
        os.environ['COMPOSE_FILE'] += ':' + {str(override)!r}
    else:
        args = ['compose', '-f', {str(self.releases[0] / 'docker-compose.prod.yml')!r}, '-f', {str(override)!r}, *args[1:]]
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

    def deploy(self, *args, **environment):
        """The real deploy.sh of the release that goes with the image (the first image is revision a, the second is b), as CD runs it."""
        release = self.releases[1] if args and args[0] == self.images[1] else self.releases[0]
        try:
            self.run_command(['bash', str(release / 'scripts/deploy.sh'), *args], cwd=self.work, env=dict(self.environment, **environment))
        except AssertionError as error:
            debug = self.work / 'curl-debug.log'
            details = debug.read_text() if debug.exists() else 'No HTTPS probe reached curl'
            logs = subprocess.run(self.compose_command + ['logs', '--tail', '15', 'nginx', 'web'],
                cwd=self.work, env=self.environment, capture_output=True, text=True, timeout=30)
            raise AssertionError(str(error) + '\nHTTPS diagnostics: ' + details[-2000:] + '\n' + logs.stdout[-3000:]) from None

    # ---- What Ansible does on a server, run by its own tasks ----
    def install_release(self, revision):
        """The release folder tasks/source.yml leaves: one revision's files, unpacked with umask 077 and made read-only (mode a-w)."""
        folder = self.work / 'releases' / revision
        shutil.copytree(ROOT / 'scripts', folder / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        # The seccomp profile docker-compose.prod.yml gives web is part of the release, next to the Compose file.
        shutil.copytree(ROOT / 'deploy/seccomp', folder / 'deploy/seccomp')
        for name in ('docker-compose.prod.yml', 'versions.env'):
            shutil.copy(ROOT / name, folder)
        (folder / 'REVISION').write_text(revision + '\n')
        self.addCleanup(lambda: subprocess.run(['chmod', '-R', 'u+w', str(folder)], check=False))
        for directory, subdirectories, files in os.walk(folder, topdown=False):
            for name in files:
                path = Path(directory, name)
                path.chmod(0o500 if os.access(path, os.X_OK) else 0o400)
            Path(directory).chmod(0o500)
        return folder

    def ansible(self, tasks, become_user=None, **variables):
        """Run Ansible tasks on this machine as a play of the real playbooks does: the deploy user's sudo, the same variables, nothing else replaced."""
        import yaml  # only the runs that provision with Ansible have PyYAML; the module must import without it, as the other test images lack it
        folder = self.work / 'ansible'
        folder.mkdir(exist_ok=True)
        if not (folder / 'templates').exists():
            (folder / 'templates').symlink_to(ANSIBLE / 'templates')
        play = dict(name='Rehearsal', hosts='localhost', gather_facts=False, become=True,
                    vars=dict(bmh_root=str(self.work), bmh_user=getpass.getuser(), bmh_environment='staging', bmh_domain=self.DOMAIN, **variables),
                    tasks=tasks)
        if become_user:
            play['become_user'] = become_user
        (folder / 'play.yml').write_text(yaml.safe_dump([play]))
        env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_NOCOLOR='1')
        result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', 'play.yml'], cwd=folder, env=env,
                                capture_output=True, text=True, timeout=240)
        if result.returncode:
            self.fail(f'ansible-playbook failed ({result.returncode}):\n{result.stdout}\n{result.stderr}')
        return result.stdout

    @staticmethod
    def tasks(file, *names):
        import yaml
        tasks = {task['name']: task for task in yaml.safe_load((ANSIBLE / file).read_text())}
        return [tasks[name] for name in names]

    def provision_secrets(self):
        """Configure's own tasks (as root, as on a server) with synthetic parameter values: each file belongs to the one container user that reads it."""
        value = lambda text: {'Value': text}
        parameters = {'/bmh/staging/db-user': value('bmh_test'), '/bmh/staging/db-password': value('synthetic-test-user'),
                      '/bmh/staging/db-root-password': value('synthetic-test-root'), '/bmh/staging/db-backup-password': value('syntheticbackuppassword0123'),
                      '/bmh/staging/redis-password': value('synthetic-test-redis')}
        self.ansible(self.tasks('tasks/configuration.yml', 'Create operational directories without changing their contents',
                                'Create the secrets directory', 'Write the password files', 'Write the MySQL client option files',
                                'Write the Redis users file'), bmh_ssm=parameters)
        # The files are owned by uids 999 and 10001: only root can remove them.
        self.addCleanup(lambda: subprocess.run(['sudo', '-n', 'rm', '-rf', str(self.work / '.deploy/secrets'), str(self.work / 'nginx/tls')],
                                               capture_output=True, check=False))

    def provision_placeholder(self):
        """The task of deploy.yml that gives Nginx a certificate to start with, as that play runs it: the deploy user, and root for this task."""
        output = self.ansible(self.tasks('tasks/release.yml', 'Make sure Nginx has a certificate to start with') +
                              [{'ansible.builtin.debug': {'msg': 'OUTCOME {{ bmh_placeholder.stdout }}'}}], become_user=getpass.getuser())
        return re.search(r'OUTCOME ([^"\n]*)', output)[1]

    def leave_a_placeholder_to_the_deploy_user(self):
        """What the task did before it ran as root: a one-day self-signed bundle written by the deploy user with umask 077, plus the marker."""
        folder = self.work / 'nginx/tls'
        issued = Path(tempfile.mkdtemp(prefix=self.project + '-old-'))
        self.addCleanup(shutil.rmtree, issued, ignore_errors=True)
        self.run_command(['openssl', 'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-days', '1', '-keyout', str(issued / 'key.pem'),
                          '-out', str(issued / 'cert.pem'), '-subj', '/CN=' + self.DOMAIN, '-addext', 'subjectAltName=DNS:' + self.DOMAIN])
        for name in ('bundle.pem', 'bundle.pem.good'):
            descriptor = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'w') as bundle:
                bundle.write((issued / 'cert.pem').read_text() + (issued / 'key.pem').read_text())
        (folder / '.placeholder').touch()
        self.assertEqual(self.owner_and_mode(folder / 'bundle.pem'), (os.getuid(), '0o600'))

    def bundle_fingerprint(self):
        """The certificate in the bundle (its first block only; the key is never printed). Only root can read the bundle."""
        text = subprocess.run(['sudo', '-n', 'openssl', 'x509', '-noout', '-fingerprint', '-sha256', '-in', str(self.work / 'nginx/tls/bundle.pem')],
                              capture_output=True, text=True, check=True).stdout
        return text.strip().split('=', 1)[1].replace(':', '').lower()

    def served_fingerprint(self):
        port = int(self.compose('port', 'nginx', '443').rsplit(':', 1)[1])
        with socket.create_connection(('127.0.0.1', port), timeout=10) as connection:
            with ssl._create_unverified_context().wrap_socket(connection, server_hostname=self.DOMAIN) as tls:
                return hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()

    def owner_and_mode(self, path):
        status = Path(path).lstat()
        return status.st_uid, oct(status.st_mode & 0o777)

    def test_swap_under_post_load_retained_assets_idempotent_rerun_rollback_and_maintenance(self):
        # A fresh server: no active release and no certificate yet. Ansible's own task makes the placeholder Nginx starts with; the hardened Nginx
        # (no DAC_OVERRIDE) must read it, and the deploy establishes `current` itself.
        self.assertFalse(os.path.lexists(self.work / 'current'))
        self.assertEqual(self.provision_placeholder(), 'created the placeholder certificate')
        self.assertEqual(self.owner_and_mode(self.work / 'nginx/tls/bundle.pem'), (0, '0o600'))
        self.assertEqual(self.provision_placeholder(), 'kept the existing certificate')
        self.deploy(self.images[0])
        self.assertEqual(os.readlink(self.work / 'current'), 'releases/' + REVISIONS[0])
        self.assertFalse((self.work / '.deploy/previous-release').exists())
        # The release's own files stay read-only and its secrets are found in the shared state, not in it.
        self.assertFalse(os.access(self.releases[0] / 'REVISION', os.W_OK))
        self.assertFalse((self.releases[0] / '.deploy').exists())
        self.assertEqual(self.served_fingerprint(), self.bundle_fingerprint())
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
            self.assertEqual(os.readlink(self.work / 'current'), 'releases/' + REVISIONS[1])
            self.assertEqual((self.work / '.deploy/previous-release').read_text(), REVISIONS[0] + '\n')
            # Cold previous-release asset remains available after its app is gone.
            with urllib.request.urlopen(base + '/static/releases/release-a/rehearsal-cold.js',
                                        context=context, timeout=15) as response:
                self.assertEqual(response.read().strip(), b'release-a')
            self.deploy(self.images[1])
            self.docker('image', 'inspect', self.images[0])
            # A rollback is the same command with the older image, still on the server.
            self.deploy(self.images[0])
            self.assertEqual(os.readlink(self.work / 'current'), 'releases/' + REVISIONS[0])
            self.assertEqual((self.work / '.deploy/previous-release').read_text(), REVISIONS[1] + '\n')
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
        # The state a failed staging deploy left: the placeholder an older version wrote as the deploy user, which the hardened Nginx cannot read.
        self.leave_a_placeholder_to_the_deploy_user()
        with self.assertRaises(AssertionError) as failed:
            self.deploy(self.images[0], BMH_READY_TIMEOUT='60')
        # The failure is the one staging showed, not any failure: Nginx cannot read the bundle, and the deploy stops at its health check.
        message = str(failed.exception)
        self.assertIn('cannot load certificate "/etc/nginx/tls/bundle.pem"', message)
        self.assertIn('Permission denied', message)
        self.assertIn('did not become healthy', message)
        # Ansible repairs it, and the next deploy continues from the half-started stack with nothing removed by hand.
        self.assertTrue(self.provision_placeholder().startswith('repaired the placeholder certificate'))
        self.assertEqual(self.owner_and_mode(self.work / 'nginx/tls/bundle.pem'), (0, '0o600'))
        self.deploy(self.images[0])
        self.assertEqual(self.served_fingerprint(), self.bundle_fingerprint())
        # What Certbot's container publishes (root, 0600, replaced in place) is kept by the task, and Nginx still starts with a bundle only root reads.
        self.install_certificate_like_a_server()
        published = self.bundle_fingerprint()
        self.assertEqual(self.provision_placeholder(), 'kept the existing certificate')
        self.assertEqual(self.bundle_fingerprint(), published)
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
