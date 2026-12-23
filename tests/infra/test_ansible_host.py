"""Host configuration and application release checks using a disposable filesystem.

No AWS, Docker daemon or SSH. Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import getpass
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / 'infra/ansible'

# Stands in for ansible.builtin.systemd_service, which needs a running systemd: it logs what the real module would do to CALL_LOG.
FAKE_SYSTEMD_MODULE = """
import os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec=dict(name=dict(), enabled=dict(type='bool'), state=dict(), daemon_reload=dict(type='bool')))
with open(os.environ['CALL_LOG'], 'a') as log:
    if module.params['daemon_reload']:
        log.write('systemctl daemon-reload\\n')
    else:
        log.write('systemctl enable ' + ('--now ' if module.params['state'] == 'started' else '') + module.params['name'] + '\\n')
module.exit_json(changed=False)
"""


def deploy_steps(section, skip=(), replace=None):
    """The tasks of deploy.yml's `section`, in its order, with each import pointing at the real file (or at `replace`)."""
    replace = replace or {}

    def point(tasks):
        for task in tasks:
            imported = task.get('ansible.builtin.import_tasks')
            if imported in skip:
                continue
            if imported:
                task = dict(task, **{'ansible.builtin.import_tasks': str(replace.get(imported, ANSIBLE / imported))})
            for part in ('block', 'always', 'rescue'):
                if part in task:
                    task = dict(task, **{part: list(point(task[part]))})
            yield task

    yield from point(yaml.safe_load((ANSIBLE / 'deploy.yml').read_text())[0][section])


def fake_systemd(folder):
    """Return (library folder, timers.yml rewritten to use the stand-in module and `folder`/systemd as the unit folder)."""
    library = folder / 'library'
    library.mkdir()
    (library / 'fake_systemd.py').write_text(FAKE_SYSTEMD_MODULE)
    text = (ANSIBLE / 'tasks/timers.yml').read_text()
    # If either is missing the rewrite does nothing, and the rehearsal (root in CI) would write to the real /etc/systemd/system.
    assert 'ansible.builtin.systemd_service' in text and '/etc/systemd/system/' in text, 'timers.yml changed: update fake_systemd'
    tasks = folder / 'timer-tasks.yml'
    assert '/usr/local/sbin/bmh-server-update' in text and '/etc/bmh/maintenance.env' in text, 'timers.yml changed: update fake_systemd'
    (folder / 'bmh').mkdir()
    (folder / 'sbin').mkdir()
    tasks.write_text(text.replace('ansible.builtin.systemd_service', 'fake_systemd').replace('/etc/systemd/system', str(folder / 'systemd'))
                     .replace('/usr/local/sbin', str(folder / 'sbin')).replace('/etc/bmh', str(folder / 'bmh')))
    return library, tasks


DOMAIN = 'staging.example.test'
SYNTHETIC_PARAMETERS = {'/bmh/staging/' + name: {'Type': 'String', 'Value': 'synthetic-' + name, 'Version': 1, 'LastModifiedDate': '2026-12-01T00:00:00+00:00'} for name in [
    'server-access-key', 'server-secret-key', 'logs-access-key', 'logs-secret-key', 'db-user', 'db-password', 'db-root-password', 'db-backup-password', 'redis-password',
    'secret-key', 'recaptcha-site-key', 'recaptcha-secret-key', 'mail-server', 'mail-username', 'mail-password', 'mail-sender']}
# Configure stops when the domain parameter is not the domain Terraform manages.
SYNTHETIC_PARAMETERS['/bmh/staging/domain'] = {'Type': 'String', 'Value': DOMAIN, 'Version': 1, 'LastModifiedDate': '2026-12-01T00:00:00+00:00'}
# The backup account's password goes into SQL: letters and digits only.
SYNTHETIC_PARAMETERS['/bmh/staging/db-backup-password'] = {'Type': 'SecureString', 'Value': 'syntheticbackuppassword0123', 'Version': 1, 'LastModifiedDate': '2026-12-01T00:00:00+00:00'}
BACKUP_PARAMETERS = {'/bmh/backup/staging/' + name: {'Type': 'String', 'Value': 'synthetic-backup-' + name} for name in [
    'bucket']}
# Configure checks the backup region's format before writing it, so it must look like a real region.
BACKUP_PARAMETERS['/bmh/backup/staging/region'] = {'Type': 'String', 'Value': 'sa-east-1'}


class TestHostConfiguration(unittest.TestCase):
    def setUp(self):
        # trim_blocks is what Ansible's template module uses: a tag on its own line leaves no blank line.
        self.engine = Environment(loader=FileSystemLoader(str(ANSIBLE / 'templates')), undefined=StrictUndefined, trim_blocks=True)
        self.engine.filters['hash'] = lambda value, algorithm: __import__('hashlib').new(algorithm, value.encode()).hexdigest()  # Ansible's filter
        self.values = dict(bmh_ssm=dict(SYNTHETIC_PARAMETERS, **BACKUP_PARAMETERS), bmh_environment='staging', bmh_server='synthetic-staging',
                          bmh_user='ubuntu', bmh_home='/home/ubuntu', bmh_domain=DOMAIN,
                          bmh_region='us-east-1', bmh_ssm_region='sa-east-1',
                          bmh_account_id='000000000000', bmh_db_revision='r0123456789abcdef', bmh_redis_revision='rfedcba9876543210')

    def render(self, name):
        return self.engine.get_template(name).render(**self.values)

    def test_environment_holds_exactly_what_the_host_scripts_read(self):
        values = dict(line.split('=', 1) for line in self.render('environment.j2').splitlines())
        self.assertEqual(values, {
            'BMH_ENVIRONMENT': 'staging', 'BMH_BACKUP_SERVER': 'synthetic-staging', 'BMH_BACKUP_METRIC_REGION': 'us-east-1',
            'BMH_DOMAIN': DOMAIN, 'BMH_ALERT_TOPIC_ARN': 'arn:aws:sns:us-east-1:000000000000:bmh-staging-backup-alerts',
            'BMH_BACKUP_BUCKET': 'synthetic-backup-bucket', 'BMH_BACKUP_REGION': 'sa-east-1'})

    def test_compose_settings_hold_every_value_compose_and_the_app_need(self):
        values = dict(line.split('=', 1) for line in self.render('env.j2').splitlines() if line)
        self.assertEqual((values['DB_CONFIG_REVISION'], values['REDIS_CONFIG_REVISION']), ('r0123456789abcdef', 'rfedcba9876543210'))
        for name in ['DB_USER', 'DOMAIN', 'BMH_ENVIRONMENT',
                     'SECRET_KEY', 'RECAPTCHA_SITE_KEY', 'RECAPTCHA_SECRET_KEY', 'MAIL_SERVER', 'MAIL_USERNAME',
                     'MAIL_PASSWORD', 'MAIL_DEFAULT_SENDER']:
            self.assertIn(name, values)
        self.assertEqual(values['MAIL_PASSWORD'], "'synthetic-mail-password'")
        self.assertEqual(values['MAIL_DEFAULT_SENDER'], "'synthetic-mail-sender'")
        # The database and Redis passwords are files in .deploy/secrets (docker-compose.prod.yml mounts them), never .env values.
        for name in ['DB_PASSWORD', 'DB_ROOT_PASSWORD', 'REDIS_PASSWORD']:
            self.assertNotIn(name, values)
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
                '/bmh/staging/mail-password': {'Type': 'SecureString', 'Value': value}})
            lines = [line for line in self.render('env.j2').splitlines() if line.startswith('MAIL_PASSWORD=')]
            self.assertEqual(lines, ['MAIL_PASSWORD=' + expected], value)

    def test_deploy_script_reads_the_domain_from_the_rendered_settings_without_running_them(self):
        # No script sources .env (a value with a quote and a backtick would run as a command): the deploy and the restore read the domain with the one function
        # of lib.sh, which is run here as it is written.
        for script in ('deploy.sh', 'restore.sh'):
            text = (ROOT / 'scripts' / script).read_text()
            self.assertIn('DOMAIN=$(bmh_read_domain)', text, script)
            self.assertNotRegex(text, r'(?m)^\s*(source|\.)\s+\S*\.env\b', script)
        line = next(line for line in (ROOT / 'scripts/lib.sh').read_text().splitlines() if line.startswith('bmh_read_domain()'))
        for domain in ('staging.example.test', 'a-b.example.org'):
            self.values['bmh_ssm'] = dict(SYNTHETIC_PARAMETERS, **{
                '/bmh/staging/domain': {'Type': 'String', 'Value': domain},
                '/bmh/staging/db-password': {'Type': 'SecureString', 'Value': 'it\'s `touch hacked` $(touch hacked)'}})
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder) / '.env').write_text(self.render('env.j2'))
                result = subprocess.run(['bash', '-c', 'ROOT=. DOMAIN=\n' + line + '\nDOMAIN=$(bmh_read_domain)\nprintf %s "$DOMAIN"'], cwd=folder, capture_output=True, text=True)
                self.assertEqual((result.returncode, result.stdout), (0, domain), result.stderr)
                self.assertFalse((Path(folder) / 'hacked').exists())

    def test_compose_settings_refuse_a_line_break_without_printing_the_value(self):
        from jinja2.exceptions import UndefinedError
        self.values['bmh_ssm'] = dict(SYNTHETIC_PARAMETERS, **{
            '/bmh/staging/mail-password': {'Type': 'SecureString', 'Value': 'secret\nvalue'}})
        with self.assertRaises(UndefinedError) as raised:
            self.render('env.j2')
        self.assertIn('MAIL_PASSWORD', str(raised.exception))
        self.assertNotIn('secret', str(raised.exception))

    def test_agent_collects_only_the_logs_of_its_environment(self):
        for environment in ('staging', 'prod'):
            self.values.update(bmh_environment=environment, bmh_server='synthetic-' + environment)
            config = json.loads(self.render('cloudwatch.json.j2'))
            streams = config['logs']['logs_collected']['journald']['collect_list']
            prefix = '/bmh/' + environment
            self.assertEqual([s['log_group_name'] for s in streams], [prefix + '/app', prefix + '/nginx', prefix + '/backup'])
            self.assertEqual(streams[0]['matches'], [{'SYSLOG_IDENTIFIER': 'bmh-app'}])
            self.assertEqual(streams[1]['matches'], [{'SYSLOG_IDENTIFIER': 'bmh-nginx'}])
            self.assertEqual(streams[2]['units'], ['bmh-backup@ubuntu.service'])
            # The agent runs as its own user, never root, with its own credentials (tasks/logging.yml).
            self.assertEqual(config['agent']['run_as_user'], 'cwagent')
            # The agent only ships logs: retention and metrics are managed elsewhere.
            self.assertTrue(all('retention_in_days' not in stream for stream in streams))
            self.assertNotIn('metrics', config)

    def test_the_agent_signs_in_with_its_own_identity_and_group_not_the_servers(self):
        tasks = {task['name']: task for task in yaml.safe_load((ANSIBLE / 'tasks/logging.yml').read_text())}
        user = tasks["Create the collector's user"]['ansible.builtin.user']
        self.assertEqual((user['name'], user['groups'], user['append'], user['system']), ('cwagent', 'systemd-journal', True, True))
        credentials = tasks["Write the collector's AWS credentials"]
        self.assertEqual(credentials['ansible.builtin.copy']['mode'], '0400')
        self.assertEqual(credentials['ansible.builtin.copy']['owner'], 'cwagent')
        self.assertIn('logs-access-key', credentials['ansible.builtin.copy']['content'])
        self.assertNotIn('server-access-key', credentials['ansible.builtin.copy']['content'])
        profile = tasks['Configure the agent credential profile']['ansible.builtin.copy']['content']
        self.assertIn('bmh-logs-{{ bmh_environment }}', profile)
        self.assertIn('/etc/bmh/cloudwatch-credentials', profile)
        self.assertNotIn('.aws/credentials', profile)

    def test_the_agent_keeps_the_journal_group_from_systemd_and_is_reloaded_before_its_restart(self):
        tasks = yaml.safe_load((ANSIBLE / 'tasks/logging.yml').read_text())
        names = [task['name'] for task in tasks]
        named = dict(zip(names, tasks))
        override = named["Bound the collector's resource usage"]
        self.assertIn('SupplementaryGroups=systemd-journal', override['ansible.builtin.copy']['content'].splitlines())
        self.assertNotIn('User=', override['ansible.builtin.copy']['content'])
        self.assertEqual(override['notify'], 'Load CloudWatch configuration')
        # The restart is the handler: it must come after systemd has read the new override.
        order = [names.index(name) for name in ("Bound the collector's resource usage", 'Reload service definitions',
                                                'Apply changed collector configuration before starting')]
        self.assertEqual(order, sorted(order))
        self.assertTrue(named['Reload service definitions']['ansible.builtin.systemd_service']['daemon_reload'])

    def test_the_agent_profile_keeps_the_owner_the_agent_gives_it(self):
        # Otherwise every run changes it back and restarts the agent.
        tasks = {task['name']: task for task in yaml.safe_load((ANSIBLE / 'tasks/logging.yml').read_text())}
        profile = tasks['Configure the agent credential profile']['ansible.builtin.copy']
        agent = json.loads(self.render('cloudwatch.json.j2'))['agent']['run_as_user']
        self.assertEqual((profile['owner'], profile['group'], profile['mode']), (agent, agent, '0644'))

    def test_logging_override_is_bounded_and_does_not_change_stateful_services(self):
        content = self.render('compose.logging.yml.j2')
        self.assertEqual(content.count('driver: journald'), 3)
        self.assertEqual(content.count('options: !override'), 3)
        self.assertEqual(content.count('mode: non-blocking'), 3)
        self.assertNotIn('  db:', content)
        self.assertNotIn('  redis:', content)
        self.assertNotIn('volumes:', content)

    def test_release_runs_in_deploy_order_with_certbot_only_when_dns_is_managed(self):
        user = getpass.getuser()
        commit = 'a' * 40
        image = 'ghcr.io/example/app@sha256:' + '1' * 64

        with tempfile.TemporaryDirectory(prefix='bmh-release-rehearsal-') as temporary:
            folder = Path(temporary)
            target, tools, units, calls = folder / 'app', folder / 'bin', folder / 'systemd', folder / 'calls'
            release = target / 'releases' / commit
            for path in (release / 'scripts', target / '.deploy', target / 'nginx/tls', tools, units, folder / 'login'):  # Configure makes nginx/tls
                path.mkdir(parents=True)
            # deploy.sh must get the image and nothing else (no migration flag); the certificate script runs from the same release folder.
            (release / 'scripts/deploy.sh').write_text('#!/bin/bash\nset -eu\nprintf "deploy.sh %s %s\\n" "$(basename "$(dirname "$(dirname "$0")")")" "$*" >> "$CALL_LOG"\n'
                                                       'printf "docker-config %s\\n" "${DOCKER_CONFIG:-none}" >> "$CALL_LOG"\n'
                                                       'printf "allow-downtime %s\\n" "$BMH_ALLOW_DOWNTIME" >> "$CALL_LOG"\ntest -z "${2:-}"\n'
                                                       # A deferral, as deploy.sh reports it: the requirement on one line and exit 75.
                                                       'if [ "$BMH_ALLOW_DOWNTIME" = 0 ]; then echo \'BMH-MAINTENANCE: {"release": "r", "reason": "x"}\'; exit 75; fi\n')
            (release / 'scripts/renew-certificate.sh').write_text('#!/bin/bash\nset -eu\nprintf "certonly renew-certificate.sh\\n" >> "$CALL_LOG"\n'
                                                                  'rm -f "$(dirname "$0")/../../../nginx/tls/.placeholder"\n')
            (tools / 'docker').write_text('#!/bin/sh\nset -eu\nprintf "docker %s\\n" "$*" >> "$CALL_LOG"\n'
                                          'case "$*" in *"compose version"*) exit 0 ;; login*) cat > /dev/null ;; *) echo fixture-image ;; esac\n')
            for command in [release / 'scripts/deploy.sh', release / 'scripts/renew-certificate.sh', tools / 'docker']:
                command.chmod(0o755)
            # What timers.yml copies from the runner's checkout of the revision.
            source = folder / 'source'
            shutil.copytree(ROOT / 'deploy', source / 'deploy')
            (source / 'scripts').mkdir()
            shutil.copy(ROOT / 'scripts/server-update.sh', source / 'scripts')
            library, timer_tasks = fake_systemd(folder)
            steps = list(deploy_steps('tasks', skip=['tasks/source.yml'], replace={'tasks/timers.yml': timer_tasks}))
            play = folder / 'release.yml'
            play.write_text(yaml.safe_dump([dict(
                name='Release rehearsal', hosts='localhost', gather_facts=False,
                vars=dict(bmh_root=str(target), bmh_user=user, bmh_environment='staging', bmh_domain=DOMAIN, bmh_image=image, bmh_commit=commit,
                          bmh_release=str(release), bmh_source=str(source), bmh_docker_login_dir=str(folder / 'login'),
                          bmh_nginx_image='ghcr.io/example/app-nginx@sha256:' + '2' * 64),
                environment=dict(PATH=str(tools) + ':' + os.environ['PATH'], CALL_LOG=str(calls)),
                tasks=steps)]))
            env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'),
                       ANSIBLE_LIBRARY=str(library), RUNNER_TEMP=str(folder), GHCR_USERNAME='synthetic', GHCR_TOKEN='synthetic-token')

            def run(**variables):
                """Run the release once; return what it called (deploy.sh, docker, systemctl) and its output."""
                calls.unlink(missing_ok=True)
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play), '-e', json.dumps(variables)],
                                        env=env, capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return calls.read_text().splitlines(), result.stdout

            placeholder = target / 'nginx/tls/.placeholder'
            timers = ['systemctl daemon-reload', 'systemctl enable --now bmh-backup@' + user + '.timer',
                      'systemctl enable --now bmh-maintenance-update@' + user + '.timer', 'systemctl enable bmh-maintenance-check@' + user + '.service']

            # An environment that does not manage its DNS record keeps the placeholder certificate; the rest of the release still runs.
            lines, output = run(bmh_dns_managed=False)
            self.assertIn('deploy.sh ' + commit + ' ' + image, lines)
            self.assertFalse(any('certonly' in line for line in lines))
            self.assertTrue(placeholder.is_file())
            self.assertIn('Keeping the placeholder certificate', output)
            # Every shipped unit is installed and only enabled: no backup runs at install, the first is the next 06:00 UTC; no certificate timer without DNS.
            self.assertEqual([line for line in lines if line.startswith('systemctl')], timers)
            self.assertEqual(sorted(p.name for p in units.iterdir()), sorted(p.name for p in (ROOT / 'deploy/systemd').iterdir()))
            # The one script root runs comes from the runner, root-owned in a protected path, with its settings.
            self.assertEqual((folder / 'sbin/bmh-server-update').read_text(), (ROOT / 'scripts/server-update.sh').read_text())
            self.assertEqual((folder / 'bmh/maintenance.env').read_text(), f'BMH_USER={user}\nBMH_ROOT={target}\n')
            # The registry login is in a folder of its own for the run (DOCKER_CONFIG), and nothing is left of it afterwards.
            config = next(line for line in lines if line.startswith('docker-config ')).split(' ', 1)[1]
            self.assertTrue(config.startswith(str(folder / 'login') + '/login-'), config)
            self.assertEqual(list((folder / 'login').iterdir()), [])
            self.assertFalse((Path.home() / '.docker/config.json').exists() and 'synthetic-token' in (Path.home() / '.docker/config.json').read_text())

            # When Terraform says DNS is managed, the certificate script runs after deploy.sh starts Nginx, then the timers are set up (with the certificate timer).
            lines, _ = run(bmh_dns_managed=True)
            first = lambda text: next(i for i, line in enumerate(lines) if text in line)
            self.assertLess(first('deploy.sh '), first('certonly'))
            self.assertLess(first('certonly'), first('systemctl'))
            self.assertIn('systemctl enable --now bmh-certificate@' + user + '.timer', lines)
            self.assertFalse(placeholder.exists())
            self.assertIn('allow-downtime 1', lines)  # a run without the CD setting, as an operator's, allows downtime
            self.assertFalse((folder / 'maintenance.json').exists())

            # Deferred (CD did not allow downtime): the run succeeds, the requirement is written on the runner, and the certificate step does not run.
            lines, _ = run(bmh_dns_managed=True, bmh_allow_planned_downtime=False)
            self.assertIn('allow-downtime 0', lines)
            self.assertFalse(any('certonly' in line for line in lines))
            self.assertEqual(json.loads((folder / 'maintenance.json').read_text()), {'release': 'r', 'reason': 'x'})

    def test_a_failed_registry_login_stops_the_deploy_and_says_only_its_return_code_and_class(self):
        user = getpass.getuser()
        commit = 'a' * 40
        # What Docker prints on a failed login, with a synthetic secret that must never reach the output (the token itself is on stdin).
        failures = [
            ('unauthorized', 'Error response from daemon: Get "https://ghcr.io/v2/": denied: SYNTHETIC-LEAK', False),
            ('daemon-permission', 'permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock SYNTHETIC-LEAK', False),
            ('daemon-unavailable', 'Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running? SYNTHETIC-LEAK', False),
            ('local-permission', 'error: open /run/bmh-docker/login-x/config.json: permission denied SYNTHETIC-LEAK', False),
            ('credential-store', 'Error saving credentials: error storing credentials SYNTHETIC-LEAK', False),
            ('rate-limited', 'toomanyrequests: too many failed login attempts SYNTHETIC-LEAK', False),
            ('network', 'Get "https://ghcr.io/v2/": dial tcp: lookup ghcr.io: no such host SYNTHETIC-LEAK', False),
            ('other', 'something nobody expected SYNTHETIC-LEAK', False),
            # No error text at all, and a login that repeats the token it was given: both are unknown, and neither may be shown.
            ('other', '', False),
            ('other', '', True),
        ]
        with tempfile.TemporaryDirectory(prefix='bmh-login-failure-') as temporary:
            folder = Path(temporary)
            tools, calls = folder / 'bin', folder / 'calls'
            for path in (tools, folder / 'login'):
                path.mkdir()
            (tools / 'docker').write_text('#!/bin/sh\nprintf "docker %s\\n" "$*" >> "$CALL_LOG"\nif [ -n "${FAKE_LOGIN_ECHO:-}" ]; then cat >&2; else cat > /dev/null; fi\n'
                                          '[ -z "$FAKE_LOGIN_ERROR" ] || printf "%s\\n" "$FAKE_LOGIN_ERROR" >&2\nexit 1\n')
            (tools / 'docker').chmod(0o755)
            play = folder / 'login.yml'
            play.write_text(yaml.safe_dump([dict(
                name='Registry login failure', hosts='localhost', gather_facts=False,
                vars=dict(bmh_root=str(folder / 'app'), bmh_user=user, bmh_environment='staging', bmh_commit=commit,
                          bmh_docker_login_dir=str(folder / 'login'), bmh_image='ghcr.io/example/app@sha256:' + '1' * 64,
                          bmh_nginx_image='ghcr.io/example/app-nginx@sha256:' + '2' * 64, bmh_dns_managed=False),
                environment=dict(PATH=str(tools) + ':' + os.environ['PATH'], CALL_LOG=str(calls)),
                tasks=list(deploy_steps('tasks', skip=['tasks/source.yml'])))]))
            for expected, error, echo in failures:
                with self.subTest(expected + (' (token repeated)' if echo else '') + (' (no text)' if not error else '')):
                    calls.unlink(missing_ok=True)
                    env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'), RUNNER_TEMP=str(folder),
                               GHCR_USERNAME='synthetic', GHCR_TOKEN='synthetic-token-do-not-print', FAKE_LOGIN_ERROR=error,
                               FAKE_LOGIN_ECHO='1' if echo else '')
                    result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play)], env=env, capture_output=True, text=True, timeout=90)
                    output = result.stdout + result.stderr
                    # The original semantics hold: a failed login fails the run, before anything is deployed.
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertEqual(calls.read_text().splitlines(), ['docker login ghcr.io --username synthetic --password-stdin'])
                    # Only the return code and the class are said; nothing Docker printed, no credential, no registered result.
                    self.assertIn(f'(return code 1, class {expected})', output)
                    for hidden in ('SYNTHETIC-LEAK', 'synthetic-token-do-not-print', 'dial tcp', 'docker.sock', 'no such host'):
                        self.assertNotIn(hidden, output, hidden)
                    # The folder with the login is gone after a failure too.
                    self.assertEqual(list((folder / 'login').iterdir()), [])

    def test_mysql_option_files_escape_a_password_the_way_mysql_reads_it_back(self):
        # Real Ansible: its string rules inside a playbook differ from plain Jinja's. Only the owner is dropped, which needs root.
        # What MySQL reads back was checked with 9.7's own parser (my_print_defaults --show); the deployment rehearsal logs in with such passwords.
        configuration = {task['name']: task for task in yaml.safe_load((ANSIBLE / 'tasks/configuration.yml').read_text())}
        write = dict(configuration['Write the MySQL client option files'])
        module = write['ansible.builtin.template']
        write['ansible.builtin.template'] = {key: value for key, value in module.items() if key not in ('owner', 'group')}
        passwords = {'db-root-password': 'a"b\\c $d \'e\' #f;g ', 'db-password': 'x\\n\\t\\b {{ 7*7 }} {% raw %} \\'}
        written = {'mysql-root.cnf': 'a\\"b\\\\c $d \'e\' #f;g ', 'mysql-app.cnf': 'x\\\\n\\\\t\\\\b {{ 7*7 }} {% raw %} \\\\'}
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            shutil.copytree(ANSIBLE / 'templates', folder / 'templates')
            secrets = folder / '.deploy/secrets'
            secrets.mkdir(parents=True)
            # Read as data, as Configure reads Parameter Store: a value written in the playbook itself would be templated.
            (folder / 'play.yml').write_text(yaml.safe_dump([dict(
                hosts='localhost', gather_facts=False, vars=dict(bmh_root=str(folder), bmh_environment='staging'),
                tasks=[{'ansible.builtin.set_fact': {'bmh_ssm': "{{ lookup('ansible.builtin.file', 'parameters.json') | from_json }}"}},
                       configuration['Name the configuration revisions'], configuration['Check the passwords fit the files they go into'], write,
                       {'ansible.builtin.debug': {'msg': 'REVISIONS {{ bmh_db_revision }} {{ bmh_redis_revision }}'}}])]))

            def configure(success=True, **changed):
                parameters = dict(SYNTHETIC_PARAMETERS)
                for name, value in dict(passwords, **changed).items():
                    parameters['/bmh/staging/' + name] = dict(parameters['/bmh/staging/' + name], Value=value)
                (folder / 'parameters.json').write_text(json.dumps(parameters))
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', 'play.yml'], cwd=folder, capture_output=True, text=True, timeout=120,
                                        env=dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_NOCOLOR='1'))
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                return re.search(r'REVISIONS (r\w+) (r\w+)', result.stdout).groups() if success else result.stdout + result.stderr

            database, redis = configure()
            for name, password in written.items():
                file = secrets / f'{name}.{database}'
                user = 'root' if name == 'mysql-root.cnf' else 'synthetic-db-user'
                self.assertEqual(file.read_text(), f'[client]\nuser={user}\npassword="{password}"\n', name)
                self.assertEqual(file.stat().st_mode & 0o777, 0o400, name)
            # A changed template names new files, so the ones running containers mount stay as they are.
            before = {path.name: path.read_text() for path in secrets.iterdir()}
            template = folder / 'templates/mysql-client.cnf.j2'
            template.write_text(template.read_text() + '# changed\n')
            changed_database, changed_redis = configure()
            self.assertNotEqual(changed_database, database)
            self.assertEqual(changed_redis, redis)
            self.assertEqual({name: (secrets / name).read_text() for name in before}, before)
            self.assertIn('# changed', (secrets / f'mysql-root.cnf.{changed_database}').read_text())
            # A line break cannot be written into these files: refused, and the value is not shown.
            for line_break in ('\n', '\r'):
                output = configure(False, **{'db-root-password': f'synthetic-hidden{line_break}value'})
                self.assertIn('has a line break', output)
                self.assertNotIn('synthetic-hidden', output)

    def test_redis_users_file_stores_only_the_hash_and_gives_the_application_no_admin_commands(self):
        import hashlib
        acl = self.render('redis.acl.j2')
        self.assertNotIn('synthetic-redis-password', acl)
        # default stays off (nobody can log in as it); its few permissions are for Redis checking the rate limiter's transactions when it replays its file.
        self.assertIn('user default off ~* -@all +select +incrby +pexpireat +del', acl.splitlines())
        self.assertIn('#' + hashlib.sha256(b'synthetic-redis-password').hexdigest(), acl)
        health = next(line for line in acl.splitlines() if line.startswith('user health '))
        self.assertIn('nopass', health)
        self.assertTrue(health.endswith('-@all +ping'))
        application = next(line for line in acl.splitlines() if line.startswith('user bmh '))
        for allowed in ('+get', '+setex', '+del', '+scan', '+keys', '+info', '+evalsha', '+script|load', '+incrby'):
            self.assertIn(allowed, application.split())
        for forbidden in ('+@all', '+@admin', '+@dangerous', '+config', '+flushall', '+flushdb', '+eval', '+debug', '+shutdown', '+acl', '+subscribe'):
            self.assertNotIn(forbidden, application.split())

    def test_redis_memory_overcommit_is_persisted_and_applied_only_when_the_running_value_differs(self):
        """The tasks of configure.yml with a stand-in sysctl; the file is written for real (its owner is root: the infra tests run as root)."""
        names = ['Keep the memory overcommit setting Redis needs', 'Read the running memory overcommit setting', 'Apply it without a reboot']
        plays = yaml.safe_load((ANSIBLE / 'configure.yml').read_text())
        tasks = {task['name']: task for task in plays[1]['tasks'][0]['block']}
        for running, applied in (('0', True), ('1', False)):
            with self.subTest(running=running), tempfile.TemporaryDirectory() as temporary:
                folder = Path(temporary)
                target, calls = folder / '60-bmh-redis.conf', folder / 'calls'
                (folder / 'sysctl').write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {calls}\n[ "$1" != -n ] || echo {running}\n')
                (folder / 'sysctl').chmod(0o755)
                (folder / 'play.yml').write_text(yaml.safe_dump([dict(name='overcommit', hosts='localhost', gather_facts=False,
                    vars={'bmh_sysctl_file': str(target)}, environment={'PATH': f'{folder}:{os.environ["PATH"]}'},
                    tasks=[tasks[name] for name in names])]))
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(folder / 'play.yml')],
                                        env=dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote')),
                                        capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual((target.read_text(), target.stat().st_mode & 0o777), ('vm.overcommit_memory = 1\n', 0o644))
                self.assertEqual(calls.read_text().splitlines(), ['-n vm.overcommit_memory'] + ([f'-p {target}'] if applied else []))

    def test_a_docker_runtime_change_is_deferred_or_stops_the_stack_cleanly_before_the_pinned_install(self):
        """The Docker tasks of packages.yml with stand-ins for apt, dpkg, flock, Compose and Docker; each call is logged in order."""
        names = ['Read the installed Docker engine and containerd', 'Look for a release this server runs',
                 'Decide whether the Docker runtime changes under a running application', 'Defer the Docker runtime change until planned downtime is allowed',
                 'Stop the stack cleanly before the Docker runtime changes', 'Install the pinned Docker packages']
        tasks = [task for task in yaml.safe_load((ANSIBLE / 'tasks/packages.yml').read_text()) if task['name'] in names]
        self.assertEqual([task['name'] for task in tasks], names)  # in this order, with nothing that changes the host between them
        # The stand-in for apt accepts only what the real module documents, so a parameter it does not have fails here too.
        from ansible.modules import apt
        supported = set(yaml.safe_load(apt.DOCUMENTATION)['options'])
        used = {key for task in yaml.safe_load((ANSIBLE / 'tasks/packages.yml').read_text()) for part in [task, *task.get('block', [])]
                for key in part.get('ansible.builtin.apt', {})}
        self.assertLessEqual(used, supported)

        def fake_apt(task):
            if 'ansible.builtin.apt' in task:
                task = {**{k: v for k, v in task.items() if k != 'ansible.builtin.apt'}, 'fake_apt': task['ansible.builtin.apt']}
            return {**task, 'block': [fake_apt(t) for t in task['block']]} if 'block' in task else task

        with tempfile.TemporaryDirectory(prefix='bmh-runtime-') as temporary:
            folder = Path(temporary)
            tools, library, calls, root = folder / 'bin', folder / 'library', folder / 'calls', folder / 'app'
            for path in (tools, library, root / 'releases/r/scripts'):
                path.mkdir(parents=True)
            (library / 'fake_apt.py').write_text(
                'import os\nfrom ansible.module_utils.basic import AnsibleModule\n'
                'module = AnsibleModule(argument_spec=dict(name=dict(type="list"), state=dict(), install_recommends=dict(type="bool"), allow_downgrade=dict(type="bool"),'
                ' lock_timeout=dict(type="int")))\n'
                'open(os.environ["CALL_LOG"], "a").write("apt install " + " ".join(module.params["name"]) + "\\n")\n'
                'module.fail_json(msg="apt failed") if os.environ.get("FAIL_APT") == "install" else module.exit_json(changed=True)\n')
            (library / 'fake_mounts.py').write_text(
                'import os\nfrom ansible.module_utils.basic import AnsibleModule\nmodule = AnsibleModule(argument_spec={})\n'
                'module.exit_json(ansible_facts=dict(mounts=[dict(mount="/boot", size_available=10**12), dict(mount="/", size_available=int(os.environ["FREE"]))]))\n')
            stubs = {
                'dpkg-query': 'printf "%b" "$INSTALLED"',
                'dpkg': 'echo "dpkg $*" >> "$CALL_LOG"; printf "%s" "$AUDIT"',
                'apt-get': 'echo "apt download $*" >> "$CALL_LOG"; [ "$FAIL_APT" != download ]',
                'flock': 'echo "flock $1 $2 $3" >> "$CALL_LOG"; shift 3; exec "$@"',
                # The database container: its state, and its log since a time (only the log of its last start has the shutdown that counts).
                # Like a real log, more follows the shutdown line: 1 MiB, more than a pipe holds, so a reader that stops at the first match
                # (grep -q) always kills `docker logs` with SIGPIPE, which pipefail reports as a failed check after a clean shutdown.
                # FAIL_LOGS: the log cannot be read (docker logs fails after its output).
                'docker': 'echo "docker $1" >> "$CALL_LOG"; case "$1" in inspect) echo "$DB_STATE" ;; '
                          'logs) { [ "$3" = 2026-12-20T10:00:00Z ] && printf "%s\\n" "$DB_LOG" || echo "[System] mysqld: Shutdown complete (old)"; } || exit; '
                          'yes "[Note] [MY-000000] after the shutdown" | head -c 1048576 || exit; [ -z "$FAIL_LOGS" ] ;; esac',
            }
            for name, body in stubs.items():
                (tools / name).write_text('#!/bin/bash\n' + body + '\n')
                (tools / name).chmod(0o755)
            compose = root / 'releases/r/scripts/compose.sh'
            # ALREADY_STOPPED: an earlier attempt stopped the stack, so `stop` finds nothing to stop and no new shutdown happens.
            compose.write_text('#!/bin/bash\necho "compose $*${ALREADY_STOPPED:+ (nothing running)}" >> "$CALL_LOG"\n[ "$1" = ps ] && echo db-container\nexit 0\n')
            compose.chmod(0o755)
            play = folder / 'play.yml'
            play.write_text(yaml.safe_dump([dict(
                name='Docker runtime', hosts='localhost', gather_facts=False, become=False,
                vars=dict(bmh_root=str(root), bmh_user=getpass.getuser(), bmh_docker_version='5:29.10.2-1', bmh_containerd_version='2.4.3-1',
                          bmh_buildx_version='0.39.1-1', bmh_compose_version='5.8.1-1', bmh_docker_suffix='~ubuntu.24.04~noble', bmh_commit='c' * 40),
                environment=dict(PATH=str(tools) + ':' + os.environ['PATH']),
                tasks=[{'name': 'Read the mounts', 'fake_mounts': {}}] + [fake_apt(task) for task in tasks])]))
            pinned = 'docker-ce 5:29.10.2-1~ubuntu.24.04~noble\\ncontainerd.io 2.4.3-1~ubuntu.24.04~noble\\n'
            old_docker = 'docker-ce 5:29.9.3-1~ubuntu.24.04~noble\\ncontainerd.io 2.4.3-1~ubuntu.24.04~noble\\n'
            newer_containerd = 'docker-ce 5:29.10.2-1~ubuntu.24.04~noble\\ncontainerd.io 2.4.4-1~ubuntu.24.04~noble\\n'
            clean = dict(DB_STATE='false 0 false 2026-12-20T10:00:00Z', DB_LOG='[System] [MY-010910] [Server] /usr/sbin/mysqld: Shutdown complete (mysqld 9.7.4).')

            def run(installed, allow=None, current=True, **environment):
                calls.write_text('')
                (folder / 'maintenance.json').unlink(missing_ok=True)
                link = root / 'current'
                link.unlink(missing_ok=True)
                if current:
                    link.symlink_to('releases/r')
                variables = {} if allow is None else {'bmh_allow_planned_downtime': allow}
                env = dict(os.environ, ANSIBLE_LIBRARY=str(library), ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'),
                           RUNNER_TEMP=str(folder), CALL_LOG=str(calls), INSTALLED=installed, **{'AUDIT': '', 'FREE': str(10 ** 11), **clean, **environment})
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play), '-e', json.dumps(variables)],
                                        env=env, capture_output=True, text=True, timeout=120)
                return result, [line.split(' ')[0] + ' ' + line.split(' ')[1] for line in calls.read_text().splitlines()]

            stop = ['dpkg --audit', 'apt download', 'flock --wait', 'compose stop', 'compose ps', 'docker inspect', 'docker logs']
            # The pinned versions are installed, Buildx or Compose differ only, or no release runs here (a new server): no stop, the install as before.
            for installed, current in [(pinned, True), (pinned, False), (old_docker, False)]:
                result, log = run(installed, allow=False, current=current)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(log, ['apt install'], (installed, current))
                self.assertFalse((folder / 'maintenance.json').exists())
            # Not allowed (CD without the checkbox), the engine older or containerd newer than the pin: the requirement is written and nothing else runs.
            for installed in (old_docker, newer_containerd):
                result, log = run(installed, allow=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(log, [])
                requirement = json.loads((folder / 'maintenance.json').read_text())
                self.assertEqual(requirement['release'], 'c' * 40)
                self.assertIn('pinned: docker-ce 5:29.10.2-1, containerd.io 2.4.3-1', requirement['reason'])
                self.assertEqual(requirement['maintenance_page'], 'no: Nginx stops with the rest of the stack')
                self.assertIn('required, by hand, before', requirement['backup'])
            # Allowed (the checkbox, or an operator's run without CD's setting): every check while the site serves, the clean stop under the lock, then the install.
            for allow in (True, None):
                result, log = run(old_docker, allow=allow)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(log, stop + ['apt install'])
            self.assertIn('flock --wait 900', calls.read_text())
            # The download resolves the exact pins with the install's options.
            self.assertIn('apt download install --download-only --yes --no-install-recommends --allow-downgrades docker-ce=5:29.10.2-1~ubuntu.24.04~noble '
                          'docker-ce-cli=5:29.10.2-1~ubuntu.24.04~noble containerd.io=2.4.3-1~ubuntu.24.04~noble docker-buildx-plugin=0.39.1-1~ubuntu.24.04~noble '
                          'docker-compose-plugin=5.8.1-1~ubuntu.24.04~noble', calls.read_text())
            # A retry after an earlier attempt stopped MySQL cleanly: the evidence of that shutdown (exit 0, "Shutdown complete" since its last start) is accepted.
            result, log = run(old_docker, allow=True, ALREADY_STOPPED='1')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(log, stop + ['apt install'])
            self.assertIn('compose stop (nothing running)', calls.read_text())
            # A check that fails before the stop stops nothing; one that fails after it leaves the packages as they are. A wrong state needs no log.
            for environment, expected in [(dict(AUDIT='The following packages are only half configured'), ['dpkg --audit']),
                                          (dict(FREE=str(2 ** 31 - 1)), ['dpkg --audit']),
                                          (dict(FAIL_APT='download'), ['dpkg --audit', 'apt download']),
                                          (dict(DB_STATE='false 137 false 2026-12-20T10:00:00Z'),stop[:-1]),
                                          (dict(DB_STATE='false 0 true 2026-12-20T10:00:00Z'),stop[:-1]),
                                          (dict(DB_STATE='true 0 false 2026-12-20T10:00:00Z'),stop[:-1]),
                                          # Only an older shutdown, before the last start, says "Shutdown complete": it does not count.
                                          (dict(DB_LOG='[ERROR] [MY-000000] mysqld: killed'), stop),
                                          # The log cannot be read: no evidence of a clean shutdown, even with the line in what came out.
                                          (dict(FAIL_LOGS='1'), stop)]:
                with self.subTest(environment):
                    result, log = run(old_docker, allow=True, **environment)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(log, expected)

    def test_docker_live_restore_is_enabled_in_the_daemon_file_without_dropping_other_settings(self):
        import base64
        tasks = {task['name']: task for task in yaml.safe_load((ANSIBLE / 'tasks/packages.yml').read_text())}
        task = tasks['Enable Docker live-restore']['ansible.builtin.copy']
        # Docker validates the whole file first and a reload applies it; both names must exist in the play.
        self.assertEqual(task['validate'], '/usr/bin/dockerd --validate --config-file=%s')
        self.assertEqual(tasks['Enable Docker live-restore']['notify'], 'Reload Docker')
        handlers = {handler['name']: handler for handler in yaml.safe_load((ANSIBLE / 'configure.yml').read_text())[1]['handlers']}
        self.assertEqual(handlers['Reload Docker']['ansible.builtin.systemd_service'], {'name': 'docker', 'state': 'reloaded'})
        engine = Environment(undefined=StrictUndefined)
        engine.filters.update(b64decode=lambda value: base64.b64decode(value).decode(), from_json=json.loads,
                              to_nice_json=lambda value: json.dumps(value, indent=4, sort_keys=True),
                              combine=lambda left, right: {**left, **right})
        template = engine.from_string(task['content'])
        existing = base64.b64encode(b'{"log-driver": "journald", "live-restore": false}').decode()
        self.assertEqual(json.loads(template.render(bmh_daemon_config={'content': existing})), {'log-driver': 'journald', 'live-restore': True})
        for absent in ({}, {'content': base64.b64encode(b'  \n').decode()}):
            self.assertEqual(json.loads(template.render(bmh_daemon_config=absent)), {'live-restore': True})

    def test_every_download_is_checked_against_a_sha256(self):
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

    def test_placeholder_certificate_is_made_once_and_never_replaces_a_real_one(self):
        task = next(t for t in yaml.safe_load((ANSIBLE / 'tasks/release.yml').read_text())
                    if t['name'] == 'Make sure Nginx has a certificate to start with')
        with tempfile.TemporaryDirectory(prefix='bmh-placeholder-rehearsal-') as temporary:
            folder = Path(temporary)
            root = folder / 'app'
            ssl = root / 'nginx/tls'
            ssl.mkdir(parents=True)  # Configure creates the installation directory and nginx/tls, owned by the deploy user
            play = folder / 'placeholder.yml'
            play.write_text(yaml.safe_dump([dict(
                name='Placeholder rehearsal', hosts='localhost', gather_facts=False, become=True,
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

            def pin_of(path):
                """The public key of the first certificate in a file, as curl pins it."""
                return 'sha256//' + subprocess.check_output(
                    f'openssl x509 -in {path} -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | openssl base64', shell=True, text=True).strip()

            def expired_bundle(name, marker=True):
                """An expired certificate in the bundle; marker writes the placeholder marker that names its key (as the task does for a placeholder)."""
                key, request, certificate = str(folder / 'key.pem'), str(folder / 'request.csr'), str(folder / 'cert.pem')
                subprocess.run(['openssl', 'req', '-new', '-nodes', '-newkey', 'rsa:2048', '-keyout', key,
                                '-out', request, '-subj', '/CN=' + name], check=True, capture_output=True)
                subprocess.run(['openssl', 'x509', '-req', '-in', request, '-signkey', key, '-days', '0',
                                '-out', certificate], check=True, capture_output=True)
                (ssl / 'bundle.pem').write_text(Path(certificate).read_text() + Path(key).read_text())
                (ssl / 'bundle.pem').chmod(0o600)
                if marker:
                    (ssl / '.placeholder').write_text(pin_of(certificate) + '\n')

            def expires(path):
                return subprocess.run(['openssl', 'x509', '-checkend', '3600', '-noout', '-in', str(path)],
                                      capture_output=True).returncode != 0

            self.assertEqual(run(), (True, 'created the placeholder certificate'))
            self.assertTrue((ssl / '.placeholder').is_file())
            self.assertEqual((ssl / 'bundle.pem.good').read_text(), (ssl / 'bundle.pem').read_text())
            self.assertEqual(oct((ssl / 'bundle.pem').stat().st_mode & 0o777), '0o600')
            # Nginx runs as root without DAC_OVERRIDE, so the placeholder must belong to root, as the bundle Certbot publishes does.
            owned_by_root = lambda *names: all((ssl / name).lstat().st_uid == 0 for name in names)
            self.assertTrue(owned_by_root('bundle.pem', 'bundle.pem.good', '.placeholder'))
            # The marker names the placeholder's public key, which deploy.sh and restore.sh pin; the deployment user reads it, and only root can change it.
            self.assertEqual((ssl / '.placeholder').read_text(), pin_of(ssl / 'bundle.pem') + '\n')
            self.assertEqual(oct((ssl / '.placeholder').stat().st_mode & 0o777), '0o644')
            self.assertIn('DNS:staging.example.test', subprocess.check_output(
                ['openssl', 'x509', '-in', str(ssl / 'bundle.pem'), '-noout', '-ext', 'subjectAltName'], text=True))
            first = (ssl / 'bundle.pem').read_text()
            # A retry while the placeholder is valid changes nothing.
            self.assertEqual(run(), (False, 'kept the existing certificate'))
            self.assertEqual((ssl / 'bundle.pem').read_text(), first)

            # A placeholder an older version left to another owner, or with another mode, is repaired once and then kept.
            os.chown(ssl / 'bundle.pem', 12345, 12345)
            changed, output = run()
            self.assertTrue(changed)
            self.assertTrue(output.startswith('repaired the placeholder certificate'), output)
            self.assertTrue(owned_by_root('bundle.pem'))
            (ssl / 'bundle.pem').chmod(0o644)
            self.assertTrue(run()[0])
            self.assertEqual(oct((ssl / 'bundle.pem').stat().st_mode & 0o777), '0o600')
            self.assertEqual(run(), (False, 'kept the existing certificate'))

            # A link where the bundle or the known-good copy belongs is replaced, never followed: what it pointed at is not touched.
            victims = {name: folder / ('victim-' + name) for name in ('bundle', 'good', 'marker')}
            for victim in victims.values():
                victim.write_text('not a certificate')
            for name, victim in (('bundle.pem', victims['bundle']), ('bundle.pem.good', victims['good']), ('.placeholder', victims['marker'])):
                (ssl / name).unlink()
                (ssl / name).symlink_to(victim)
            self.assertTrue(run()[0])
            self.assertEqual({name: victim.read_text() for name, victim in victims.items()}, {name: 'not a certificate' for name in victims})
            for name in ('bundle.pem', 'bundle.pem.good', '.placeholder'):
                self.assertTrue((ssl / name).is_file() and not (ssl / name).is_symlink(), name)
            self.assertTrue(owned_by_root('bundle.pem', 'bundle.pem.good', '.placeholder'))

            # An expired placeholder is replaced: it is never silently served.
            expired_bundle('old')
            self.assertTrue(expires(ssl / 'bundle.pem'))
            self.assertEqual(run(), (True, 'renewed the expiring placeholder certificate'))
            self.assertFalse(expires(ssl / 'bundle.pem'))
            self.assertTrue((ssl / '.placeholder').is_file())

            # A real certificate (no marker) is never touched, even when it is expired: Certbot renews it.
            (ssl / '.placeholder').unlink()
            expired_bundle('real', marker=False)
            real = (ssl / 'bundle.pem').read_text()
            self.assertEqual(run(), (False, 'kept the existing certificate'))
            self.assertEqual((ssl / 'bundle.pem').read_text(), real)
            self.assertFalse((ssl / '.placeholder').exists())

            # A marker that names another key than the bundle's (a renewal was interrupted after the real certificate was served) is stale: the certificate is not
            # replaced by a placeholder, even though it is expired, and the marker is removed.
            (ssl / '.placeholder').write_text('sha256//' + 'A' * 43 + '=\n')
            self.assertEqual(run(), (False, 'kept the existing certificate (the stale placeholder marker was removed)'))
            self.assertEqual((ssl / 'bundle.pem').read_text(), real)
            self.assertFalse((ssl / '.placeholder').exists())

            # A folder that is a link is refused, so nothing is written where the link points.
            elsewhere = folder / 'elsewhere'
            elsewhere.mkdir()
            shutil.rmtree(ssl)
            ssl.symlink_to(elsewhere)
            self.assertIn('must be a folder of its own', run(success=False))
            self.assertEqual(list(elsewhere.iterdir()), [])

            # So is a link higher up: the folders above belong to the deployment user, and the task works only in the real installation folder.
            ssl.unlink()
            (root / 'nginx').rename(root / 'nginx-real')
            (root / 'nginx-real/tls').mkdir()
            (root / 'nginx').symlink_to(root / 'nginx-real')
            self.assertIn('must be a folder of its own', run(success=False))
            self.assertEqual(list((root / 'nginx-real/tls').iterdir()), [])

    def test_source_delivery_and_rerun_preserve_runtime_state(self):
        # Real Git bundle transfer and real Ansible file operations. Only external
        # AWS and Docker commands are replaced; no application stack is started.
        with tempfile.TemporaryDirectory(prefix='bmh-host-rehearsal-') as temporary:
            folder = Path(temporary)
            source, target, home, tools = [folder / name for name in ['source', 'target', 'home', 'bin']]
            for path in [source, home, tools]: path.mkdir()
            # What the archive carries (only these paths), and a file it must leave out.
            shutil.copytree(ROOT / 'scripts', source / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copytree(ROOT / 'deploy', source / 'deploy')
            for name in ('docker-compose.prod.yml', 'versions.env'):
                shutil.copy(ROOT / name, source / name)
            (source / 'application.txt').write_text('synthetic source')
            def git(*args):
                return subprocess.run(['git', '-C', str(source), *args], check=True, capture_output=True, text=True).stdout.strip()
            git('init')
            git('add', '.')
            git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '-m', 'synthetic fixture')
            for name, body in [('aws', '# Like the real CLI, a profile must exist in the credentials file.\n'
                                 'grep -q "^\\[$2\\]" "$FAKE_AWS_HOME/.aws/credentials" 2>/dev/null || { echo "The config profile ($2) could not be found" >&2; exit 255; }\n'
                                 'echo arn:aws:iam::000000000000:user/bmh-server-staging'), ('docker', 'cat >/dev/null'), ('systemd-tmpfiles', 'exit 0')]:
                path = tools / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            (home / '.docker').mkdir()
            (home / '.docker/config.json').write_text('{"auths": {}}')
            shutil.copytree(ANSIBLE / 'templates', folder / 'templates')  # next to the rehearsal playbooks, where Ansible looks for templates
            play = folder / 'rehearse.yml'
            commit = git('rev-parse', 'HEAD')
            release = target / 'releases' / commit
            variables = dict(self.values, bmh_source=str(source), bmh_root=str(target), bmh_release=str(release),
                             bmh_home=str(home), bmh_user=getpass.getuser(), bmh_commit=commit, bmh_tmpfiles_file=str(folder / 'tmpfiles.conf'))
            # What deploy.yml runs before and for the source: the installation checks (a release never commissions a server), then the delivery.
            validate = {'ansible.builtin.import_tasks': str(ANSIBLE / 'tasks/validate-installation.yml'),
                        'vars': {'bmh_require_existing_configuration': True}}
            play.write_text(yaml.safe_dump([dict(name='Host filesystem rehearsal', hosts='localhost', gather_facts=False,
                vars=variables, environment={'PATH': str(tools) + ':' + os.environ['PATH']},
                tasks=[validate, {'ansible.builtin.import_tasks': str(ANSIBLE / 'tasks/source.yml')}])]))
            env = dict(os.environ, GHCR_USERNAME='synthetic', GHCR_TOKEN='synthetic-token',
                       FAKE_AWS_HOME=str(home), ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'))
            configure = folder / 'configure.yml'
            # Host setup has neither a source commit nor registry credentials.
            configure.write_text(yaml.safe_dump([dict(
                name='Configure an empty host', hosts='localhost', gather_facts=False,
                vars=dict(self.values, bmh_root=str(target), bmh_home=str(home),
                          bmh_user=getpass.getuser(), bmh_tmpfiles_file=str(folder / 'tmpfiles.conf')),
                environment={'PATH': str(tools) + ':' + os.environ['PATH']},
                handlers=[{'name': 'Load CloudWatch configuration', 'ansible.builtin.debug': {'msg': 'agent reload'}}],
                tasks=[{'ansible.builtin.import_tasks': str(ANSIBLE / 'tasks/validate-installation.yml')},
                       {'ansible.builtin.import_tasks': str(ANSIBLE / 'tasks/configuration.yml')}])]))

            def run(playbook=play, success=True, *options):
                settings = dict(env)
                if playbook == configure:
                    settings.pop('GHCR_USERNAME', None)
                    settings.pop('GHCR_TOKEN', None)
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(playbook), *options], env=settings, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                return result.stdout
            # A release cannot commission an empty host or change its environment.
            refused = run(success=False)
            self.assertIn('never configured', refused)
            self.assertIn('it runs configure.yml before the deploy', refused)
            self.assertFalse((target / '.git').exists())
            run(configure)
            self.assertFalse((target / '.git').exists())
            self.assertFalse((target / 'application.txt').exists())
            # The passwords are files, each owned by the one container user that reads it (Compose bind-mounts them as they are).
            secrets = target / '.deploy/secrets'
            self.assertEqual(secrets.stat().st_mode & 0o777, 0o700)
            expected = {'app-db-password': ('synthetic-db-password', 10001, 0o400), 'app-redis-password': ('synthetic-redis-password', 10001, 0o400),
                        'mysql-db-password': ('synthetic-db-password', 999, 0o400), 'db-root-password': ('synthetic-db-root-password', 999, 0o400),
                        'mysql-root.cnf': ('[client]\nuser=root\npassword="synthetic-db-root-password"\n', 999, 0o400),
                        'mysql-app.cnf': ('[client]\nuser=synthetic-db-user\npassword="synthetic-db-password"\n', 999, 0o400),
                        'mysql-backup.cnf': ('[client]\nuser=bmh_backup\npassword="syntheticbackuppassword0123"\n', 999, 0o400)}
            settings = dict(line.split('=', 1) for line in (target / '.env').read_text().splitlines() if line)
            revisions = {key: settings[key] for key in ('DB_CONFIG_REVISION', 'REDIS_CONFIG_REVISION')}
            for revision in revisions.values():
                self.assertRegex(revision, r'^r[0-9a-f]{16}$')
            expected = {f'{name}.{revisions["REDIS_CONFIG_REVISION" if "redis" in name else "DB_CONFIG_REVISION"]}': value for name, value in expected.items()}
            for name, (content, owner, mode) in expected.items():
                self.assertEqual((secrets / name).read_text(), content, name)
                self.assertEqual((secrets / name).stat().st_uid, owner, name)
                self.assertEqual((secrets / name).stat().st_mode & 0o777, mode, name)
            acl = secrets / f'redis.acl.{revisions["REDIS_CONFIG_REVISION"]}'
            self.assertEqual((acl.stat().st_uid, acl.stat().st_gid, acl.stat().st_mode & 0o777), (999, 1000, 0o400))
            self.assertNotIn('synthetic-redis-password', acl.read_text())
            # A rewritten parameter names a new set of files and leaves the old one exactly as it was: running containers still mount it.
            before = {path.name: path.read_text() for path in secrets.iterdir()}
            rotated = dict(self.values['bmh_ssm'])
            rotated['/bmh/staging/db-password'] = dict(rotated['/bmh/staging/db-password'], Value='rotated-db-password', Version=2,
                                                       LastModifiedDate='2026-12-02T00:00:00+00:00')
            run(configure, True, '-e', json.dumps({'bmh_ssm': rotated}))
            after = dict(line.split('=', 1) for line in (target / '.env').read_text().splitlines() if line)
            self.assertNotEqual(after['DB_CONFIG_REVISION'], revisions['DB_CONFIG_REVISION'])
            self.assertEqual(after['REDIS_CONFIG_REVISION'], revisions['REDIS_CONFIG_REVISION'])
            for name, content in before.items():
                self.assertEqual((secrets / name).read_text(), content, name)
            self.assertEqual((secrets / f'app-db-password.{after["DB_CONFIG_REVISION"]}').read_text(), 'rotated-db-password')
            self.assertNotIn('PASSWORD', (target / '.env').read_text().replace('MAIL_PASSWORD', ''))
            # A domain parameter that is not the domain Terraform manages stops Configure, naming both.
            mismatch = run(configure, False, '-e', 'bmh_domain=other.example.test')
            self.assertIn('is ' + DOMAIN + ', but Terraform manages other.example.test', mismatch)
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
            certificate = target / 'nginx/tls/bundle.pem'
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
            # The release folder is a complete archive of exactly that commit (only the paths a server runs), read-only, with its revision recorded,
            # and a second run neither touches it nor leaves a preparation folder or a runner archive behind.
            self.assertEqual((release / 'REVISION').read_text(), commit + '\n')
            self.assertFalse((release / 'application.txt').exists())
            for name in ('docker-compose.prod.yml', 'versions.env', 'scripts/deploy.sh', 'scripts/lib.sh', 'deploy/seccomp/chromium.json', 'deploy/phpmyadmin/config.user.inc.php', 'deploy/systemd/bmh-backup@.service'):
                self.assertTrue((release / name).is_file(), name)
            for path in (release, release / 'scripts', release / 'scripts/deploy.sh', release / 'REVISION'):
                self.assertEqual(path.stat().st_mode & 0o222, 0, path)
            self.assertEqual([p.name for p in (target / 'releases').iterdir()], [commit])
            self.assertFalse(list(folder.glob('*.tar')))
            modified = (release / 'REVISION').stat().st_mtime_ns
            run()
            self.assertEqual((release / 'REVISION').stat().st_mtime_ns, modified)
            # A release path that is not a folder is never replaced.
            shutil.rmtree(release, onerror=lambda function, path, error: (os.chmod(path, 0o700), function(path)))
            release.write_text('not a folder')
            self.assertEqual(release.read_text(), 'not a folder')
            run(success=False)
            self.assertEqual(release.read_text(), 'not a folder')
