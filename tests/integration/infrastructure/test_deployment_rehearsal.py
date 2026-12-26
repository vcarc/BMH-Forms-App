"""Opt-in real deployment-script rehearsal; only uniquely owned Docker resources.

Runs the real scripts/deploy.sh from an installed release folder (ROOT/releases/<revision>, read-only, state in ROOT) with the production Compose
file, the production images, a real MySQL and Redis, and the real Ansible tasks that provision what the containers read: the password files
(tasks/configuration.yml) and the placeholder certificate (tasks/release.yml), run through sudo as on a server. This is CI integration, not live
AWS/staging acceptance.

What the fixture still replaces, and what that leaves for staging (each is needed to run safely outside AWS):
- MySQL's data directory is a tmpfs and Redis has no volume: the data is disposable. keep_data_volumes gives a test the volumes. Not validated here:
  the server's real volumes and their ownership. MySQL's command is the production one, unchanged.
- Nginx publishes 443 on a loopback port of Docker's choosing (the runner's 80 and 443 are not ours), and the client's name lookup is mapped to it.
  Not validated: the firewall, the public address, DNS. The Compose network is Docker's default one; there is no network alias: Nginx finds phpMyAdmin (a real
  container of the production image) by its service name, as on a server, so a stopped phpMyAdmin is really unresolvable.
  Names are resolved by Docker's DNS, containers are really recreated and Nginx really reloads. The first test, where a rolling deploy starts a new web
  container with a new address, shows a failure to follow an address that changes.
- web and scheduler get a read-only test-support mount and BMH_DISPOSABLE_STACK, which load synthetic application secrets (no Parameter Store).
  Not validated: the real values of the application's secrets.
- Only `aws` is a double (backups go to a folder). Not validated: IAM, S3, SNS, CloudWatch.
- `certbot certonly` (the ACME call) is answered by the docker wrapper, and BMH_ACME_SERVER makes scripts/renew-certificate.sh treat the certificate as
  untrusted, as for a test CA; the certificate in Certbot's folder is self-signed. The rest of the real script runs: publication by the hardened Certbot
  service, the reload, the served-certificate check and the known-good copy. Not validated: public ACME issuance and the real trust chain.
- The `docker`, `curl` and `openssl` commands the scripts run are wrappers that hand every call to the real program, only with the Compose override added, the
  loopback port of the published 443 translated, and, when a test sets BMH_REHEARSAL_FAIL or BMH_REHEARSAL_RELEASE_NOT_SERVED, one chosen call made to fail the way
  a real failure of that command would (nginx -t, a reload, a public release check). Nothing else is simulated: Nginx, Docker's DNS and the HTTP answers are real.
- The rollback test runs the steps of .github/workflows/deploy-environment.yml. GitHub is replaced by a small loop that reads each step's `if`, `env` and script from
  that file; ssh runs its command on this machine, and the docker wrapper stands for the registry: it maps the ghcr.io digests to images built here. Not
  validated: GitHub's own runner, the SSH connection, the registry, the Configure step, the browser acceptance check (a test can only make it fail), the
  certificate step (its script has its own test here, above) and the systemd units.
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
import urllib.parse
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
        for release, image in zip((REVISIONS[0],), self.images):
            recipe = self.work / 'Dockerfile.rehearsal'
            # The label gives this rehearsal's release-a its own image ID. Docker refuses to remove an ID that another repository also tags, and
            # deploy.sh ignores that error: with an ID shared by two rehearsals, a clean-up that wrongly removed the previous image would go unnoticed.
            recipe.write_text(f'FROM {base}\nENV STATIC_FILE_VERSION={release}\n'
                f'LABEL io.bmh.app="true" rehearsal="{self.project}"\nUSER root\n'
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
            GUNICORN_WORKERS='1', GUNICORN_THREADS='2', PHPMYADMIN_PORT='0')  # 0: Docker assigns a free port when the container starts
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
            'BMH_ENVIRONMENT=staging\nBMH_DOMAIN=synthetic.example.test\nBMH_BACKUP_BUCKET=synthetic-backups\nBMH_BACKUP_REGION=us-east-1\n'
            'BMH_BACKUP_SERVER=synthetic-server\nBMH_BACKUP_METRIC_REGION=us-east-1\nBMH_ALERT_TOPIC_ARN=arn:aws:sns:us-east-1:000000000000:synthetic\n')
        override = self.work / 'rehearsal.yml'
        override.write_text("""services:
  db:
    volumes: !reset []
    tmpfs: [/var/lib/mysql]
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
# The registry, for the rollback test only: ghcr.io digests are images built here, and a container started from one reports the digest, as on a server.
digests_file = {str(self.work / 'digests.json')!r}
if os.path.exists(digests_file):
    digests = json.load(open(digests_file))
    if args[:1] == ['login']:
        sys.stdin.read()
        sys.exit(0)
    args = [digests.get(argument, argument) for argument in args]
    for name in ('BMH_APP_IMAGE', 'BMH_NGINX_IMAGE'):
        if name in os.environ:
            os.environ[name] = digests.get(os.environ[name], os.environ[name])
    if args[:1] == ['inspect'] and any('.Config.Image' in argument for argument in args):
        result = subprocess.run([{self.engine!r}, *args], stdout=subprocess.PIPE, text=True)
        output = result.stdout
        for digest, local in digests.items():
            output = output.replace(local, digest)
        sys.stdout.write(output)
        sys.exit(result.returncode)
if args[:1] == ['compose'] and '-f' not in args:
    # deploy.sh names the Compose files in COMPOSE_FILE (the release's, then the logging override); the fixture's override goes last.
    if os.environ.get('COMPOSE_FILE'):
        os.environ['COMPOSE_FILE'] += ':' + {str(override)!r}
    else:
        args = ['compose', '-f', {str(self.releases[0] / 'docker-compose.prod.yml')!r}, '-f', {str(override)!r}, *args[1:]]
if 'certonly' in args:
    sys.exit(0)  # scripts/renew-certificate.sh asking Certbot to issue: the one call that needs the public ACME service
# BMH_REHEARSAL_FAIL='test:N' or 'reload:N': the Nth `nginx -t` (or `nginx -s reload`) the deploy asks for is run for real, with an argument the real Nginx
# rejects: a configuration file that does not exist, or a signal that does not exist. The failure, its message and its exit status are Nginx's own.
fail = os.environ.get('BMH_REHEARSAL_FAIL')
if fail and 'exec' in args:
    kind, number = fail.split(':')
    signature = ['nginx', '-t'] if kind == 'test' else ['nginx', '-s', 'reload']
    if args[-len(signature):] == signature:
        counts_file = {str(self.work / 'fail-counts.json')!r}
        counts = json.load(open(counts_file)) if os.path.exists(counts_file) else {{}}
        counts[kind] = counts.get(kind, 0) + 1
        json.dump(counts, open(counts_file, 'w'))
        if counts[kind] == int(number):
            # What a visitor gets at the moment the call fails, and whether the candidate web container is running by then: the candidate must not be reachable.
            try:
                port = subprocess.check_output({self.compose_command!r} + ['port', 'nginx', '443'], text=True).strip().rsplit(':', 1)[1]
                seen = subprocess.run(['/usr/bin/curl', '--silent', '--insecure', '--max-time', '10', '--resolve', 'synthetic.example.test:' + port + ':127.0.0.1',
                                       '-D', '-', '-o', '/dev/null', 'https://synthetic.example.test:' + port + '/login'], capture_output=True, text=True).stdout
                running = subprocess.check_output({self.compose_command!r} + ['ps', '-q', '--status', 'running', 'web'], text=True).split()
            except Exception as error:
                seen, running = 'unavailable: ' + str(error), []
            json.dump({{'response': seen, 'web_running': len(running)}}, open({str(self.work / 'at-failure.json')!r}, 'w'))
            args = args + ['-c', '/nonexistent/nginx.conf'] if kind == 'test' else args[:-1] + ['bogus']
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
if os.environ.get('BMH_REHEARSAL_RELEASE_NOT_SERVED') and '--fail' in args:
    open({str(self.work / 'release-not-served')!r}, 'w').close()  # proof that this failure was reached
    sys.exit(22)  # the check that asks whether visitors get the new release; the maintenance probe (no --fail) still reaches the real Nginx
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

        # Same translation for the script that asks which certificate Nginx serves on port 443 (`openssl s_client`); every other openssl call is real.
        real_openssl = shutil.which('openssl')
        self.stub('openssl', f"""import os, subprocess, sys
args = sys.argv[1:]
if args[:1] == ['s_client']:
    command = {self.compose_command!r} + ['port', 'nginx', '443']
    port = subprocess.check_output(command, text=True).strip().rsplit(':', 1)[1]
    args = [a.replace('127.0.0.1:443', '127.0.0.1:' + port) for a in args]
os.execv({real_openssl!r}, [{real_openssl!r}, *args])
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
            return self.run_command(['bash', str(release / 'scripts/deploy.sh'), *args], cwd=self.work, env=dict(self.environment, **environment))
        except AssertionError as error:
            debug = self.work / 'curl-debug.log'
            details = debug.read_text() if debug.exists() else 'No HTTPS probe reached curl'
            logs = subprocess.run(self.compose_command + ['logs', '--tail', '15', 'nginx', 'web'],
                cwd=self.work, env=self.environment, capture_output=True, text=True, timeout=30)
            raise AssertionError(str(error) + '\nHTTPS diagnostics: ' + details[-2000:] + '\n' + logs.stdout[-3000:]) from None

    def deploy_result(self, release, **environment):
        """deploy.sh of `release` with the first image, for a deploy that may stop: the test reads its exit status and output."""
        return subprocess.run(['bash', str(release / 'scripts/deploy.sh'), self.images[0]], cwd=self.work,
                              env=dict(self.environment, **environment), capture_output=True, text=True, timeout=900, check=False)

    def deploy_that_cannot_start(self, line, options):
        """The second release with `options` added after `line` of its Compose file, which the service refuses: the deploy fails and puts the previous one back."""
        definition = self.releases[1] / 'docker-compose.prod.yml'
        original = definition.read_text()
        self.assertIn(line, original)
        definition.chmod(0o600)
        definition.write_text(original.replace(line, line + options, 1))
        failed = self.deploy_result(self.releases[1])
        definition.write_text(original)
        self.assertNotEqual(failed.returncode, 0, failed.stdout)
        self.assertIn('restarting the previous image and configuration', failed.stderr)
        return failed

    def keep_data_volumes(self):
        """MySQL and Redis are recreated in this test, so their data must outlive the container, as the server's volumes do. Returns the override."""
        override = self.work / 'rehearsal.yml'
        text = override.read_text()
        kept = text.replace('    volumes: !reset []\n    tmpfs: [/var/lib/mysql]\n', '    volumes: !override [db_data:/var/lib/mysql]\n', 1)
        kept = kept.replace('  redis:\n    volumes: !reset []\n', '', 1)
        self.assertIn('db_data:/var/lib/mysql', kept)
        self.assertNotIn('  redis:', kept)
        override.write_text(kept)
        return kept

    # ---- What Ansible does on a server, run by its own tasks ----
    def install_release(self, revision):
        """The release folder tasks/source.yml leaves: one revision's files, unpacked with umask 077 and made read-only (mode a-w)."""
        folder = self.work / 'releases' / revision
        shutil.copytree(ROOT / 'scripts', folder / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        # The seccomp profile docker-compose.prod.yml gives web is part of the release, next to the Compose file.
        shutil.copytree(ROOT / 'deploy/seccomp', folder / 'deploy/seccomp')
        shutil.copytree(ROOT / 'deploy/phpmyadmin', folder / 'deploy/phpmyadmin')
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

    def ansible(self, tasks, become_user=None, environment=None, **variables):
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
        env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_NOCOLOR='1', **(environment or {}))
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
        # Registered before anything is made, so a run that stops partway still removes what root already wrote.
        self.addCleanup(self.remove_root_owned_files, '.deploy/secrets', '.deploy/letsencrypt', 'nginx/tls')
        self.parameters, self.writes = {}, 0
        self.write_parameters(**{'db-user': 'bmh_test', 'db-password': 'synthetic-test-user', 'db-root-password': 'synthetic-test-root',
                                 'db-backup-password': 'syntheticbackuppassword0123', 'redis-password': 'synthetic-test-redis'})

    def write_parameters(self, **values):
        """What writing a parameter and running Configure does: a new version, then Configure's own tasks, which write the files and name their revisions."""
        self.writes += 1
        for name, value in values.items():
            name = '/bmh/staging/' + name.replace('_', '-')
            version = self.parameters.get(name, {}).get('Version', 0) + 1
            self.parameters[name] = {'Value': value, 'Version': version, 'LastModifiedDate': f'2026-12-01T00:00:{self.writes:02d}+00:00'}
        output = self.ansible(self.tasks('tasks/configuration.yml', 'Create operational directories without changing their contents',
                                         "Create Certbot's private folder", 'Name the configuration revisions', 'Create the secrets directory',
                                         'Write the password files', 'Write the MySQL client option files', 'Write the Redis users file') +
                              [{'ansible.builtin.debug': {'msg': 'REVISIONS {{ bmh_db_revision }} {{ bmh_redis_revision }}'}}], bmh_ssm=self.parameters)
        revisions = dict(zip(('DB_CONFIG_REVISION', 'REDIS_CONFIG_REVISION'), re.search(r'REVISIONS (r\w+) (r\w+)', output).groups()))
        self.environment.update(revisions)
        settings = [line for line in (self.work / '.env').read_text().splitlines() if line.split('=')[0] not in revisions]
        (self.work / '.env').write_text(''.join(line + '\n' for line in settings + [f'{name}={value}' for name, value in revisions.items()]))

    def remove_root_owned_files(self, *folders):
        """The secrets belong to uids 999 and 10001, Certbot's folder and the certificate files to root: only root can remove them.
        Root removes only these folders, and only when each really is inside this test's own temporary folder (a link on the way is not followed)."""
        for folder in folders:
            target = self.work / folder
            if not target.exists() and not target.is_symlink():
                continue
            real = Path(os.path.realpath(target))
            if not self.work.name.startswith('bmh-deploy-check-') or self.work.parent != Path(tempfile.gettempdir()).resolve() \
                    or real != self.work / folder:
                continue
            subprocess.run(['sudo', '-n', 'rm', '-rf', '--one-file-system', '--', str(real)], capture_output=True, check=False)

    def provision_placeholder(self):
        """The task of deploy.yml that gives Nginx a certificate to start with, as that play runs it: the deploy user, and root for this task."""
        output = self.ansible(self.tasks('tasks/release.yml', 'Make sure Nginx has a certificate to start with') +
                              [{'ansible.builtin.debug': {'msg': 'OUTCOME {{ bmh_placeholder.stdout }}'}}], become_user=getpass.getuser())
        return re.search(r'OUTCOME ([^"\n]*)', output)[1]

    def record_previous_images(self):
        """What the deploy playbook writes for CD's rollback before it deploys (tasks/release.yml), read from the containers that run now."""
        runner = self.work / 'runner-temp'
        runner.mkdir(exist_ok=True)
        self.ansible(self.tasks('tasks/release.yml', 'Read the images running before this deploy', 'Record the images running before this deploy'),
                     become_user=getpass.getuser(), environment={'RUNNER_TEMP': str(runner)}, bmh_compose_project=self.project)
        return json.loads((runner / 'previous-images.json').read_text())

    def assert_the_record_names_the_release_that_runs(self, revision):
        """The record is the running images and the commit they were built from, and that commit is the release folder whose files rollback would use."""
        record = self.record_previous_images()
        label = lambda service: self.docker('inspect', '-f', '{{index .Config.Labels "org.opencontainers.image.revision"}}', self.compose('ps', '-q', service))
        self.assertEqual(record, {'image': self.running_image(), 'nginx_image': self.docker('inspect', '-f', '{{.Config.Image}}', self.compose('ps', '-q', 'nginx')),
                                  'revision': revision, 'image_revision': label('web'), 'nginx_revision': label('nginx')})
        self.assertRegex(record['image_revision'] + record['nginx_revision'], r'^[0-9a-f]{80}$')
        self.assertTrue((self.work / 'releases' / revision / 'docker-compose.prod.yml').is_file())
        self.assertEqual(os.readlink(self.work / 'current'), 'releases/' + revision)

    def data_services_up(self):
        """MySQL and Redis started the way deploy.sh starts them (same Compose files and variable files), so it finds them unchanged and keeps them."""
        release = self.releases[0]
        files = f'{release / "docker-compose.prod.yml"}:{self.work / "rehearsal.yml"}'
        self.run_command([self.engine, 'compose', '--project-directory', str(self.work), '--env-file', str(release / 'versions.env'),
                          '--env-file', str(self.work / '.env'), 'up', '-d', '--wait', '--wait-timeout', '180', '--no-deps', 'db', 'redis'],
                         cwd=self.work, env=dict(self.environment, COMPOSE_FILE=files, BMH_RELEASE_DIR=str(release)))

    def sql(self, statement):
        return self.docker('exec', self.compose('ps', '-q', 'db'), 'mysql', '--defaults-extra-file=/run/secrets/mysql_root_cnf', '-N', 'bmh_db', '-e', statement)

    def an_existing_database_at_its_first_revision(self):
        """An application database made by the first migration only (forward, no downgrade) and holding synthetic rows: what a server has before an upgrade."""
        self.data_services_up()
        self.compose('run', '--rm', '--no-deps', '-T', 'web', 'python', '-c', """
from application import create_stack_migration_app
from flask_migrate import upgrade
from app import database
app = create_stack_migration_app()
with app.app_context():
    upgrade(directory=database.MIGRATIONS, revision='25bbdd55ead1')
""")
        self.sql("INSERT INTO cvs_member (id, id_dav, cpf, full_name) VALUES (1, 'SYN1', '000.000.000-91', 'Synthetic Migration One'), "
                 "(2, 'SYN2', '000.000.000-92', 'Synthetic Migration Two')")
        self.assertEqual(self.sql('SELECT version_num FROM alembic_version'), '25bbdd55ead1')
        self.assertEqual(self.sql("SELECT GROUP_CONCAT(host) FROM mysql.user WHERE user='root'"), 'localhost')
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cvs_member'), '2')

    def lineage(self, days):
        """A self-signed certificate in Certbot's own folder, made by the production Certbot service (root, its capabilities, read-only filesystem)."""
        domain = self.DOMAIN
        self.compose('run', '--rm', '--no-deps', '-T', '--entrypoint', 'sh', 'certbot', '-ec',
                     f'mkdir -p /etc/letsencrypt/live/{domain} && cd /etc/letsencrypt/live/{domain} && '
                     f'openssl req -x509 -nodes -newkey rsa:2048 -days {days} -keyout privkey.pem -out fullchain.pem '
                     f'-subj /CN={domain} -addext subjectAltName=DNS:{domain} > /dev/null 2>&1')

    def host_environment(self):
        """What systemd hands the units: the settings Ansible wrote to .deploy/environment."""
        lines = (self.work / '.deploy/environment').read_text().splitlines()
        return dict(line.split('=', 1) for line in lines if '=' in line)

    def run_through_current(self, script, *args, **environment):
        """A script of the active release started the way a unit starts it: through the `current` link, as the deploy user."""
        return subprocess.run(['bash', str(self.work / 'current/scripts' / script), *args], cwd=self.work, capture_output=True, text=True, timeout=300,
                              env=dict(self.environment, **self.host_environment(), **environment))

    def trust_the_served_certificate(self):
        """The certificate Nginx serves now, as curl's only trust anchor from here on (what the fixture's test CA would be on a server): later probes verify it normally."""
        port = int(self.compose('port', 'nginx', '443').rsplit(':', 1)[1])
        with socket.create_connection(('127.0.0.1', port), timeout=10) as connection:
            with ssl._create_unverified_context().wrap_socket(connection, server_hostname=self.DOMAIN) as tls:
                (self.work / 'served.pem').write_text(ssl.DER_cert_to_PEM_cert(tls.getpeercert(binary_form=True)))
        self.environment['CURL_CA_BUNDLE'] = str(self.work / 'served.pem')

    def pinned_probes(self):
        """How many of the host's HTTPS probes had to skip the chain check for the placeholder (they are pinned to its key)."""
        log = self.work / 'curl-debug.log'
        return sum('--pinnedpubkey' in line for line in log.read_text().splitlines()) if log.exists() else 0

    def publish_with_the_real_script(self):
        """scripts/renew-certificate.sh as the timer runs it, with the real Certbot service and the real reload; only the ACME call is answered by a double."""
        acme = {'BMH_ACME_SERVER': 'https://acme.invalid/directory'}
        before = self.bundle_fingerprint()
        # A certificate that expires within a day (a synthetic one-day certificate) is refused before anything is published.
        self.lineage(1)
        refused = self.run_through_current('renew-certificate.sh', **acme)
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertIn('The certificate expires within a day', refused.stderr)
        self.assertEqual(self.bundle_fingerprint(), before)
        # A good one is published by Certbot's container (root, 0600), served after the reload, and becomes the known-good copy.
        self.lineage(30)
        result = self.run_through_current('renew-certificate.sh', **acme)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('The certificate bundle is published', result.stdout)
        self.assertIn('Nginx serves the published certificate', result.stdout)
        self.assertNotEqual(self.bundle_fingerprint(), before)
        self.assertEqual(self.served_fingerprint(), self.bundle_fingerprint())
        for name in ('bundle.pem', 'bundle.pem.good'):
            self.assertEqual(self.owner_and_mode(self.work / 'nginx/tls' / name), (0, '0o600'), name)
        self.assertFalse(os.access(self.work / 'nginx/tls/bundle.pem', os.R_OK), 'the deploy user cannot read the published bundle')
        good = subprocess.run(['sudo', '-n', 'openssl', 'x509', '-noout', '-fingerprint', '-sha256', '-in', str(self.work / 'nginx/tls/bundle.pem.good')],
                              capture_output=True, text=True, check=True).stdout.strip().split('=', 1)[1].replace(':', '').lower()
        self.assertEqual(good, self.bundle_fingerprint())
        # The same certificate again changes nothing.
        again = self.run_through_current('renew-certificate.sh', **acme)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn('The certificate bundle is unchanged', again.stdout)
        # Until now every probe met the placeholder and was let through pinned to its key (the marker holds it). From here the served certificate is one curl is told
        # to trust, so the probes of the deploys and the restore below verify it normally.
        self.assertGreater(self.pinned_probes(), 0, 'the placeholder state was never exercised')
        self.trust_the_served_certificate()

    def operational_scripts_work_through_current(self):
        """The backup and the health check against the deployed stack: its real database and backup account, its real secret files, no AWS."""
        import gzip
        uploaded = lambda: {p for p in (self.work / 's3').rglob('*.sql.gz')}
        before = uploaded()
        result = self.run_through_current('backup.sh', 'daily')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        new = uploaded() - before
        self.assertEqual(len(new), 1, new)
        (dump,) = new
        key = str(dump.relative_to(self.work / 's3'))
        self.assertRegex(key, r'^mysql/daily/bmh-staging-\d{4}(-\d{2}){4}-[a-f0-9]{8}\.sql\.gz$')
        with gzip.open(dump, 'rt', errors='replace') as stream:
            text = stream.read()
        # A real dump of the migrated database, not an empty file the double accepted.
        self.assertIn('CREATE TABLE `alembic_version`', text)
        self.assertIn('CREATE TABLE `form_result`', text)
        self.assertIn('put-metric-data', (self.work / 'fake-calls.jsonl').read_text())
        # The weekly and boot-time check: containers, HTTPS and the certificate's remaining days. The served certificate is self-signed, and curl was told to trust it.
        checked = self.run_through_current('server-maintenance.sh', 'check')
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertNotIn('ALERT', checked.stderr)
        return key

    def known_good_survives_a_failed_publication(self):
        """A good certificate is published but Nginx cannot load it (its configuration no longer validates): the script puts the known-good bundle back."""
        routing = self.work / '.deploy/routing/web.conf'
        working = routing.read_text()
        known_good = self.bundle_fingerprint()
        self.lineage(60)
        routing.write_text('this is not nginx configuration;\n')  # the file deploy.sh writes and Nginx includes: `nginx -t` now fails
        try:
            failed = self.run_through_current('renew-certificate.sh', BMH_ACME_SERVER='https://acme.invalid/directory')
        finally:
            routing.write_text(working)
        self.assertNotEqual(failed.returncode, 0, failed.stdout)
        self.assertIn('Nginx did not serve the new certificate bundle', failed.stderr)
        self.assertIn('Putting the last known-good certificate bundle back', failed.stderr)
        # The published certificate was replaced by the known-good one, and Nginx still serves it.
        self.assertEqual(self.bundle_fingerprint(), known_good)
        self.assertEqual(self.served_fingerprint(), known_good)
        self.assertEqual(self.owner_and_mode(self.work / 'nginx/tls/bundle.pem'), (0, '0o600'))
        self.compose('exec', '-T', 'nginx', 'nginx', '-t')

    def synthetic_rows(self):
        """The synthetic users and the one patient this test added, counted through the application's own configuration."""
        code = ("from app import create_app\nfrom app.models import User, Patient\napp = create_app()\nwith app.app_context():\n"
                "    print(User.query.count(), Patient.query.filter_by(email='restore-check@example.test').count())")
        return self.compose('run', '--rm', '--no-deps', '-T', 'web', 'python', '-c', code).splitlines()[-1]

    def seed_synthetic_rows(self):
        self.compose('run', '--rm', '--no-deps', '-T', 'web', 'python', '/test-support/seed.py')
        self.compose('run', '--rm', '--no-deps', '-T', 'web', 'python', '-c', """
from app import create_app
from app.extensions import db
from app.models import Patient
app = create_app()
with app.app_context():
    db.session.add(Patient(name='Synthetic Restore Check', email='restore-check@example.test', professional_id=1))
    db.session.commit()
""")
        self.assertRegex(self.synthetic_rows(), r'^[1-9]\d* 1$')

    # ---- phpMyAdmin: private to the host ----
    def phpmyadmin_port(self):
        """The loopback port Docker assigned; read at each use, because a restarted container can get another one."""
        return int(self.compose('port', 'phpmyadmin', '80').rsplit(':', 1)[1])

    def phpmyadmin_session(self, user, password, **extra):
        """Log in through the published loopback port, as an SSH tunnel would reach it. Returns a function that requests a path with the session cookies, or
        None when the login form comes back (the login was refused)."""
        base = f"http://127.0.0.1:{self.phpmyadmin_port()}/index.php"
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        token = lambda page: re.search(r'name="token" value="([^"]+)"', page).group(1)

        def request(route='', fields=None, files=None):
            url = base + route
            data, headers = None, {}
            if files:
                boundary = uuid4().hex
                parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode() for name, value in (fields or {}).items()]
                parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{name}.sql"\r\nContent-Type: application/sql\r\n\r\n'.encode()
                          + content + b'\r\n' for name, content in files.items()]
                data, headers = b''.join(parts) + f'--{boundary}--\r\n'.encode(), {'Content-Type': f'multipart/form-data; boundary={boundary}'}
            elif fields is not None:
                data = urllib.parse.urlencode(fields, doseq=True).encode()
            with opener.open(urllib.request.Request(url, data, headers), timeout=60) as response:
                return response.read().decode(errors='replace')
        login_page = request()
        fields = dict({'pma_username': user, 'pma_password': password, 'server': '1', 'token': token(login_page)}, **extra)
        page = request('', fields)
        if 'name="pma_username"' in page:
            return None
        request.token = lambda: token(request('?route=/'))
        return request

    def assert_phpmyadmin_is_private_and_takes_only_the_application_account(self):
        bindings = json.loads(self.docker('inspect', '-f', '{{json .NetworkSettings.Ports}}', self.compose('ps', '-q', 'phpmyadmin')))
        self.assertEqual([b['HostIp'] for b in bindings['80/tcp']], ['127.0.0.1'])
        self.assertIsNone(json.loads(self.docker('inspect', '-f', '{{json .NetworkSettings.Ports}}', self.compose('ps', '-q', 'db'))).get('3306/tcp'))
        # Not reachable on any other address of this host.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(('192.0.2.1', 9))
            other = probe.getsockname()[0]
        if not other.startswith('127.'):
            port = self.phpmyadmin_port()
            with self.assertRaises(OSError):
                socket.create_connection((other, port), timeout=3).close()
        # The application account logs in (and a server name posted in the form is ignored: the server is always db); root and an empty password do not.
        session = self.phpmyadmin_session(self.environment['DB_USER'], self.environment['DB_PASSWORD'], pma_servername='example.invalid')
        self.assertIsNotNone(session)
        self.assertIsNone(self.phpmyadmin_session('root', self.environment['DB_ROOT_PASSWORD']))
        self.assertIsNone(self.phpmyadmin_session(self.environment['DB_USER'], ''))
        self.assertIsNone(self.phpmyadmin_session('root', ''))
        # What the administrators use it for, through the same tunnel: import a SQL file, export it back, log out (a POST in phpMyAdmin 5.2). The table is
        # synthetic and removed again, so the database the rest of the scenario checks is as it was.
        table = 'rehearsal_pma_import'
        try:
            token = session.token()
            imported = session('?route=/import', {'token': token, 'db': 'bmh_db', 'import_type': 'database', 'format': 'sql', 'charset_of_file': 'utf-8',
                                                  'allow_interrupt': 'yes', 'skip_queries': '0', 'MAX_FILE_SIZE': '52428800'},
                               {'import_file': f'CREATE TABLE {table} (id INT PRIMARY KEY, v VARCHAR(20));\nINSERT INTO {table} VALUES (1, "synthetic-row");\n'.encode()})
            self.assertIn('Import has been successfully finished', imported)
            self.assertEqual(self.sql(f'SELECT v FROM {table}'), 'synthetic-row')
            exported = session('?route=/export', {'token': token, 'db': 'bmh_db', 'export_type': 'database', 'what': 'sql', 'quick_or_custom': 'quick',
                                                  'output_format': 'sendit', 'compression': 'none', 'format': 'sql', 'filename_template': '@DATABASE@',
                                                  'charset': 'utf-8', 'sql_structure_or_data': 'structure_and_data', 'table_select[]': table,
                                                  'table_structure[]': table, 'table_data[]': table,
                                                  # The export form's own defaults, checked: without them phpMyAdmin leaves out CREATE TABLE and the backquotes.
                                                  'sql_create_table': 'something', 'sql_backquotes': 'something'})
            self.assertIn(f'CREATE TABLE `{table}`', exported)
            self.assertIn('synthetic-row', exported)
            session('?route=/logout', {'token': token})
            self.assertNotIn('bmh_db', session('?route=/'))      # the cookies no longer open the database: the login form is back
        finally:
            self.sql(f'DROP TABLE IF EXISTS {table}')
        # Without Nginx's old body limit the limits are PHP's: they keep the imports the administrators do.
        limits = self.docker('exec', self.compose('ps', '-q', 'phpmyadmin'), 'php', '-r',
                             'echo ini_get("upload_max_filesize"), " ", ini_get("post_max_size"), " ", ini_get("memory_limit");')
        self.assertEqual(limits, '50M 50M 256M')

    # ---- What a visitor gets, from the real Nginx over real HTTPS ----
    def public(self, path):
        """(status, lower-case headers) of one request to the published 443, without following redirects."""
        port = self.compose('port', 'nginx', '443').rsplit(':', 1)[1]

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
        try:
            with opener.open(f'https://{self.DOMAIN}:{port}{path}', timeout=15) as response:
                return response.status, {name.lower(): value for name, value in response.headers.items()}
        except urllib.error.HTTPError as error:
            return error.code, {name.lower(): value for name, value in error.headers.items()}

    def eventually(self, condition, message, seconds=120):
        deadline = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), deadline, message)
            time.sleep(1)

    def answers(self, path='/login'):
        """(status, release header) of a public request, or None while nothing answers."""
        try:
            status, headers = self.public(path)
        except OSError:
            return None
        return status, headers.get('x-bmh-release')

    def state(self, container, field):
        return self.docker('inspect', '-f', '{{' + field + '}}', container)

    def running_services(self):
        return set(self.docker('ps', '--filter', 'label=com.docker.compose.project=' + self.project, '--format',
                               '{{.Label "com.docker.compose.service"}}').split())

    def assert_the_maintenance_page_is_served(self):
        """What protects the site, from the real Nginx: every request gets 503 with Retry-After and no-store, and none carries a release header (only the
        application sends one, so its absence shows nothing of the application is answering)."""
        status, headers = self.public('/login')
        self.assertEqual(status, 503, headers)
        self.assertIn('retry-after', headers)
        self.assertEqual(headers.get('cache-control'), 'no-store')
        self.assertNotIn('x-bmh-release', headers)

    def assert_the_branded_page(self):
        """The logo is served by Nginx itself while the application is stopped."""
        status, headers = self.public('/maintenance/logo.png')
        self.assertEqual((status, headers.get('content-type')), (200, 'image/png'))

    def restored_data(self):
        """What the database holds, read as MySQL root: no application container is needed, so a closed site stays closed while it is checked."""
        return self.docker('exec', self.compose('ps', '-q', 'db'), 'mysql', '--defaults-extra-file=/run/secrets/mysql_root_cnf', '-N', '-e',
                           "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'bmh_db'; SELECT COUNT(*) FROM bmh_db.user; "
                           "SELECT version_num FROM bmh_db.alembic_version")

    def assert_the_site_is_closed_and_the_state_says_so(self, web_containers, data):
        """A failed attempt to reopen the site leaves it closed, and what is written down is what runs. Each check is its own subtest, so one failure does not hide
        the others: what a visitor gets, the markers, the routing file, the containers (no application container runs and none the attempt started is left) and
        the restored data, which a failed attempt must not touch."""
        with self.subTest('visitors get the maintenance page and no release header'):
            self.assert_the_maintenance_page_is_served()
        with self.subTest('the restore marker is kept and the new release is not marked as live'):
            self.assertTrue((self.work / '.deploy/restore-in-progress').exists())
            self.assertFalse((self.work / '.deploy/new-release-live').exists())
        with self.subTest('the routing file is the maintenance route'):
            self.assertEqual((self.work / '.deploy/routing/web.conf').read_text(), 'server 127.0.0.1:5000;\n')
        with self.subTest('no application container runs and the candidate is gone'):
            self.assertFalse({'web', 'scheduler', 'phpmyadmin'} & self.running_services())
            # Whatever remains was there before: the attempt's own container is gone (a recreate may also have replaced the old, stopped one).
            self.assertLessEqual(set(self.compose('ps', '-a', '-q', 'web').split()), web_containers)
        with self.subTest('the restored data is intact'):
            self.assertEqual(self.restored_data(), data)

    def restore_through_current(self, key, context):
        """The operator's procedure of scripts/restore.sh, command by command, on the deployed stack and the backup just taken."""
        dump = str(self.work / 's3' / key)   # the file the operator downloads from S3 (the double) and copies to the server
        rows = self.synthetic_rows()
        marker = self.work / '.deploy/restore-in-progress'
        services = self.running_services
        # 0. Closing the site fails (the first `nginx -t` is rejected by the real Nginx) while the application serves: nothing is stopped, the previous routing is
        # back, no restore window is open, visitors still get the application, the data is untouched and a restore is refused because maintenance was not entered.
        routing = self.work / '.deploy/routing/web.conf'
        routing_before, data_before = routing.read_text(), self.restored_data()
        (self.work / 'fail-counts.json').unlink(missing_ok=True)
        failed = self.run_through_current('restore.sh', 'maintenance-on', BMH_REHEARSAL_FAIL='test:1')
        with self.subTest('closing the site fails where it was injected'):
            self.assertNotEqual(failed.returncode, 0, failed.stdout)
            counts = json.loads((self.work / 'fail-counts.json').read_text())
            self.assertGreaterEqual(counts.get('test', 0), 1, counts)
            self.assertIn('Previous routing restored and Nginx reloaded; public HTTP recovery was not verified', failed.stderr)
        with self.subTest('the application and the scheduler keep running and visitors get the release'):
            self.assertTrue({'nginx', 'web', 'scheduler'} <= services())
            status, headers = self.public('/login')
            self.assertEqual((status, headers.get('x-bmh-release')), (200, REVISIONS[0]))
        with self.subTest('the routing file is as it was and no restore window is open'):
            self.assertEqual(routing.read_text(), routing_before)
            self.assertFalse(marker.exists())
        with self.subTest('the data is intact'):
            self.assertEqual(self.restored_data(), data_before)
        with self.subTest('a restore is refused because maintenance was not entered'):
            refused = self.run_through_current('restore.sh', dump)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('Run scripts/restore.sh maintenance-on first', refused.stderr)
        (self.work / 'fail-counts.json').unlink(missing_ok=True)
        # 1. Maintenance: the marker is written and everything that writes to the database stops; Nginx, MySQL and Redis stay up and the page says so.
        entered = self.run_through_current('restore.sh', 'maintenance-on')
        self.assertEqual(entered.returncode, 0, entered.stdout + entered.stderr)
        self.assertTrue(marker.exists())
        self.assertTrue({'nginx', 'db', 'redis'} <= services())
        self.assertFalse({'web', 'scheduler', 'phpmyadmin'} & services())
        self.assert_the_maintenance_page_is_served()
        with self.subTest('the branded page while the application is stopped'):
            self.assert_the_branded_page()
        # A normal deploy refuses to start the application during the window, and the restore refuses a database that still has tables.
        with self.assertRaises(AssertionError) as refused:
            self.deploy(self.images[0])
        self.assertIn('A database restore did not finish', str(refused.exception))
        not_empty = self.run_through_current('restore.sh', dump)
        self.assertNotEqual(not_empty.returncode, 0)
        self.assertIn('is not empty; nothing was restored', not_empty.stderr)
        # 2. The operator empties the database on purpose, as MySQL root, then restores the backup file. The database is
        # recreated as it was created (character set, collation, no default encryption), which is what a real restore needs.
        database = self.compose('ps', '-q', 'db')
        self.docker('exec', database, 'mysql', '--defaults-extra-file=/run/secrets/mysql_root_cnf', '-e',
                    "DROP DATABASE bmh_db; CREATE DATABASE bmh_db DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT ENCRYPTION='N'")
        restored = self.run_through_current('restore.sh', dump)
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        self.assertIn('Restore complete', restored.stdout)
        # The application stays stopped, with the marker, until the documented deploy.
        self.assertTrue(marker.exists())
        self.assertFalse({'web', 'scheduler'} & services())
        # 3. The deploy that ends the window fails where it could reopen the site by accident, and the site stays closed each time: the old web container is stopped
        # and the candidate is a new one, so a failed switch would send visitors straight to it.
        web_containers = set(self.compose('ps', '-a', '-q', 'web').split())
        data = self.restored_data()
        self.assertEqual(len(data.splitlines()), 3, data)   # tables, users and the schema revision, as the restore left them
        for label, failure, reached, expected in (
                ('nginx -t fails before the site is closed', {'BMH_REHEARSAL_FAIL': 'test:1'}, ('test', 1), 'Nginx could not be switched to the maintenance page'),
                ('a reload fails when the new release is switched in', {'BMH_REHEARSAL_FAIL': 'reload:2'}, ('reload', 2), 'did not serve the new release'),
                ('the reload works but the release is not served', {'BMH_REHEARSAL_RELEASE_NOT_SERVED': '1', 'BMH_SMOKE_ATTEMPTS': '2'}, None, 'did not serve the new release')):
            with self.subTest(label):
                (self.work / 'fail-counts.json').unlink(missing_ok=True)
                (self.work / 'release-not-served').unlink(missing_ok=True)
                (self.work / 'at-failure.json').unlink(missing_ok=True)
                failed = None
                try:
                    self.deploy(self.images[0], '--maintenance', **failure)
                except AssertionError as error:
                    failed = str(error)
                with self.subTest('the deploy exits unsuccessfully'):
                    self.assertIsNotNone(failed, 'the deploy succeeded')
                with self.subTest('the intended failure was reached, not an earlier one'):
                    if reached:
                        counts = json.loads((self.work / 'fail-counts.json').read_text())
                        self.assertGreaterEqual(counts.get(reached[0], 0), reached[1], counts)
                    else:
                        self.assertTrue((self.work / 'release-not-served').exists())
                if reached == ('reload', 2):
                    with self.subTest('while the candidate runs, a visitor still gets the maintenance page and nothing of the application'):
                        seen = json.loads((self.work / 'at-failure.json').read_text())
                        self.assertGreaterEqual(seen['web_running'], 1, 'the candidate was not running when the switch failed')
                        response = seen['response'].lower()
                        self.assertIn(' 503', response.splitlines()[0])
                        self.assertIn('retry-after:', response)
                        self.assertNotIn('x-bmh-release:', response)
                self.assert_the_site_is_closed_and_the_state_says_so(web_containers, data)
                with self.subTest('the failure says what happened'):
                    self.assertIn(expected, failed or '')
        # 4. Nginx restarts, as a reboot or a crash would restart it, while the application is stopped: it must start and the site must still be the maintenance page.
        self.compose('restart', 'nginx')
        with self.subTest('Nginx starts while the application is stopped'):
            deadline = time.monotonic() + 60
            while self.docker('inspect', '-f', '{{.State.Health.Status}}', self.compose('ps', '-q', 'nginx')) != 'healthy':
                self.assertLess(time.monotonic(), deadline, 'Nginx did not start while the application is stopped')
                time.sleep(1)
        self.assert_the_site_is_closed_and_the_state_says_so(web_containers, data)
        # 5. The same command without the failure ends the window, with no phpMyAdmin started by hand: the data is back, the site answers and the marker is gone.
        self.deploy(self.images[0], '--maintenance')
        self.assertFalse(marker.exists())
        self.assertFalse((self.work / '.deploy/new-release-live').exists())
        self.assertNotIn('127.0.0.1:5000', (self.work / '.deploy/routing/web.conf').read_text())
        self.assertTrue({'web', 'scheduler', 'phpmyadmin', 'nginx'} <= services())
        self.assertEqual(self.synthetic_rows(), rows)
        status, headers = self.public('/login')
        self.assertEqual((status, headers.get('x-bmh-release')), (200, REVISIONS[0]))
        # phpMyAdmin is back, private again, and nothing public answers for it.
        self.assertEqual(self.public('/admin/phpmyadmin/')[0], 404)
        self.assert_phpmyadmin_is_private_and_takes_only_the_application_account()

    def recovery_diagnostics(self, web, nginx, old, new):
        """Whether the application answers Nginx's own container at its present address, and which address Nginx still calls. Only reads; never raises."""
        def output(*command):
            try:
                result = subprocess.run([self.engine, *command], capture_output=True, text=True, timeout=60, check=False)
                return (result.stdout + result.stderr).strip()
            except subprocess.SubprocessError as error:
                return type(error).__name__
        ask = lambda address, path: output('exec', nginx, 'wget', '-S', '-T', '5', '-O', '/dev/null', f'http://{address}:5000{path}')
        calls = [line for line in output('logs', '--tail', '2000', nginx).splitlines() if 'upstream: "' in line]
        return '\n'.join((
            f'Application address before the outage: {old}; now: {new}',
            'Application container: ' + output('inspect', '-f', '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}} restarts={{.RestartCount}}', web),
            f'GET /health at {new} from the Nginx container:\n{ask(new, "/health")}',
            f'GET /login at {new} from the Nginx container:\n{ask(new, "/login")}',
            f'GET /login at {old} from the Nginx container:\n{ask(old, "/login")}',
            'Route:\n' + (self.work / '.deploy/routing/web.conf').read_text(),
            f'Last of {len(calls)} upstream errors in the Nginx log:', *calls[-5:]))

    def the_application_recovers_by_itself_from_a_database_outage(self, release):
        """A Gunicorn worker is replaced while MySQL does not answer: the new one cannot start, so Gunicorn stops and Docker's restart policy starts the
        container again until MySQL is back. The container can then have another address, which Nginx must follow. Nothing is restarted, reloaded or deployed."""
        web, nginx, database = (self.compose('ps', '-q', service) for service in ('web', 'nginx', 'db'))
        address = lambda container: self.docker('inspect', '-f', '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}', container)
        restarts = lambda: int(self.state(web, '.RestartCount'))
        eventually, served = self.eventually, lambda: self.answers() == (200, release)
        # Docker gives a starting container the lowest free address. Another container takes it while web is stopped, so web gets a higher one, and then leaves:
        # the next start of web moves. A rolling deploy leaves the same gap when it removes the previous web container.
        self.compose('stop', 'web')
        network = self.docker('inspect', '-f', '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{end}}', nginx)
        holder = self.docker('run', '-d', '--network', network, '--entrypoint', 'sleep', self.base, '600')
        self.addCleanup(lambda: subprocess.run([self.engine, 'rm', '-f', holder], capture_output=True, check=False))
        self.docker('start', web)
        self.docker('rm', '-f', holder)
        self.compose('exec', '-T', 'nginx', 'nginx', '-s', 'reload')
        eventually(served, 'the application did not serve before the outage')
        before, restarts_before = address(web), restarts()
        # A reload replaces Nginx's workers and a restart replaces everything: the same workers mean that neither happened.
        workers = lambda: [line.split()[0] for line in self.compose('exec', '-T', 'nginx', 'ps', '-o', 'pid,args').splitlines() if 'nginx: worker process' in line]
        eventually(lambda: len(workers()) and 'shutting down' not in self.compose('exec', '-T', 'nginx', 'ps', '-o', 'pid,args'), 'the old Nginx workers did not end')
        nginx_before = self.docker('inspect', '-f', '{{.State.StartedAt}}', nginx), workers()
        self.docker('pause', database)
        try:
            # What max_requests does, at a moment the test chooses: one worker ends and Gunicorn starts another.
            self.docker('exec', web, 'python', '-c', '''
import os, pathlib, signal
processes = {int(p.name): (p / "stat").read_text().rsplit(")", 1)[1].split() for p in pathlib.Path("/proc").iterdir() if p.name.isdigit() and int(p.name) != os.getpid()}
gunicorn = [pid for pid in processes if b"gunicorn" in pathlib.Path(f"/proc/{pid}/cmdline").read_bytes()]
workers = [pid for pid in gunicorn if int(processes[pid][1]) in gunicorn and int(processes[pid][1]) != 1]
os.kill(workers[0], signal.SIGTERM)
''')
            eventually(lambda: restarts() > restarts_before, 'the restart policy did not restart the application')
            self.assertIn('Worker failed to boot', self.compose('logs', '--no-color', 'web'))
            self.assert_the_maintenance_page_is_served()
        finally:
            self.docker('unpause', database)
        try:
            eventually(served, 'visitors did not get the application back over HTTPS after MySQL returned')
        except AssertionError as error:
            raise AssertionError(f'{error}\n{self.recovery_diagnostics(web, nginx, before, address(web))}') from None
        self.assertNotEqual(address(web), before, 'the address did not change, so this run proved nothing about Nginx following it')
        self.assertEqual(self.compose('ps', '-q', 'web'), web)
        self.assertEqual((self.docker('inspect', '-f', '{{.State.StartedAt}}', nginx), workers()), nginx_before, 'Nginx was restarted or reloaded')

    def visitors_are_served_during_a_redis_outage(self, release):
        """Redis stops answering: the pages stay up over HTTPS and the limit on shared-result checks holds in the worker's memory. When Redis is back the limiter
        counts there again. Nothing is restarted. (The health route's answer during the outage is tested by tests/integration/outage_recovery.sh.)"""
        web, redis = self.compose('ps', '-q', 'web'), self.compose('ps', '-q', 'redis')
        started = lambda: (self.state(web, '.State.StartedAt'), self.state(web, '.RestartCount'))
        before = started()
        limiter = lambda *args: self.docker('exec', redis, 'redis-cli', '--user', 'bmh', '--pass', 'synthetic-test-redis', '--no-auth-warning', '-n', '1', *args)
        counters = lambda: limiter('keys', 'LIMIT*').split()
        limited = '/verify-share/synthetic-share-0'   # 10 requests a minute from one address
        self.assertEqual(self.answers(limited), (200, release))
        self.assertTrue(counters(), 'the limiter does not count in Redis, so this run proves nothing')
        self.docker('pause', redis)
        try:
            self.assertEqual(self.answers(), (200, release))
            statuses = [(self.answers(limited) or (None,))[0] for _ in range(12)]
            self.assertEqual(statuses, [200] * 10 + [429] * 2)
        finally:
            self.docker('unpause', redis)
        for key in counters():
            limiter('del', key)
        # The limiter looks for Redis again after a pause that grows with each failure.
        self.eventually(lambda: self.answers(limited) and counters(), 'the limiter did not count in Redis again')
        self.assertEqual(self.answers(), (200, release))
        self.assertEqual(started(), before)

    def a_cancelled_switch_keeps_the_running_release(self, image):
        """The deploy is stopped (SIGTERM) in both steps of the switch: when Nginx knows the new container but sends it nothing, and when the new container is selected
        but the old Nginx workers may still be busy. Each time the release that ran before is routed again and everything the deploy added is gone."""
        routing, marker = self.work / '.deploy/routing/web.conf', self.work / '.deploy/new-release-live'
        route = routing.read_text()
        containers = lambda: {service: self.compose('ps', '-a', '-q', service) for service in ('web', 'scheduler', 'nginx')}
        release = lambda: (os.readlink(self.work / 'current'), (self.work / '.deploy/previous-release').read_text())
        before = containers(), release(), self.answers()
        for step, reached in (('the new container is introduced', lambda text: ' down;' in text),
                              ('the new container is selected', lambda text: text != route and ' down;' not in text)):
            with self.subTest(step), open(self.work / 'cancelled.log', 'w+') as log:
                process = subprocess.Popen(['bash', str(self.releases[0] / 'scripts/deploy.sh'), image], cwd=self.work, env=self.environment,
                                           stdout=log, stderr=subprocess.STDOUT)
                try:
                    deadline = time.monotonic() + 180
                    while not reached(routing.read_text()):
                        if process.poll() is not None or time.monotonic() > deadline:
                            self.fail('the deploy never came to this step:\n' + (self.work / 'cancelled.log').read_text()[-3000:])
                        time.sleep(.01)
                    process.terminate()
                    status = process.wait(timeout=120)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                output = (self.work / 'cancelled.log').read_text()[-3000:]
                self.assertEqual(status, 143, output)
                self.assertNotIn('could not route back', output)
                self.assertEqual(routing.read_text(), route, output)
                self.assertFalse(marker.exists(), output)
                self.assertEqual((containers(), release(), self.answers()), before, output)

    def the_stack_recovers_when_containers_start_in_the_wrong_order(self, release):
        """After a reboot Docker starts the containers without Compose's order. The worst one: Nginx before the application, and the application and the scheduler while
        MySQL and Redis are down. This is only the order; a real reboot (Docker, systemd, the timers) is checked on staging (docs/OPERATIONS.md)."""
        service_ids = lambda: {service: self.compose('ps', '-q', service) for service in ('nginx', 'phpmyadmin', 'web', 'scheduler', 'redis', 'db')}
        ids, data = service_ids(), self.restored_data()
        healthy = lambda service: self.state(ids[service], '.State.Health.Status') == 'healthy'
        self.docker('stop', *ids.values())
        for service in ('nginx', 'phpmyadmin', 'web', 'scheduler'):
            self.docker('start', ids[service])
        for service in ('web', 'scheduler'):
            self.eventually(lambda: int(self.state(ids[service], '.RestartCount')) > 0, f'{service} was not restarted while MySQL was down')
            self.assertFalse(healthy(service), service)
        self.eventually(lambda: self.answers() == (503, None), 'Nginx did not serve the maintenance page while the application could not start', 60)
        self.docker('start', ids['redis'], ids['db'])
        self.eventually(lambda: self.answers() == (200, release), 'visitors did not get the application back', 180)
        for service in ('nginx', 'web', 'scheduler', 'redis', 'db'):
            self.eventually(lambda: healthy(service), f'{service} did not become healthy')
        self.assertEqual(service_ids(), ids)
        self.assertEqual(self.restored_data(), data)
        # What systemd runs after every boot.
        checked = self.run_through_current('server-maintenance.sh', 'check')
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertNotIn('ALERT', checked.stderr)
        # A Docker runtime change (tasks/packages.yml) stops the whole stack with Compose before the packages change; the deploy of the same CD run brings all of it
        # back: MySQL and Redis are the same containers with the same data, and every service runs again.
        self.compose('stop')
        self.assertEqual(self.compose('ps', '-q'), '')
        self.deploy(self.images[0])
        after = service_ids()
        self.assertEqual((after['db'], after['redis']), (ids['db'], ids['redis']))
        for service in ('nginx', 'web', 'scheduler', 'redis', 'db'):
            self.eventually(lambda: self.state(after[service], '.State.Health.Status') == 'healthy', f'{service} did not become healthy after the full stop')
        self.assertEqual(self.state(after['phpmyadmin'], '.State.Running'), 'true')
        self.assertEqual(self.restored_data(), data)
        self.assertEqual(self.answers(), (200, release))

    # ---- CD: the deploy job of .github/workflows/deploy-environment.yml ----
    # Steps this machine cannot run; they count as successful when their condition lets them run. Every `uses` step is in the same position.
    NOT_RUN = ('Configure the server with Ansible', 'Check HTTPS, assets and deployed version', 'Collect server diagnostics')

    def redis_counters_and_cache_survive_restart_and_rewrite(self):
        """The production rate limiter (its Lua scripts, which Redis records as transactions) and a cache entry, read back after Redis replays its file."""
        def python(code):
            return self.docker('exec', self.compose('ps', '-q', 'web'), 'python', '-c', """
import redis
from limits import parse, storage, strategies
password = open('/run/secrets/redis_password').read().strip()
limiter = strategies.FixedWindowRateLimiter(storage.storage_from_string(f'redis://bmh:{password}@redis:6379/1'))
rule = parse('100/hour')
""" + code)

        def healthy(container):
            deadline = time.monotonic() + 60
            while self.docker('inspect', '-f', '{{.State.Health.Status}}', container) != 'healthy':
                self.assertLess(time.monotonic(), deadline, 'Redis did not become healthy over its existing data')
                time.sleep(1)

        redis = lambda database, *args: self.docker('exec', self.compose('ps', '-q', 'redis'), 'redis-cli', '--user', 'bmh', '--pass',
                                                    'synthetic-test-redis', '--no-auth-warning', '-n', database, *args)
        hit = lambda times: python(f'for _ in range({times}): assert limiter.hit(rule, "rehearsal")')
        used = lambda: int(python('print(100 - limiter.get_window_stats(rule, "rehearsal").remaining)'))

        def recreate_and_check(count):
            before = self.compose('ps', '-q', 'redis')
            self.compose('up', '-d', '--no-deps', '--force-recreate', 'redis')
            after = self.compose('ps', '-q', 'redis')
            self.assertNotEqual(after, before)
            healthy(after)
            self.assertEqual(used(), count)
            key = redis('1', 'keys', 'LIMITS:*rehearsal*')
            self.assertTrue(key and '\n' not in key, key)
            self.assertGreater(int(redis('1', 'ttl', key)), 0)                  # still expires: never a counter that blocks for ever
            self.assertEqual(redis('0', 'keys', 'LIMITS:*'), '')                 # in the limiter's own database
            self.assertEqual(redis('0', 'get', 'bmh:rehearsal:persisted'), 'synthetic-value')
            self.assertGreater(int(redis('0', 'ttl', 'bmh:rehearsal:persisted')), 0)
            self.assertNotIn('errorstat_NOPERM', redis('0', 'info', 'errorstats'))
            self.assertNotIn('NOPERM', self.docker('logs', after))
            for login in ((), ('--user', 'default', '--pass', 'synthetic-test-redis')):
                refused = subprocess.run([self.engine, 'exec', after, 'redis-cli', *login, '--no-auth-warning', 'get', 'bmh:rehearsal:persisted'],
                                         capture_output=True, text=True, timeout=30, check=False)
                self.assertNotIn('synthetic-value', refused.stdout)
                self.assertRegex(refused.stdout + refused.stderr, 'NOAUTH|WRONGPASS')

        hit(3)
        self.assertEqual(redis('0', 'setex', 'bmh:rehearsal:persisted', '3600', 'synthetic-value'), 'OK')
        recreate_and_check(3)

        # An AOF rewrite, then more writes after it. No user may ask for one, so this Redis is told to rewrite as soon as the file grows.
        override = self.work / 'rehearsal.yml'
        text = override.read_text()
        production = __import__('yaml').safe_load((ROOT / 'docker-compose.prod.yml').read_text())['services']['redis']['command']
        command = production + ['--auto-aof-rewrite-min-size', '1kb', '--auto-aof-rewrite-percentage', '1']
        override.write_text(text.replace('  web: &test-app\n', f'  redis:\n    command: !override {json.dumps(command)}\n  web: &test-app\n', 1))
        self.compose('up', '-d', '--no-deps', 'redis')
        healthy(self.compose('ps', '-q', 'redis'))
        hit(20)
        deadline = time.monotonic() + 60
        while not re.search(r'aof_rewrites:[1-9]', redis('0', 'info', 'persistence')) or 'aof_rewrite_in_progress:1' in redis('0', 'info', 'persistence'):
            self.assertLess(time.monotonic(), deadline, 'Redis did not rewrite its append-only file')
            hit(1)
            time.sleep(1)
        hit(2)
        total = used()
        override.write_text(text)
        recreate_and_check(total)

    def test_credentials_rotate_without_losing_access(self):
        """The MySQL passwords, then the application's alone and the Redis one alone, on a deployed stack: deferred, interrupted after MySQL accepted the
        new ones, a failed start of each service restored, and completed. test_cd_rollback_after_a_password_rotation_keeps_the_current_passwords changes all four in one deploy."""
        old = {'root': 'synthetic-test-root', 'app': 'synthetic-test-user', 'backup': 'syntheticbackuppassword0123'}
        # Characters SQL and option files must escape, except where the host scripts require letters and digits (the backup account).
        new = {'root': 'root"two\\ & \'quoted\' $x', 'app': 'app"two\\ & \'quoted\' $x', 'backup': 'rotatedbackuppassword456789'}
        users = {'root': 'root', 'app': 'bmh_test', 'backup': 'bmh_backup'}

        logs_in = lambda account, password: self.mysql_accepts(users[account], password)

        def assert_accepted(passwords, expected=True):
            for account, password in passwords.items():
                self.assertEqual(logs_in(account, password), expected, account)

        application_reaches_its_services = lambda: self.application_reaches_its_services(self.compose('ps', '-q', 'web'))

        def backup_works():
            count = len(list((self.work / 's3').rglob('*.sql.gz')))
            result = self.run_through_current('backup.sh', 'manual')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(len(list((self.work / 's3').rglob('*.sql.gz'))), count + 1)

        secrets = lambda: sorted(path.name for path in (self.work / '.deploy/secrets').iterdir())
        self.keep_data_volumes()
        self.provision_placeholder()
        self.first_rollout_from_unnamed_files(application_reaches_its_services)
        self.assertEqual(self.running_image(), self.images[0])
        self.sql("INSERT INTO cvs_member (id, id_dav, cpf, full_name) VALUES (1, 'SYN1', '000.000.000-91', 'Synthetic Rotation')")
        assert_data_is_kept = lambda: self.assertEqual(self.sql('SELECT full_name FROM cvs_member'), 'Synthetic Rotation')
        before = {service: self.compose('ps', '-q', service) for service in ('db', 'web')}
        first_files = secrets()
        self.write_parameters(db_root_password=new['root'], db_password=new['app'], db_backup_password=new['backup'])

        # Not authorized: nothing changes.
        deferred = self.deploy_result(self.releases[0], BMH_ALLOW_DOWNTIME='0')
        self.assertEqual(deferred.returncode, 75, deferred.stdout + deferred.stderr)
        assert_accepted(old)
        assert_accepted(new, False)
        application_reaches_its_services()
        backup_works()

        # Interrupted after MySQL accepted the new passwords and before anything was recreated: both work, also after a restart, and the containers keep
        # the files they were created with (both passwords log in now, so only the files show which one a container reads).
        accounts = dict(self.environment, BMH_DB_CONTAINER=before['db'])
        for _ in range(2):
            self.run_command(['bash', str(self.releases[0] / 'scripts/database-accounts.sh'), 'prepare'], cwd=self.work, env=accounts)
        self.docker('restart', before['db'], before['web'])
        self.data_services_healthy(before['db'], before['web'])
        for service in ('db', 'web'):
            self.assertEqual(self.docker('exec', before[service], 'cat', '/run/secrets/db_password'), old['app'], service)
        assert_accepted(old)
        assert_accepted(new)
        application_reaches_its_services()
        backup_works()

        # MySQL crash-loops with the new definition: the previous one is restored with the running application, and both passwords still work.
        crashed = self.deploy_that_cannot_start('      --innodb-log-buffer-size=16M\n', '      --no-such-option\n')
        db = self.compose('ps', '-q', 'db')
        self.data_services_healthy(db)
        self.assertEqual(self.state(db, '.HostConfig.RestartPolicy.Name'), 'unless-stopped')
        assert_accepted(old)
        assert_accepted(new)
        application_reaches_its_services()
        assert_data_is_kept()

        # MySQL is recreated and Redis fails to start with the new release's definition: Redis is restored by the active release's definition, and the
        # application stays stopped against that mixture. Both MySQL passwords are still accepted.
        failed = self.deploy_that_cannot_start('      - redis-server\n', '      - --no-such-directive\n      - "1"\n')
        self.assertEqual(self.state(self.compose('ps', '-q', 'redis'), '.State.Health.Status'), 'healthy')
        self.assertEqual(self.compose('ps', '-q', '--status', 'running', 'web'), '')
        assert_accepted(old)
        assert_accepted(new)

        # The next deploy completes it: the application runs on the new passwords, the old ones are gone and so are their files.
        completed = self.deploy_result(self.releases[0])
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        assert_accepted(new)
        assert_accepted(old, False)
        application_reaches_its_services()
        backup_works()
        assert_data_is_kept()
        self.assertEqual(len(secrets()), len(first_files), secrets())
        printed = ''.join(result.stdout + result.stderr for result in (deferred, crashed, failed, completed))
        for password in [*new.values(), *old.values()]:
            self.assertNotIn(password, printed)
            self.assertNotIn(password, self.docker('inspect', self.compose('ps', '-q', 'db'), self.compose('ps', '-q', 'web')))

        # A retirement that stopped half way: root still accepts an earlier password as its second one. The next deploy, which changes only the
        # application's password, discards it; root and the backup account keep their passwords.
        quoted = lambda text: "'%s'" % text.replace('\\', '\\\\').replace("'", "''")
        names = {'root': "'root'@'localhost'", 'app': "'bmh_test'@'%'"}
        for account, name in names.items():
            # One statement batch: the session stays authenticated while the primary password changes and changes back.
            self.sql(f"ALTER USER {name} IDENTIFIED BY 'earlierpassword'; ALTER USER {name} IDENTIFIED BY {quoted(new[account])} RETAIN CURRENT PASSWORD")
        self.sql(f"ALTER USER {names['app']} DISCARD OLD PASSWORD")
        self.assertTrue(logs_in('root', 'earlierpassword'))
        self.write_parameters(db_password='application-only')
        self.deploy(self.images[0])
        self.assertFalse(logs_in('root', 'earlierpassword'))
        assert_accepted({**new, 'app': 'application-only'})
        assert_accepted({'app': new['app']}, False)
        application_reaches_its_services()
        backup_works()
        assert_data_is_kept()

        # The Redis password: Redis, web and the scheduler change together, and what Redis holds stays.
        redis = lambda password, *args: self.docker('exec', self.compose('ps', '-q', 'redis'), 'redis-cli', '--user', 'bmh', '--pass', password,
                                                    '--no-auth-warning', *args)
        self.assertEqual(redis('synthetic-test-redis', 'set', 'bmh:rehearsal:rotation', 'kept'), 'OK')
        self.write_parameters(redis_password='rotated redis & "quoted" password')
        self.deploy(self.images[0])
        self.assertEqual(redis('rotated redis & "quoted" password', 'get', 'bmh:rehearsal:rotation'), 'kept')
        # redis-cli prints the refused login on stderr and the refused command on stdout.
        refused = subprocess.run([self.engine, 'exec', self.compose('ps', '-q', 'redis'), 'redis-cli', '--user', 'bmh', '--pass', 'synthetic-test-redis',
                                  '--no-auth-warning', 'ping'], capture_output=True, text=True, timeout=30, check=False)
        self.assertIn('WRONGPASS', refused.stderr)
        self.assertIn('NOAUTH', refused.stdout)
        application_reaches_its_services()

    def first_rollout_from_unnamed_files(self, application_reaches_its_services):
        """A server that last ran a release without configuration revisions: its containers mount the unnamed files. A password change is refused there, a
        failed data service is put back on those files, and the same release then moves to revisions without touching them."""
        secrets = self.work / '.deploy/secrets'
        current = (self.environment['DB_CONFIG_REVISION'], self.environment['REDIS_CONFIG_REVISION'])
        for file in [path for revision in current for path in secrets.glob('*.' + revision)]:
            self.run_command(['sudo', '-n', 'cp', '-p', '--', str(file), str(file.with_suffix(''))])
        unnamed = sorted(path.name for path in secrets.iterdir() if not re.search(r'\.r[0-9a-f]{16}$', path.name))
        for name in ('DB_CONFIG_REVISION', 'REDIS_CONFIG_REVISION'):
            del self.environment[name]
        settings = self.work / '.env'
        settings.write_text(''.join(line for line in settings.read_text().splitlines(True) if '_CONFIG_REVISION=' not in line))
        self.deploy(self.images[0])
        label = lambda service: self.state(self.compose('ps', '-q', service), 'index .Config.Labels "io.bmh.config-revision"')
        self.assertEqual((label('db'), label('redis')), ('', ''))

        # Configure of the new release names revisions; a changed database password is refused and nothing changes.
        self.write_parameters(db_password='changedtooearly')
        refused = self.deploy_result(self.releases[0])
        self.assertNotEqual(refused.returncode, 0, refused.stdout)
        self.assertIn('before this server ran a release with configuration revisions', refused.stderr)
        self.assertEqual((label('db'), label('redis')), ('', ''))
        application_reaches_its_services()
        self.write_parameters(db_password='synthetic-test-user')

        # Redis fails to start with the new definition: the previous one comes back, reading the unnamed files.
        self.deploy_that_cannot_start('      - redis-server\n', '      - --no-such-directive\n      - "1"\n')
        self.assertEqual(self.state(self.compose('ps', '-q', 'redis'), '.State.Health.Status'), 'healthy')
        self.assertEqual(label('redis'), '')

        completed = self.deploy_result(self.releases[0])
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual((label('db'), label('redis')), (self.environment['DB_CONFIG_REVISION'], self.environment['REDIS_CONFIG_REVISION']))
        self.assertEqual(sorted(path.name for path in secrets.iterdir() if not re.search(r'\.r[0-9a-f]{16}$', path.name)), unnamed)
        application_reaches_its_services()

    def data_services_healthy(self, *containers):
        deadline = time.monotonic() + 180
        while any(self.docker('inspect', '-f', '{{.State.Health.Status}}', container) != 'healthy' for container in containers):
            self.assertLess(time.monotonic(), deadline, 'not healthy after a restart')
            time.sleep(2)

    def cd_repository(self, releases):
        """A repository with one commit per release, as CD checks it out, and the two changes a test machine needs: the inventory names this machine, and the tasks that
        need the real server's address, path and systemd, or a public certificate from Let's Encrypt, do nothing. Returns (folder, commits)."""
        import yaml
        repository = self.work / 'repository'
        for folder in ('scripts', 'deploy', 'infra/ansible'):
            shutil.copytree(ROOT / folder, repository / folder, ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('docker-compose.prod.yml', 'versions.env'):
            shutil.copy(ROOT / name, repository)
        nothing = yaml.safe_dump([{'name': 'Left out of the rehearsal', 'ansible.builtin.debug': {'msg': 'not on this machine'}}])
        for name in ('validate.yml', 'https.yml', 'timers.yml'):
            (repository / 'infra/ansible/tasks' / name).write_text(nothing)
        (self.work / 'login').mkdir()
        (repository / 'infra/ansible/inventory.yml').write_text(yaml.safe_dump({'all': {'hosts': {'bmh': dict(
            ansible_connection='local', ansible_python_interpreter='/usr/bin/python3', bmh_root=str(self.work), bmh_user=getpass.getuser(),
            bmh_docker_login_dir=str(self.work / 'login'), bmh_compose_project=self.project)}}}))
        git = lambda *args: self.run_command(['git', '-C', str(repository), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', *args])
        git('init', '-q')
        commits = []
        for release in range(releases):
            (repository / 'deploy/rehearsal').write_text(f'{release}\n')
            git('add', '-A')
            git('commit', '-q', '-m', f'Release {release}')
            commits.append(git('rev-parse', 'HEAD'))
        git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        return repository, commits

    def cd_commands(self):
        """`ssh` and `sudo` for the job: ssh runs its command here, on this installation; sudo keeps the fixture's PATH and settings, which the real one drops."""
        self.stub('ssh', f"""import os, sys
command = [argument.replace('/opt/bmh-forms-app', {str(self.work)!r}) for argument in sys.argv[sys.argv.index('bmh-target') + 1:]]
os.execvp(command[0], command)
""")
        # The images are not passed: the playbook must name them, as on a server.
        settings = [f'{name}={value}' for name, value in self.environment.items()
                    if os.environ.get(name) != value and name not in ('BMH_APP_IMAGE', 'BMH_NGINX_IMAGE')]
        self.stub('sudo', f"""import os, sys
args = sys.argv[1:]
if '/bin/sh' in args:
    shell = args.index('/bin/sh')
    args[shell:shell] = ['/usr/bin/env', *{settings!r}]
os.execv({shutil.which('sudo')!r}, ['sudo', *args])
""")

    def run_cd_job(self, repository, revision, image, nginx_image, failing=(), allow_downtime=False):
        """Every step of the deploy job in its order, with the workflow's own conditions, settings and scripts. Returns (job status, outcome per step, output)."""
        import yaml
        from tests.infra.gh_expressions import interpolate, runs, to_text
        workflow = yaml.safe_load((ROOT / '.github/workflows/deploy-environment.yml').read_text())
        job = workflow['jobs']['deploy']
        temp = self.work / ('runner-' + revision[:12])
        temp.mkdir()
        host = dict(bmh_environment='staging', bmh_domain=self.DOMAIN, bmh_region='us-east-1')
        context = {'github': {'actor': 'synthetic', 'token': 'synthetic-token', 'run_id': 1, 'run_attempt': 1}, 'runner': {'temp': str(temp)},
                   'inputs': {'environment': 'staging', 'revision': revision, 'image': image, 'nginx_image': nginx_image,
                              'allow_planned_downtime': allow_downtime},
                   'needs': {'host': {'outputs': {'configuration': json.dumps(host), 'address': '127.0.0.1', 'dns_managed': 'false'}}}, 'env': {}, 'steps': {}}
        values = lambda settings: {name: to_text(interpolate(to_text(value), context)) for name, value in (settings or {}).items()}
        context['env'] = {**values(workflow['env']), **values(job['env'])}
        base = {name: value for name, value in self.environment.items() if name not in ('BMH_APP_IMAGE', 'BMH_NGINX_IMAGE')}
        base.update(context['env'], GITHUB_WORKSPACE=str(repository), RUNNER_TEMP=str(temp), GITHUB_STEP_SUMMARY=str(temp / 'summary'), BMH_SSH_CONFIG='/dev/null',
                    ANSIBLE_CONFIG=str(repository / 'infra/ansible/ansible.cfg'), ANSIBLE_INVENTORY=str(repository / 'infra/ansible/inventory.yml'),
                    ANSIBLE_LOCAL_TEMP=str(temp / 'ansible'), ANSIBLE_NOCOLOR='1')
        status, outcomes, output = 'success', {}, ''
        for step in job['steps']:
            outcome = 'skipped'
            if runs(step.get('if'), context, status):
                outcome = 'success'
                if step.get('name') in failing:
                    status = outcome = 'failure'
                if 'run' in step and step['name'] not in self.NOT_RUN:
                    result = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', interpolate(step['run'], context)],
                                            cwd=interpolate(step.get('working-directory', str(repository)), context), env={**base, **values(step.get('env'))},
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600)
                    output += f"\n==== {step['name']} ({result.returncode}) ====\n{result.stdout}"
                    if result.returncode:
                        status = outcome = 'failure'
            outcomes[step['name']] = outcome
            if 'id' in step:
                context['steps'][step['id']] = {'outcome': outcome, 'conclusion': outcome}
        return status, outcomes, output

    def cd_releases(self, *nginx_changes):
        """A first release and one more per change, a line for the Dockerfile of its Nginx image: their commits as CD checks them out, their images behind
        registry digests, and the doubles the job's steps need. Returns (repository, commits, publish): publish(n) builds the images of release n and returns
        them. Call it right before that release is deployed: a deploy or a rollback removes the images of every release but its own and the previous one."""
        changes = ('', *nginx_changes)
        repository, commits = self.cd_repository(len(changes))
        # The playbook makes the release folders read-only.
        self.addCleanup(lambda: subprocess.run(['chmod', '-R', 'u+w', str(self.work / 'releases')], check=False))
        # A deploy keeps the four newest release folders, so the third release removes the fixture's first one. The test queries and takes down the stack
        # through the file that folder was copied from.
        installed = str(self.releases[0] / 'docker-compose.prod.yml')
        self.compose_command = [str(ROOT / 'docker-compose.prod.yml') if part == installed else part for part in self.compose_command]
        # CI names the image by its ID, which a build cannot start from: it needs a local name, as the application image has.
        nginx_base = 'bmh-rehearsal-nginx:' + self.project.rsplit('-', 1)[1]
        self.docker('image', 'tag', self.environment['BMH_NGINX_IMAGE'], nginx_base)
        self.images.append(nginx_base)
        digests = {}

        def publish(index):
            images = []
            for part, base, change in (('app', self.base, f'ENV STATIC_FILE_VERSION={commits[index]}\nLABEL io.bmh.app="true"'),
                                       ('nginx', nginx_base, changes[index])):
                local = f'{self.project}:{part}-{index}'
                self.images.append(local)
                self.run_command([self.engine, 'build', '-t', local, '-'], input=f'FROM {base}\nLABEL org.opencontainers.image.revision={commits[index]}\n{change}\n')
                digest = f'ghcr.io/example/{part}@sha256:' + hashlib.sha256(local.encode()).hexdigest()
                digests[digest] = local
                images.append(digest)
            (self.work / 'digests.json').write_text(json.dumps(digests))
            return images

        self.environment.update(BMH_APP_IMAGE=f'{self.project}:app-0', BMH_NGINX_IMAGE=f'{self.project}:nginx-0', BMH_SMOKE_ATTEMPTS='5')
        self.cd_commands()
        return repository, commits, publish

    def test_cd_puts_the_previous_release_back_when_the_new_one_fails(self):
        """Two releases fail, one after the other, each because of a line in the Dockerfile of its Nginx image. The rollback is never called by the test: it
        runs only if the workflow's condition says so. After each one the server must be exactly as the working release left it, so the second failure
        starts from the same baseline as the first."""
        serves_without_the_release_header = "RUN sed -i 's/proxy_connect_timeout 2s;/& proxy_hide_header X-BMH-Release;/' /etc/nginx/templates/default.conf.template"
        cannot_start = "RUN sed -i 's/proxy_connect_timeout 2s;/& not_a_directive;/' /etc/nginx/templates/default.conf.template"
        repository, commits, publish = self.cd_releases(serves_without_the_release_header, cannot_start)
        step_outcomes = lambda outcomes: [outcomes[name] for name in ('Deploy the release with Ansible', 'Check HTTPS, assets and deployed version',
                                                                      'Roll back to the previous release', 'Say what was released')]

        def baseline():
            """What visitors get, what runs (one container per service) and the data."""
            containers = {service: self.compose('ps', '-q', service) for service in ('web', 'scheduler', 'nginx')}
            return {'answer': self.answers(), 'current': os.readlink(self.work / 'current'), 'database': self.compose('ps', '-q', 'db'),
                    'running': {service: (self.state(container, '.State.Status'), self.state(container, '.Config.Image'))
                                for service, container in containers.items()},
                    'files': self.state(containers['web'], 'index .Config.Labels "com.docker.compose.project.config_files"').split(',')[0],
                    'data': self.sql('SELECT full_name FROM cvs_member')}

        # A release that works: no rollback.
        status, outcomes, output = self.run_cd_job(repository, commits[0], *publish(0))
        self.assertEqual((status, step_outcomes(outcomes)), ('success', ['success', 'success', 'skipped', 'success']), output[-6000:])
        self.sql("INSERT INTO cvs_member (id, id_dav, cpf, full_name) VALUES (1, 'SYN1', '000.000.000-91', 'Synthetic Rollback')")
        working = baseline()
        self.assertEqual((working['answer'], working['current'], working['data']), ((200, commits[0]), 'releases/' + commits[0], 'Synthetic Rollback'))
        self.assertIn(f'releases/{commits[0]}/docker-compose.prod.yml', working['files'])

        def fails_and_is_rolled_back(release, reason):
            """The job stays red and the working release is back. Returns the output of the job."""
            status, outcomes, output = self.run_cd_job(repository, commits[release], *publish(release))
            self.assertEqual((status, step_outcomes(outcomes)), ('failure', ['failure', 'skipped', 'success', 'skipped']), output[-6000:])
            self.assertIn(reason, output)
            self.assertEqual(baseline(), working)
            # The failed release had become the active one, so it did take traffic.
            self.assertEqual((self.work / '.deploy/previous-release').read_text(), commits[release] + '\n')
            self.assertFalse((self.work / '.deploy/new-release-live').exists())
            return output

        # The new Nginx serves, but drops the header that names the release: the public check fails, and the rollback finds an Nginx that serves.
        output = fails_and_is_rolled_back(1, f'did not serve release {commits[1]}')
        self.assertNotIn('Starting Nginx, which is not serving', output)

        # Docker restarts the new Nginx again and again, so nothing can run inside it: the rollback must start the previous Nginx before it moves traffic.
        output = fails_and_is_rolled_back(2, 'did not become healthy')
        self.assertIn('Starting Nginx, which is not serving', output)

    def test_cd_rollback_after_a_password_rotation_keeps_the_current_passwords(self):
        """The release that rotated the passwords succeeds, so the old ones are discarded, and then fails the acceptance check. The rollback runs no
        Configure: the previous release must come back on the files and revisions already on the server."""
        self.keep_data_volumes()
        repository, commits, publish = self.cd_releases('')
        status, _, output = self.run_cd_job(repository, commits[0], *publish(0))
        self.assertEqual(status, 'success', output[-6000:])
        self.sql("INSERT INTO cvs_member (id, id_dav, cpf, full_name) VALUES (1, 'SYN1', '000.000.000-91', 'Synthetic Rollback')")
        # What writing the parameters and the job's Configure step do before the release is deployed.
        self.write_parameters(db_root_password='rotatedroot', db_password='rotatedapp', db_backup_password='rotatedbackup456',
                              redis_password='rotatedredis')
        status, outcomes, output = self.run_cd_job(repository, commits[1], *publish(1), failing=('Check HTTPS, assets and deployed version',),
                                                   allow_downtime=True)
        self.assertEqual(status, 'failure', output[-6000:])
        self.assertEqual([outcomes[name] for name in ('Deploy the release with Ansible', 'Roll back to the previous release')], ['success', 'success'],
                         output[-6000:])
        self.assertEqual(self.answers(), (200, commits[0]))
        web = self.compose('ps', '-q', 'web')
        for service, revision in (('db', 'DB_CONFIG_REVISION'), ('redis', 'REDIS_CONFIG_REVISION')):
            self.assertEqual(self.state(self.compose('ps', '-q', service), 'index .Config.Labels "io.bmh.config-revision"'),
                             self.environment[revision], service)
        self.assertFalse(self.mysql_accepts('root', 'synthetic-test-root'))
        self.assertTrue(self.mysql_accepts('root', 'rotatedroot'))
        self.application_reaches_its_services(web)
        backup = self.run_through_current('backup.sh', 'manual')
        self.assertEqual(backup.returncode, 0, backup.stdout + backup.stderr)
        self.assertEqual(self.sql('SELECT full_name FROM cvs_member'), 'Synthetic Rollback')

    def mysql_accepts(self, user, password):
        option = '[client]\nuser=%s\npassword="%s"\n' % (user, password.replace('\\', '\\\\').replace('"', '\\"'))
        return subprocess.run([self.engine, 'exec', '-i', self.compose('ps', '-q', 'db'), 'sh', '-c',
                               'cat > /tmp/login.cnf && mysql --defaults-file=/tmp/login.cnf -e "SELECT 1"; status=$?; rm -f /tmp/login.cnf; exit $status'],
                              input=option, capture_output=True, text=True, timeout=30, check=False).returncode == 0

    def application_reaches_its_services(self, web):
        self.docker('exec', web, 'python', '-c', """
import pymysql, redis
read = lambda name: open('/run/secrets/' + name).read()
pymysql.connect(host='db', user='bmh_test', password=read('db_password'), database='bmh_db').close()
redis.Redis(host='redis', username='bmh', password=read('redis_password')).ping()
""")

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
        # Ansible's own journald logging override, which deploy.sh adds to the Compose files when it is there.
        self.ansible(self.tasks('tasks/logging.yml', 'Configure container logging for the next deployment'))
        self.assertEqual(self.provision_placeholder(), 'created the placeholder certificate')
        self.assertEqual(self.owner_and_mode(self.work / 'nginx/tls/bundle.pem'), (0, '0o600'))
        self.assertEqual(self.provision_placeholder(), 'kept the existing certificate')
        # The first deploy of this release finds a database that already holds data, at the first migration: nothing is running yet and no `current` exists, so
        # CD's rollback record is empty.
        self.an_existing_database_at_its_first_revision()
        # A database initialized before MYSQL_ROOT_HOST=localhost also has root@'%'; the deploy must remove it and leave root@localhost.
        self.sql("CREATE USER 'root'@'%' IDENTIFIED BY 'synthetic-old-root'; GRANT ALL ON *.* TO 'root'@'%'")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM mysql.user WHERE user='root' AND host='%'"), '1')
        self.assertEqual(self.record_previous_images(), {'image': '', 'nginx_image': '', 'revision': '', 'image_revision': '', 'nginx_revision': ''})
        output = self.deploy(self.images[0])
        # The deploy found the pending migrations, backed up the database as it was, and only then migrated it.
        self.assertLess(output.index('== Checking the database schema =='), output.index('== Backing up the database =='))
        self.assertLess(output.index('== Backing up the database =='), output.index('== Migrating the database =='))
        backups = sorted((self.work / 's3/mysql/pre-migration').glob('*.sql.gz'))
        self.assertEqual(len(backups), 1, backups)
        import gzip
        with gzip.open(backups[0], 'rt', errors='replace') as stream:
            dump = stream.read()
        self.assertIn('Synthetic Migration One', dump)
        self.assertIn("'25bbdd55ead1'", dump)
        self.assertNotIn('CREATE TABLE `flask_sessions`', dump)      # a later migration's table: the backup is of the database before it ran
        self.assertNotEqual(self.sql('SELECT version_num FROM alembic_version'), '25bbdd55ead1')
        self.assertEqual(self.sql('SELECT COUNT(*) FROM cvs_member'), '2')
        self.assertEqual(self.sql("SELECT COUNT(*) FROM cvs_member WHERE full_name LIKE 'Synthetic Migration %'"), '2')
        self.compose('run', '--rm', '--no-deps', '-T', 'web', 'python', '-m', 'app.database', '--check')   # exit 0: the database matches this release's head
        self.assertEqual(os.readlink(self.work / 'current'), 'releases/' + REVISIONS[0])
        self.assertFalse((self.work / '.deploy/previous-release').exists())
        self.assert_the_record_names_the_release_that_runs(REVISIONS[0])
        # The release's own files stay read-only and its secrets are found in the shared state, not in it.
        self.assertFalse(os.access(self.releases[0] / 'REVISION', os.W_OK))
        self.assertFalse((self.releases[0] / '.deploy').exists())
        self.assertEqual(self.served_fingerprint(), self.bundle_fingerprint())
        self.assert_phpmyadmin_is_private_and_takes_only_the_application_account()
        # The generated override reached the containers: the production Compose file accepts it, and the three services log to the journal with their tags.
        logging = lambda service: self.docker('inspect', '-f', '{{.HostConfig.LogConfig.Type}} {{index .HostConfig.LogConfig.Config "tag"}}',
                                              self.compose('ps', '-q', service))
        self.assertEqual([logging(service) for service in ('nginx', 'web', 'scheduler')], ['journald bmh-nginx', 'journald bmh-app', 'journald bmh-app'])
        # Build the next candidate only after initial deployment cleanup, just as
        # a registry candidate is pulled immediately before its own deployment.
        recipe = self.work / 'Dockerfile.rehearsal'
        recipe.write_text(f'FROM {self.base}\nENV STATIC_FILE_VERSION={REVISIONS[1]}\n'
            'LABEL io.bmh.app="true"\nUSER root\n'
            f'RUN echo "{REVISIONS[1]}" > /app/app/static/rehearsal-cold.js\nUSER appuser\n')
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
            self.assert_the_record_names_the_release_that_runs(REVISIONS[1])
            # Cold previous-release asset remains available after its app is gone.
            with urllib.request.urlopen(base + f'/static/releases/{REVISIONS[0]}/rehearsal-cold.js',
                                        context=context, timeout=15) as response:
                self.assertEqual(response.read().strip(), REVISIONS[0].encode())
            self.deploy(self.images[1])
            self.docker('image', 'inspect', self.images[0])
            self.a_cancelled_switch_keeps_the_running_release(self.images[0])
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
                with urllib.request.urlopen(base + f'/static/releases/{REVISIONS[1]}/rehearsal-cold.js',
                                            context=context, timeout=5) as response:
                    self.assertEqual(response.read().strip(), REVISIONS[1].encode())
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
        self.the_application_recovers_by_itself_from_a_database_outage(REVISIONS[1])
        self.visitors_are_served_during_a_redis_outage(REVISIONS[1])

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
        # Redis starts as the redis user, without capabilities and read-only, over data that is already there.
        volume_text = self.keep_data_volumes()
        override = self.work / 'rehearsal.yml'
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
        # The renewal script as the timer runs it: it refuses an expiring certificate, publishes a good one through the production Certbot service,
        # reloads Nginx, checks what is served and keeps the known-good copy. The task keeps what Certbot published, and only root can read it.
        self.publish_with_the_real_script()
        published = self.bundle_fingerprint()
        # The fixture's test CA is never trusted, so the script kept the marker; the marker names the placeholder's key, not the published certificate's, so the
        # task recognizes it as stale and removes it instead of replacing the certificate Certbot published.
        self.assertEqual(self.provision_placeholder(), 'kept the existing certificate (the stale placeholder marker was removed)')
        self.assertFalse((self.work / 'nginx/tls/.placeholder').exists())
        self.assertEqual(self.bundle_fingerprint(), published)
        # A good certificate that Nginx cannot load does not replace the one it serves: the known-good bundle is put back.
        self.known_good_survives_a_failed_publication()
        # The backup and the health check, started through `current` against this stack, with synthetic rows in the database.
        self.seed_synthetic_rows()
        key = self.operational_scripts_work_through_current()
        self.redis_counters_and_cache_survive_restart_and_rewrite()
        # Restoring that backup on the deployed stack, through `current`, with the real maintenance window and the real deploy that ends it.
        self.restore_through_current(key, ssl._create_unverified_context())
        self.the_stack_recovers_when_containers_start_in_the_wrong_order(REVISIONS[0])
        first = containers()
        self.assertTrue(all(first.values()), first)
        # The production Compose file's own flag reached the real MySQL (16 MiB; MySQL 9.7's default is 64 MiB).
        log_buffer = lambda container: self.docker('exec', container, 'mysql', '--defaults-extra-file=/run/secrets/mysql_root_cnf', '-N',
                                                   '-e', 'SELECT @@innodb_log_buffer_size')
        self.assertEqual(log_buffer(first['db']), str(16 * 1024 * 1024))
        # The same definition again: Compose's hash matches, so no service is recreated.
        self.deploy(self.images[0])
        self.assertEqual(containers(), first)

        # A new MySQL flag and a new Redis flag, with no image change.
        # The production flags with one value changed (the production command is not overridden anywhere else in this fixture).
        changed = volume_text.replace('  db:\n', '  db:\n    command: !override [--character-set-server=utf8mb4, --collation-server=utf8mb4_unicode_ci, --innodb-buffer-pool-size=256M, --innodb-log-buffer-size=16M, --max-connections=77]\n', 1)
        changed = changed.replace('  web: &test-app\n', '  redis:\n    command: !override [redis-server, --aclfile, /run/secrets/redis_acl, --maxmemory, 64mb]\n'
            '  web: &test-app\n', 1)
        self.assertEqual(changed.count('max-connections=77') + changed.count('64mb'), 2)
        override.write_text(changed)
        # As CD runs it without "Allow planned downtime": deferred before anything is stopped, with the requirement on one line.
        web = self.compose('ps', '-q', 'web')
        deferred = self.deploy_result(self.releases[0], BMH_ALLOW_DOWNTIME='0')
        self.assertEqual(deferred.returncode, 75, deferred.stdout + deferred.stderr)
        self.assertIn('BMH-MAINTENANCE: {"release": ', deferred.stdout)
        self.assertEqual(containers(), first)
        self.assertEqual(self.compose('ps', '-q', 'web'), web)
        self.deploy(self.images[0])
        second = containers()
        for service in ('db', 'redis'):
            self.assertNotEqual(second[service], first[service], service)
        for service in services[2:]:
            self.assertEqual(second[service], first[service], service)
        self.assertEqual(self.docker('exec', second['db'], 'mysql', '--defaults-extra-file=/run/secrets/mysql_root_cnf', '-N',
                                     '-e', 'SELECT @@max_connections'), '77')
        self.assertEqual(log_buffer(second['db']), str(16 * 1024 * 1024))   # the other production flags stay in the changed definition
        # The application user cannot CONFIG GET; INFO shows the limit it runs under.
        memory = self.docker('exec', second['redis'], 'redis-cli', '--user', 'bmh', '--pass', 'synthetic-test-redis', '--no-auth-warning', 'info', 'memory')
        self.assertIn(f'maxmemory:{64 * 1024 * 1024}', memory.split())
        self.assertEqual(self.running_image(), self.images[0])
        self.deploy(self.images[0])
        self.assertEqual(containers(), second)
