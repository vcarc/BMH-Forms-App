"""Host configuration and application release checks using a disposable filesystem.

Run with infra/ansible/requirements.txt installed; no AWS, Docker daemon or SSH.
"""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from jinja2 import Environment, FileSystemLoader, StrictUndefined

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / 'infra/ansible'

# Stands in for ansible.builtin.systemd_service, which needs a running systemd. It logs what the real module would do
# to CALL_LOG, and fails the enable call when FAIL_BACKUP_SETUP is 1.
UNITS = ['bmh-backup@.service', 'bmh-backup@.timer', 'bmh-maintenance-check@.service', 'bmh-maintenance-update@.service', 'bmh-maintenance-update@.timer']

FAKE_SYSTEMD_MODULE = """
import os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec=dict(name=dict(), enabled=dict(type='bool'), state=dict(), daemon_reload=dict(type='bool')))
if module.params['enabled'] and os.environ.get('FAIL_BACKUP_SETUP') == '1':
    module.fail_json(msg='forced failure')
with open(os.environ['CALL_LOG'], 'a') as log:
    if module.params['daemon_reload']:
        log.write('systemctl daemon-reload\\n')
    else:
        log.write('systemctl enable ' + ('--now ' if module.params['state'] == 'started' else '') + module.params['name'] + '\\n')
module.exit_json(changed=False)
"""


def fake_systemd(folder):
    """Return (library folder, timers.yml text using the stand-in module) for an Ansible rehearsal in `folder`."""
    library = folder / 'library'
    library.mkdir()
    (library / 'fake_systemd.py').write_text(FAKE_SYSTEMD_MODULE)
    return library, (ANSIBLE / 'tasks/timers.yml').read_text().replace('ansible.builtin.systemd_service', 'fake_systemd')


SYNTHETIC_PARAMETERS = {'/bmh/staging/' + name: {'Type': 'String', 'Value': 'synthetic-' + name} for name in [
    'server-access-key', 'server-secret-key', 'db-user', 'db-password', 'db-root-password', 'redis-password', 'domain',
    'secret-key', 'recaptcha-site-key', 'recaptcha-secret-key', 'mail-server', 'mail-username', 'mail-password', 'mail-sender']}
BACKUP_PARAMETERS = {'/bmh/backup/staging/' + name: {'Type': 'String', 'Value': 'synthetic-backup-' + name} for name in [
    'bucket']}
# Configure checks the backup region's format before writing it, so it must look like a real region.
BACKUP_PARAMETERS['/bmh/backup/staging/region'] = {'Type': 'String', 'Value': 'sa-east-1'}


class TestHostConfiguration(unittest.TestCase):
    def setUp(self):
        # trim_blocks is what Ansible's template module uses: a tag on its own line leaves no blank line.
        self.engine = Environment(loader=FileSystemLoader(str(ANSIBLE / 'templates')), undefined=StrictUndefined, trim_blocks=True)
        self.values = dict(bmh_ssm=dict(SYNTHETIC_PARAMETERS, **BACKUP_PARAMETERS), bmh_environment='staging', bmh_server='synthetic-staging',
                          bmh_user='ubuntu', bmh_home='/home/ubuntu', bmh_domain='staging.example.test',
                          bmh_region='us-east-1', bmh_ssm_region='sa-east-1',
                          bmh_account_id='000000000000')

    def render(self, name):
        return self.engine.get_template(name).render(**self.values)

    def test_root_owned_certbot_files_remain_private_and_renewable(self):
        # This suite runs as root in the Linux Ansible controller image.
        self.assertEqual(os.geteuid(), 0, "Run the permission test as root on Linux")
        with tempfile.TemporaryDirectory(prefix='bmh-certbot-permissions-') as temporary:
            folder = Path(temporary)
            folder.chmod(0o755)
            ssl = folder / 'ssl'
            ssl.mkdir(mode=0o755)
            archive = ssl / 'archive'
            live = ssl / 'live'
            archive.mkdir(mode=0o700)
            live.mkdir(mode=0o700)
            domain = live / 'staging.example.test'
            domain.mkdir()
            for name in ('fullchain', 'privkey'):
                (archive / (name + '1.pem')).write_text('first-' + name)
                (archive / (name + '1.pem')).chmod(0o600)
                (domain / (name + '.pem')).symlink_to('../../archive/' + name + '1.pem')
            # A deployment user cannot follow these files on the host.
            denied = subprocess.run([sys.executable, '-c',
                'import os,sys; os.setgid(65534); os.setuid(65534); '
                'sys.exit(0 if not os.path.isfile(sys.argv[1]) else 1)',
                str(domain / 'fullchain.pem')], capture_output=True, text=True)
            self.assertEqual(denied.returncode, 0, denied.stderr)
            # The linking step of the certificate task runs inside the Certbot container; run it on this folder instead.
            task = (ANSIBLE / 'tasks/https.yml').read_text()
            linking = task.split("--entrypoint sh certbot -ec '", 1)[1].split("' bmh-certificates", 1)[0]
            script = 'sh -ec "$1" bmh-certificates "$2" staging.example.test'
            for generation in (1, 2):
                if generation == 2:
                    for name in ('fullchain', 'privkey'):
                        (archive / (name + '2.pem')).write_text('renewed-' + name)
                        (domain / (name + '.pem')).unlink()
                        (domain / (name + '.pem')).symlink_to('../../archive/' + name + '2.pem')
                result = subprocess.run(['bash', '-c', script, 'bash', linking, str(ssl)], text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(os.readlink(ssl / 'cert.pem'), 'live/staging.example.test/fullchain.pem')
                self.assertEqual((ssl / 'key.pem').stat().st_mode & 0o777, 0o600)
                self.assertEqual((ssl / 'key.pem').stat().st_uid, 0)
                self.assertEqual(archive.stat().st_mode & 0o777, 0o700)
                self.assertEqual(live.stat().st_mode & 0o777, 0o700)
            self.assertEqual((ssl / 'cert.pem').read_text(), 'renewed-fullchain')

    def test_environment_holds_only_the_host_selectors(self):
        values = dict(line.split('=', 1) for line in self.render('environment.j2').splitlines())
        self.assertEqual(values['BMH_BACKUP_METRIC_REGION'], 'us-east-1')
        for name in ('AWS_REGION', 'AWS_PROFILE', 'SSM_PARAMETER_PREFIX', 'AWS_SECRET_ACCESS_KEY'):
            self.assertNotIn(name, values)

    def test_environment_names_the_backup_bucket_and_region(self):
        on = dict(line.split('=', 1) for line in self.render('environment.j2').splitlines())
        self.assertEqual((on['BMH_BACKUP_BUCKET'], on['BMH_BACKUP_REGION']),
                         ('synthetic-backup-bucket', 'sa-east-1'))
        for name in ('BMH_ENVIRONMENT', 'BMH_BACKUP_SERVER', 'BMH_BACKUP_METRIC_REGION'):
            self.assertIn(name, on)

    def test_environment_gives_server_maintenance_the_domain_and_the_alert_topic(self):
        on = dict(line.split('=', 1) for line in self.render('environment.j2').splitlines())
        self.assertEqual(on['BMH_DOMAIN'], 'staging.example.test')
        self.assertEqual(on['BMH_ALERT_TOPIC_ARN'], 'arn:aws:sns:us-east-1:000000000000:bmh-staging-backup-alerts')

    def test_compose_settings_hold_every_value_compose_and_the_app_need(self):
        values = dict(line.split('=', 1) for line in self.render('env.j2').splitlines() if line)
        for name in ['DB_USER', 'DB_PASSWORD', 'DB_ROOT_PASSWORD', 'REDIS_PASSWORD', 'DOMAIN', 'BMH_ENVIRONMENT',
                     'SECRET_KEY', 'RECAPTCHA_SITE_KEY', 'RECAPTCHA_SECRET_KEY', 'MAIL_SERVER', 'MAIL_USERNAME',
                     'MAIL_PASSWORD', 'MAIL_DEFAULT_SENDER']:
            self.assertIn(name, values)
        self.assertEqual(values['DB_PASSWORD'], "'synthetic-db-password'")
        self.assertEqual(values['MAIL_DEFAULT_SENDER'], "'synthetic-mail-sender'")
        # The server and the app never read Parameter Store: no AWS settings in .env.
        for name in ['AWS_REGION', 'AWS_PROFILE', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'SSM_PARAMETER_PREFIX']:
            self.assertNotIn(name, values)

    def test_compose_settings_quote_values_so_compose_reads_them_back_unchanged(self):
        # Compose .env rule: single quotes are literal (no $ interpolation, no escapes, no ' #' comment, spaces kept);
        # inside double quotes only backslash, double quote and dollar need a backslash.
        cases = {'ab$cd': "'ab$cd'", 'p #1': "'p #1'", ' lead and trail ': "' lead and trail '",
                 'say "hi"': "'say \"hi\"'", 'back\\slash': "'back\\slash'",
                 "it's $x": '"it\'s \\$x"', 'a\'b"c\\d': '"a\'b\\"c\\\\d"'}
        for value, expected in cases.items():
            self.values['bmh_ssm'] = dict(SYNTHETIC_PARAMETERS, **{
                '/bmh/staging/db-password': {'Type': 'SecureString', 'Value': value}})
            lines = [line for line in self.render('env.j2').splitlines() if line.startswith('DB_PASSWORD=')]
            self.assertEqual(lines, ['DB_PASSWORD=' + expected], value)

    def test_deploy_script_reads_the_domain_from_the_rendered_settings_without_running_them(self):
        # The script does not source .env (a value with a quote and a backtick would run as a command).
        line = next(line for line in (ROOT / 'scripts/deploy.sh').read_text().splitlines() if line.lstrip().startswith('DOMAIN=$(sed'))
        for domain in ('staging.example.test', 'a-b.example.org'):
            self.values['bmh_ssm'] = dict(SYNTHETIC_PARAMETERS, **{
                '/bmh/staging/domain': {'Type': 'String', 'Value': domain},
                '/bmh/staging/db-password': {'Type': 'SecureString', 'Value': 'it\'s `touch hacked` $(touch hacked)'}})
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder) / '.env').write_text(self.render('env.j2'))
                result = subprocess.run(['bash', '-c', line + '\nprintf %s "$DOMAIN"'], cwd=folder, capture_output=True, text=True)
                self.assertEqual((result.returncode, result.stdout), (0, domain), result.stderr)
                self.assertFalse((Path(folder) / 'hacked').exists())

    def test_compose_settings_refuse_a_line_break_without_printing_the_value(self):
        from jinja2.exceptions import UndefinedError
        self.values['bmh_ssm'] = dict(SYNTHETIC_PARAMETERS, **{
            '/bmh/staging/db-password': {'Type': 'SecureString', 'Value': 'secret\nvalue'}})
        with self.assertRaises(UndefinedError) as raised:
            self.render('env.j2')
        self.assertIn('DB_PASSWORD', str(raised.exception))
        self.assertNotIn('secret', str(raised.exception))

    def test_credentials_file_has_the_one_server_profile(self):
        text = self.render('aws-credentials.j2')
        self.assertEqual(text.splitlines()[0], '[bmh-server-staging]')
        self.assertIn('aws_access_key_id = synthetic-server-access-key', text)
        self.assertIn('aws_secret_access_key = synthetic-server-secret-key', text)
        self.assertIn('region = us-east-1', text)
        self.assertEqual(text.count('['), 1)

    def test_a_new_docker_group_applies_before_the_deploy_that_follows(self):
        import yaml
        tasks = yaml.safe_load((ANSIBLE / 'tasks/packages.yml').read_text())
        names = [task['name'] for task in tasks]
        group = tasks[names.index('Give the deployment user Docker access')]
        reset = tasks[names.index('Give the deployment user Docker access') + 1]
        # A group added during this run reaches only new logins; the open SSH connection would keep denying Docker access.
        self.assertEqual(group['ansible.builtin.user']['groups'], 'docker')
        self.assertEqual(reset, {'name': reset['name'], 'ansible.builtin.meta': 'reset_connection'})

    def test_swapfile_is_private_persistent_and_skipped_when_swap_exists(self):
        import yaml
        tasks = yaml.safe_load((ANSIBLE / 'tasks/swap.yml').read_text())
        guarded = [task for task in tasks if task.get('when') == 'ansible_swaptotal_mb | int == 0']
        self.assertEqual(len(guarded), 5)
        by_name = {task['name']: task for task in tasks}
        self.assertEqual(by_name['Restrict the swapfile to root']['ansible.builtin.file']['mode'], '0600')
        self.assertIn('fallocate -l 2G /swapfile', by_name['Create the swapfile']['ansible.builtin.command']['cmd'])
        self.assertEqual(by_name['Keep the swapfile across reboots']['ansible.builtin.lineinfile']['line'],
                         '/swapfile none swap sw 0 0')

    def test_agent_filters_only_owned_logs_without_managing_retention(self):
        config = json.loads(self.render('cloudwatch.json.j2'))
        streams = config['logs']['logs_collected']['journald']['collect_list']
        self.assertEqual([s['log_group_name'] for s in streams], ['/bmh/staging/app', '/bmh/staging/nginx', '/bmh/staging/backup'])
        self.assertEqual(streams[0]['matches'], [{'SYSLOG_IDENTIFIER': 'bmh-app'}])
        self.assertEqual(streams[1]['matches'], [{'SYSLOG_IDENTIFIER': 'bmh-nginx'}])
        self.assertEqual(streams[2]['units'], ['bmh-backup@ubuntu.service'])
        self.assertTrue(all('retention_in_days' not in stream for stream in streams))
        self.assertNotIn('metrics', config)

    def test_production_log_configuration_has_no_staging_paths(self):
        self.values.update(bmh_environment='prod', bmh_server='synthetic-prod')
        self.assertNotIn('/staging/', self.render('cloudwatch.json.j2'))
        self.assertIn('/bmh/prod/app', self.render('cloudwatch.json.j2'))
        self.assertIn('bmh-server-prod', self.render('cloudwatch-common.toml.j2'))

    def test_logging_override_is_bounded_and_does_not_change_stateful_services(self):
        content = self.render('compose.logging.yml.j2')
        self.assertEqual(content.count('driver: journald'), 3)
        self.assertEqual(content.count('options: !override'), 3)
        self.assertEqual(content.count('mode: non-blocking'), 3)
        self.assertNotIn('  db:', content)
        self.assertNotIn('  redis:', content)
        self.assertNotIn('volumes:', content)

    @unittest.skipUnless(shutil.which('ansible-playbook'), 'Install infra/ansible/requirements.txt')
    def test_release_tasks_bootstrap_update_rerun_and_reject_wrong_release(self):
        import getpass
        import yaml

        with tempfile.TemporaryDirectory(prefix='bmh-release-rehearsal-') as temporary:
            folder = Path(temporary)
            target, tools = folder / 'app', folder / 'bin'
            (target / 'scripts').mkdir(parents=True)
            (target / '.deploy').mkdir()
            tools.mkdir()
            calls = folder / 'calls'
            scripts = {
                'deploy.sh': 'test -z "${2:-}"',
            }
            for name, body in scripts.items():
                (target / 'scripts' / name).write_text(
                    '#!/bin/bash\nset -eu\nprintf "%s\\n" "' + name + ' $*" >> "$CALL_LOG"\n' + body + '\n')
            (target / 'deploy/systemd').mkdir(parents=True)
            for unit in UNITS:
                shutil.copyfile(ROOT / 'deploy/systemd' / unit, target / 'deploy/systemd' / unit)
            units = folder / 'systemd'
            units.mkdir()
            for name, body in {
                'docker': 'case "$*" in *"compose version"*) exit 0 ;; *) echo fixture-image ;; esac',
            }.items():
                command = tools / name
                command.write_text('#!/bin/sh\nset -eu\n' + body + '\n')
                command.chmod(0o755)
            image = 'ghcr.io/example/app@sha256:' + '1' * 64
            variables = dict(bmh_root=str(target), bmh_user=getpass.getuser(),
                             bmh_environment='staging', bmh_domain='staging.example.test', bmh_image=image,
                             bmh_nginx_image='ghcr.io/example/app-nginx@sha256:' + '2' * 64)
            play = folder / 'release.yml'
            release_tasks = folder / 'release-tasks.yml'
            release_tasks.write_text((ANSIBLE / 'tasks/release.yml').read_text()
                .replace('import_tasks: https.yml', 'import_tasks: ' + str(ANSIBLE / 'tasks/https.yml'))
                .replace('import_tasks: timers.yml', 'import_tasks: ' + str(folder / 'timer-tasks.yml')))
            library, timers_text = fake_systemd(folder)
            (folder / 'timer-tasks.yml').write_text(timers_text)
            play.write_text(yaml.safe_dump([dict(
                name='Release rehearsal', hosts='localhost', gather_facts=False,
                vars=variables,
                environment=dict(PATH=str(tools) + ':' + os.environ['PATH'],
                                 CALL_LOG=str(calls), FAIL_BACKUP_SETUP='{{ fail_backup_setup }}'),
                tasks=[{'ansible.builtin.import_tasks': str(release_tasks)}])]))
            env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'),
                       ANSIBLE_REMOTE_TEMP=str(folder / 'remote'), ANSIBLE_LIBRARY=str(library))
            env.pop('PROJECT_ROOT', None)

            def run(success=True, fail_backup=False):
                result = subprocess.run([
                    'ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play),
                    '-e', json.dumps(dict(fail_backup_setup='1' if fail_backup else '0',
                                         bmh_systemd_dir=str(units)))], env=env,
                    capture_output=True, text=True, timeout=90)
                if success:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                return calls.read_text().splitlines() if calls.exists() else []

            first = run()
            self.assertIn('deploy.sh ' + image, first)
            enable = 'systemctl enable --now bmh-backup@' + getpass.getuser() + '.timer'
            self.assertIn(enable, first)
            self.assertEqual(sorted(p.name for p in units.iterdir()), UNITS)
            # No backup is taken at install: the timer's first run is the next 06:00 UTC.
            self.assertFalse(any('start bmh-backup@' in line and '.service' in line for line in first))
            # deploy.sh decides by itself that nothing changed: Ansible always calls it, and without a migration flag.
            repeated = run()[len(first):]
            self.assertIn('deploy.sh ' + image, repeated)
            # A follow-up configuration failure is repaired by running the release procedure again.
            run(success=False, fail_backup=True)
            before_resume = len(calls.read_text().splitlines())
            resumed = run()[before_resume:]
            self.assertIn(enable, resumed)
            self.assertIn('deploy.sh ' + image, resumed)

    @unittest.skipUnless(shutil.which('ansible-playbook'), 'Install infra/ansible/requirements.txt')
    def test_backup_tasks_install_the_units_and_enable_the_timer(self):
        import getpass
        import yaml

        with tempfile.TemporaryDirectory(prefix='bmh-backup-units-') as temporary:
            folder = Path(temporary)
            root, units = folder / 'app', folder / 'systemd'
            for path in (root / 'deploy/systemd', units):
                path.mkdir(parents=True)
            for unit in UNITS:
                shutil.copyfile(ROOT / 'deploy/systemd' / unit, root / 'deploy/systemd' / unit)
            calls = folder / 'calls'
            library, timers_text = fake_systemd(folder)
            (folder / 'timer-tasks.yml').write_text(timers_text)
            play = folder / 'timers.yml'
            play.write_text(yaml.safe_dump([dict(
                name='Backup units rehearsal', hosts='localhost', gather_facts=False,
                vars=dict(bmh_root=str(root), bmh_user=getpass.getuser()),
                environment=dict(CALL_LOG=str(calls)),
                tasks=[{'ansible.builtin.import_tasks': str(folder / 'timer-tasks.yml')}])]))
            env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'),
                       ANSIBLE_LIBRARY=str(library))

            def run():
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play),
                                         '-e', json.dumps(dict(bmh_systemd_dir=str(units)))],
                                        env=env, capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return calls.read_text().splitlines()

            user = getpass.getuser()
            first = run()
            self.assertEqual(first, ['systemctl daemon-reload', 'systemctl enable --now bmh-backup@' + user + '.timer',
                                     'systemctl enable --now bmh-maintenance-update@' + user + '.timer',
                                     'systemctl enable bmh-maintenance-check@' + user + '.service'])
            self.assertEqual(sorted(p.name for p in units.iterdir()), UNITS)
            # A second run changes nothing; the reload and the enable call are harmless repeats.
            self.assertEqual(run()[len(first):], first)

    def test_every_download_is_checked_against_a_sha256(self):
        import yaml

        def tasks(items):
            for task in items:
                yield task
                for key in ('block', 'rescue', 'always'):
                    yield from tasks(task.get(key, []))

        found = 0
        for path in (ANSIBLE / 'tasks').glob('*.yml'):
            for task in tasks(yaml.safe_load(path.read_text())):
                if 'ansible.builtin.get_url' in task:
                    found += 1
                    self.assertTrue(task['ansible.builtin.get_url'].get('checksum', '').startswith('sha256:'), path.name + ': ' + task['name'])
        self.assertEqual(found, 3)

    @unittest.skipUnless(shutil.which('ansible-playbook') and shutil.which('openssl'), 'Install infra/ansible/requirements.txt and openssl')
    def test_placeholder_certificate_is_made_once_and_never_replaces_a_real_one(self):
        import getpass
        import yaml

        task = next(t for t in yaml.safe_load((ANSIBLE / 'tasks/release.yml').read_text())
                    if t['name'] == 'Make sure Nginx has a certificate to start with')
        with tempfile.TemporaryDirectory(prefix='bmh-placeholder-rehearsal-') as temporary:
            folder = Path(temporary)
            root = folder / 'app'
            ssl = root / 'nginx/ssl'
            root.mkdir()  # Configure creates the installation directory
            play = folder / 'placeholder.yml'
            play.write_text(yaml.safe_dump([dict(
                name='Placeholder rehearsal', hosts='localhost', gather_facts=False,
                vars=dict(bmh_root=str(root), bmh_user=getpass.getuser(), bmh_domain='staging.example.test'),
                tasks=[task, {'ansible.builtin.debug': {'msg': 'OUTCOME {{ bmh_placeholder.changed }}|{{ bmh_placeholder.stdout }}'}}])]))
            env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'))

            def run(success=True):
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play)],
                                        env=env, capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                if not success:
                    return result.stdout
                changed, output = re.search(r'OUTCOME (\w+)\|([^"\n]*)', result.stdout).groups()
                return changed == 'True', output

            def expired_pair(name):
                key, request = str(ssl / 'key.pem'), str(folder / 'request.csr')
                subprocess.run(['openssl', 'req', '-new', '-nodes', '-newkey', 'rsa:2048', '-keyout', key,
                                '-out', request, '-subj', '/CN=' + name], check=True, capture_output=True)
                subprocess.run(['openssl', 'x509', '-req', '-in', request, '-signkey', key, '-days', '0',
                                '-out', str(ssl / 'cert.pem')], check=True, capture_output=True)

            def expires(path):
                return subprocess.run(['openssl', 'x509', '-checkend', '3600', '-noout', '-in', str(path)],
                                      capture_output=True).returncode != 0

            self.assertEqual(run(), (True, 'created the placeholder certificate'))
            self.assertTrue((ssl / '.placeholder').is_file())
            self.assertEqual(oct((ssl / 'key.pem').stat().st_mode & 0o777), '0o600')
            self.assertIn('DNS:staging.example.test', subprocess.check_output(
                ['openssl', 'x509', '-in', str(ssl / 'cert.pem'), '-noout', '-ext', 'subjectAltName'], text=True))
            first = (ssl / 'cert.pem').read_text()
            # A retry while the placeholder is valid changes nothing.
            self.assertEqual(run(), (False, 'kept the existing certificate'))
            self.assertEqual((ssl / 'cert.pem').read_text(), first)

            # An expired placeholder is replaced: it is never silently served.
            expired_pair('old')
            self.assertTrue(expires(ssl / 'cert.pem'))
            self.assertEqual(run(), (True, 'renewed the expiring placeholder certificate'))
            self.assertFalse(expires(ssl / 'cert.pem'))
            self.assertTrue((ssl / '.placeholder').is_file())

            # A real certificate (no marker) is never touched, even when it is expired: Certbot renews it.
            (ssl / '.placeholder').unlink()
            expired_pair('real')
            real = (ssl / 'cert.pem').read_text()
            self.assertEqual(run(), (False, 'kept the existing certificate'))
            self.assertEqual((ssl / 'cert.pem').read_text(), real)
            self.assertFalse((ssl / '.placeholder').exists())

            # Certbot's symlinks (also a restored staging cache) win over a stale marker and are never written through.
            live = ssl / 'live/staging.example.test'
            live.mkdir(parents=True)
            (live / 'fullchain.pem').write_text('issued certificate')
            (live / 'privkey.pem').write_text('issued key')
            for link, name in (('cert.pem', 'fullchain.pem'), ('key.pem', 'privkey.pem')):
                (ssl / link).unlink()
                (ssl / link).symlink_to('live/staging.example.test/' + name)
            (ssl / '.placeholder').write_text('')
            self.assertEqual(run(), (False, 'kept the existing certificate'))
            self.assertEqual((live / 'privkey.pem').read_text(), 'issued key')
            self.assertEqual((live / 'fullchain.pem').read_text(), 'issued certificate')
            self.assertTrue((ssl / 'cert.pem').is_symlink() and (ssl / 'key.pem').is_symlink())

            # A key without a certificate is an unknown state: stop instead of replacing it.
            for link in ('cert.pem', 'key.pem'):
                (ssl / link).unlink()
            (ssl / 'key.pem').write_text('flat key')
            self.assertIn('refusing to replace', run(success=False))
            self.assertEqual((ssl / 'key.pem').read_text(), 'flat key')
            self.assertFalse((ssl / 'cert.pem').exists())


    @unittest.skipUnless(shutil.which('ansible-playbook'), 'Install infra/ansible/requirements.txt')
    def test_source_delivery_and_rerun_preserve_runtime_state(self):
        # Real Git bundle transfer and real Ansible file operations. Only external
        # AWS and Docker commands are replaced; no application stack is started.
        with tempfile.TemporaryDirectory(prefix='bmh-host-rehearsal-') as temporary:
            folder = Path(temporary)
            source, target, home, tools = [folder / name for name in ['source', 'target', 'home', 'bin']]
            for path in [source, home, tools]: path.mkdir()
            (source / '.gitignore').write_text('.deploy/\nnginx/ssl/\nlogs/\n')
            (source / 'application.txt').write_text('synthetic source')
            def git(*args):
                return subprocess.run(['git', '-C', str(source), *args], check=True, capture_output=True, text=True).stdout.strip()
            git('init')
            git('add', '.')
            git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '-m', 'synthetic fixture')
            for name, body in [('aws', '# Like the real CLI, a profile must exist in the credentials file.\n'
                                 'grep -q "^\\[$2\\]" "$FAKE_AWS_HOME/.aws/credentials" 2>/dev/null || { echo "The config profile ($2) could not be found" >&2; exit 255; }\n'
                                 'echo 000000000000'), ('docker', 'cat >/dev/null')]:
                path = tools / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            (home / '.docker').mkdir()
            (home / '.docker/config.json').write_text('{"auths": {}}')
            import getpass
            play = folder / 'rehearse.yml'
            # Absolute template paths let the actual imported tasks find them.
            tasks = (ANSIBLE / 'tasks/source.yml').read_text().replace(
                'import_tasks: validate_installation.yml', 'import_tasks: ' + str(ANSIBLE / 'tasks/validate_installation.yml'))
            taskfile = folder / 'source.yml'
            taskfile.write_text(tasks)
            variables = dict(self.values, bmh_source=str(source), bmh_root=str(target),
                             bmh_home=str(home), bmh_user=getpass.getuser(), bmh_commit=git('rev-parse', 'HEAD'))
            import yaml
            play.write_text(yaml.safe_dump([dict(name='Host filesystem rehearsal', hosts='localhost', gather_facts=False,
                vars=variables, environment={'PATH': str(tools) + ':' + os.environ['PATH']},
                tasks=[{'ansible.builtin.import_tasks': str(taskfile)}])]))
            env = dict(os.environ, GHCR_USERNAME='synthetic', GHCR_TOKEN='synthetic-token',
                       FAKE_AWS_HOME=str(home), ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'))
            configuration = (ANSIBLE / 'tasks/configuration.yml').read_text().replace(
                'src: environment.j2', 'src: ' + str(ANSIBLE / 'templates/environment.j2')).replace(
                'src: env.j2', 'src: ' + str(ANSIBLE / 'templates/env.j2')).replace(
                'src: aws-credentials.j2', 'src: ' + str(ANSIBLE / 'templates/aws-credentials.j2')).replace(
                'import_tasks: validate_installation.yml', 'import_tasks: ' + str(ANSIBLE / 'tasks/validate_installation.yml'))
            configuration_tasks = folder / 'configuration.yml'
            configuration_tasks.write_text(configuration)
            configure = folder / 'configure.yml'
            # Host setup has neither a source commit nor registry credentials.
            configure.write_text(yaml.safe_dump([dict(
                name='Configure an empty host', hosts='localhost', gather_facts=False,
                vars=dict(self.values, bmh_root=str(target), bmh_home=str(home),
                          bmh_user=getpass.getuser()),
                environment={'PATH': str(tools) + ':' + os.environ['PATH']},
                handlers=[{'name': 'Load CloudWatch configuration', 'ansible.builtin.debug': {'msg': 'agent reload'}}],
                tasks=[{'ansible.builtin.import_tasks': str(configuration_tasks)}])]))

            def run(playbook=play, success=True):
                settings = dict(env)
                if playbook == configure:
                    settings.pop('GHCR_USERNAME', None)
                    settings.pop('GHCR_TOKEN', None)
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(playbook)], env=settings, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                return result.stdout
            # A release cannot commission an empty host or change its environment.
            refused = run(success=False)
            self.assertIn('This server was never configured', refused)
            self.assertIn('which runs configure.yml before the deploy', refused)
            self.assertFalse((target / '.git').exists())
            run(configure)
            self.assertFalse((target / '.git').exists())
            self.assertFalse((target / 'application.txt').exists())
            environment = target / '.deploy/environment'
            configured = environment.read_text()
            for original, changed in [('BMH_ENVIRONMENT=staging', 'BMH_ENVIRONMENT=prod'),
                                      ('BMH_BACKUP_METRIC_REGION=us-east-1',
                                       'BMH_BACKUP_METRIC_REGION=eu-west-1')]:
                environment.write_text(configured.replace(original, changed))
                run(success=False)
                self.assertFalse((target / '.git').exists())
            environment.write_text(configured)
            run()
            certificate = target / 'nginx/ssl/key.pem'
            certificate.write_text('synthetic certificate state')
            (target / '.deploy/last-failed-deploy.log').write_text('synthetic deploy state')
            kept = ['deploy.lock', 'routing', 'assets']
            for name in kept: (target / '.deploy' / name).write_text('synthetic')
            run(configure)
            for name in kept: self.assertTrue((target / '.deploy' / name).exists(), name)
            self.assertTrue((target / '.deploy/environment').exists())
            second = run(configure)
            self.assertRegex(second, r'changed=0\s')
            run()
            self.assertEqual(certificate.read_text(), 'synthetic certificate state')
            self.assertEqual((target / '.deploy/last-failed-deploy.log').read_text(), 'synthetic deploy state')
            self.assertEqual((target / '.deploy/environment').stat().st_mode & 0o777, 0o600)
            self.assertEqual((target / 'application.txt').read_text(), 'synthetic source')
            self.assertFalse(list(folder.glob('*.bundle')))
            (target / 'application.txt').write_text('local tracked edit')
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play)], env=env, capture_output=True, text=True, timeout=120)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((target / 'application.txt').read_text(), 'local tracked edit')
