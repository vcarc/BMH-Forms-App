"""Host configuration and application release checks using a disposable filesystem.

Run with infra/ansible/requirements.txt installed; no AWS, Docker daemon or SSH.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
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


class TestHostConfiguration(unittest.TestCase):
    def setUp(self):
        self.engine = Environment(loader=FileSystemLoader(str(ANSIBLE / 'templates')), undefined=StrictUndefined)
        self.values = dict(bmh_environment='staging', bmh_server='synthetic-staging',
                          bmh_user='ubuntu', bmh_home='/home/ubuntu',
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
            denied = subprocess.run(['python', '-c',
                'import os,sys; os.setgid(65534); os.setuid(65534); '
                'sys.exit(0 if not os.path.isfile(sys.argv[1]) else 1)',
                str(domain / 'fullchain.pem')], capture_output=True, text=True)
            self.assertEqual(denied.returncode, 0, denied.stderr)
            script = ('PROJECT_ROOT="' + str(ROOT) + '"\nsource "' + str(ROOT / 'scripts/lib/deployment.sh') + '"\n'
                      'compose() { while [ "$1" != -ec ]; do shift; done; '
                      'shift; program=$1; shift; name=$1; shift 2; '
                      'sh -ec "$program" "$name" "$CERTIFICATE_ROOT" "$@"; }\n'
                      'prepare_certificate_files staging.example.test managed\n')
            env = dict(os.environ, CERTIFICATE_ROOT=str(ssl))
            for generation in (1, 2):
                if generation == 2:
                    for name in ('fullchain', 'privkey'):
                        (archive / (name + '2.pem')).write_text('renewed-' + name)
                        (domain / (name + '.pem')).unlink()
                        (domain / (name + '.pem')).symlink_to('../../archive/' + name + '2.pem')
                result = subprocess.run(['bash', '-c', script], env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), 'managed')
                self.assertEqual(os.readlink(ssl / 'cert.pem'), 'live/staging.example.test/fullchain.pem')
                self.assertEqual((ssl / 'key.pem').stat().st_mode & 0o777, 0o600)
                self.assertEqual((ssl / 'key.pem').stat().st_uid, 0)
                self.assertEqual(archive.stat().st_mode & 0o777, 0o700)
                self.assertEqual(live.stat().st_mode & 0o777, 0o700)
            self.assertEqual((ssl / 'cert.pem').read_text(), 'renewed-fullchain')

    def test_environment_preserves_compute_and_parameter_region_separation(self):
        values = dict(line.split('=', 1) for line in self.render('environment.j2').splitlines())
        self.assertEqual(values['AWS_REGION'], 'sa-east-1')
        self.assertEqual(values['BMH_BACKUP_METRIC_REGION'], 'us-east-1')
        self.assertEqual(values['AWS_PROFILE'], 'bmh-app-staging')
        self.assertEqual(values['SSM_PARAMETER_PREFIX'], '/bmh/staging')
        self.assertNotIn('AWS_SECRET_ACCESS_KEY', values)

    def test_agent_filters_only_owned_logs_without_managing_retention(self):
        config = json.loads(self.render('cloudwatch.json.j2'))
        streams = config['logs']['logs_collected']['journald']['collect_list']
        self.assertEqual([s['log_group_name'] for s in streams], ['/bmh/staging/app', '/bmh/staging/nginx', '/bmh/staging/backup'])
        self.assertEqual(streams[0]['matches'], [{'SYSLOG_IDENTIFIER': 'bmh-app'}])
        self.assertEqual(streams[1]['matches'], [{'SYSLOG_IDENTIFIER': 'bmh-nginx'}])
        self.assertEqual(len(streams[2]['units']), 3)
        self.assertTrue(all('retention_in_days' not in stream for stream in streams))
        self.assertNotIn('metrics', config)

    def test_production_log_configuration_has_no_staging_paths(self):
        self.values.update(bmh_environment='prod', bmh_server='synthetic-prod')
        self.assertNotIn('/staging/', self.render('cloudwatch.json.j2'))
        self.assertIn('/bmh/prod/app', self.render('cloudwatch.json.j2'))
        self.assertIn('bmh-app-prod', self.render('cloudwatch-common.toml.j2'))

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
            (target / 'scripts/lib').mkdir(parents=True)
            (target / '.deploy').mkdir()
            tools.mkdir()
            for name in ['deployment.sh', 'compose.sh', 'environment.sh']:
                shutil.copyfile(ROOT / 'scripts/lib' / name, target / 'scripts/lib' / name)
            (target / 'scripts/load_secrets.sh').write_text('[ "${FAIL_SECRET_LOAD:-0}" != 1 ] || return 31\nexport DOMAIN=staging.example.test\n')
            calls = folder / 'calls'
            scripts = {
                'deploy.sh': 'printf "%s\\n" "$1" > .deploy/current-image; printf "%s\\n" "$BMH_NGINX_IMAGE" > .deploy/current-nginx-image',
            }
            for name, body in scripts.items():
                (target / 'scripts' / name).write_text(
                    '#!/bin/bash\nset -eu\nprintf "%s\\n" "' + name + ' $*" >> "$CALL_LOG"\n' + body + '\n')
            for name, body in {
                'docker': 'if [ "$1" = inspect ] && [ "${INSPECTION_FAILURE:-0}" = 1 ]; then exit 23; fi; case "$*" in *"compose version"*) exit 0 ;; *"ps -q web"*) echo fixture-web ;; *"ps -q nginx"*) echo fixture-proxy ;; *".Config.Image"*fixture-web*) cat .deploy/current-image ;; *".Config.Image"*) printf "%s\\n" "$FIXTURE_PROXY" ;; *".State.Health.Status"*) echo healthy ;; *".State.Running"*) echo true ;; *) printf "%s\\n" STATIC_FILE_VERSION=fixture-release ;; esac',
                'curl': 'printf "HTTP/1.1 200 OK\\r\\nx-bmh-release: %s\\r\\n" "$FIXTURE_RELEASE"',
            }.items():
                command = tools / name
                command.write_text('#!/bin/sh\nset -eu\n' + body + '\n')
                command.chmod(0o755)
            image = 'ghcr.io/example/app@sha256:' + '1' * 64
            variables = dict(bmh_root=str(target), bmh_user=getpass.getuser(),
                             bmh_environment='staging', bmh_image=image,
                             bmh_migration_mode='compatible-migrations',
                             bmh_nginx_image='ghcr.io/example/app-nginx@sha256:' + '2' * 64,
                             bmh_enable_backups='{{ backups_enabled }}',
                             bmh_enable_backup_monitoring='{{ monitoring_enabled }}')
            play = folder / 'release.yml'
            release_tasks = folder / 'release-tasks.yml'
            release_tasks.write_text((ANSIBLE / 'tasks/release.yml').read_text()
                .replace('import_tasks: https.yml', 'import_tasks: ' + str(ANSIBLE / 'tasks/https.yml'))
                .replace('import_tasks: backups.yml', 'import_tasks: ' + str(folder / 'backups.yml')))
            # Backup preflight and timer behavior are exercised in test_backup_setup.py.
            (folder / 'backups.yml').write_text(yaml.safe_dump([dict(
                name='Record backup setup',
                **{'ansible.builtin.shell': 'printf "backup-setup\\n" >> "$CALL_LOG"; test "$FAIL_BACKUP_SETUP" != 1',
                   'when': 'bmh_enable_backups | bool', 'changed_when': False})]))
            play.write_text(yaml.safe_dump([dict(
                name='Release rehearsal', hosts='localhost', gather_facts=False,
                vars=variables,
                environment=dict(PATH=str(tools) + ':' + os.environ['PATH'],
                                 CALL_LOG=str(calls), FIXTURE_RELEASE='{{ fixture_release }}', FIXTURE_PROXY='{{ fixture_proxy }}', FAIL_BACKUP_SETUP='{{ fail_backup_setup }}',
                                 INSPECTION_FAILURE='{{ inspection_failure }}', FAIL_SECRET_LOAD='{{ fail_secret_load }}'),
                tasks=[{'ansible.builtin.import_tasks': str(release_tasks)}])]))
            env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'),
                       ANSIBLE_REMOTE_TEMP=str(folder / 'remote'))
            env.pop('PROJECT_ROOT', None)

            def run(release='fixture-release', success=True, backups=True, monitoring=True, proxy=None, fail_backup=False, inspection_failure=False, fail_secret_load=False):
                result = subprocess.run([
                    'ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play),
                    '-e', json.dumps(dict(fixture_release=release, backups_enabled=backups,
                                         monitoring_enabled=monitoring, fixture_proxy=proxy or variables['bmh_nginx_image'],
                                         fail_backup_setup='1' if fail_backup else '0',
                                         inspection_failure='1' if inspection_failure else '0',
                                         fail_secret_load='1' if fail_secret_load else '0'))], env=env,
                    capture_output=True, text=True, timeout=90)
                if success:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                return calls.read_text().splitlines() if calls.exists() else []

            first = run()
            self.assertIn('deploy.sh ' + image + ' --compatible-migrations', first)
            self.assertIn('backup-setup', first)
            before = len(first)
            repeated = run()[before:]
            self.assertFalse(any(line.startswith('deploy.sh ') for line in repeated))
            # A different deployed image requires the release procedure.
            (target / '.deploy/current-image').write_text('previous-image\n')
            updated = run()[len(first) + len(repeated):]
            self.assertIn('deploy.sh ' + image + ' --compatible-migrations', updated)
            run(release='wrong-release', success=False)
            run(proxy='unexpected-proxy', success=False)
            # Follow-up configuration failure must not restart the healthy application.
            run(success=False, fail_backup=True)
            before_resume = len(calls.read_text().splitlines())
            resumed = run()[before_resume:]
            self.assertIn('backup-setup', resumed)
            self.assertFalse(any(line.startswith('deploy.sh ') for line in resumed))
            # An inability to inspect the release must stop, not trigger a redeployment.
            for failure in ({'inspection_failure': True}, {'fail_secret_load': True}):
                before_failure = len(calls.read_text().splitlines())
                failed = run(success=False, **failure)[before_failure:]
                self.assertFalse(any(line.startswith('deploy.sh ') for line in failed))
                self.assertNotIn('backup-setup', failed)
            before_disabled = len(calls.read_text().splitlines())
            disabled = run(backups=False, monitoring=False)[before_disabled:]
            self.assertFalse(any(line.startswith('backup-setup') for line in disabled))
            before_invalid = calls.read_text()
            for backups, monitoring in [(True, False), (False, True)]:
                run(success=False, backups=backups, monitoring=monitoring)
                self.assertEqual(calls.read_text(), before_invalid)



    @unittest.skipUnless(shutil.which('ansible-playbook'), 'Install infra/ansible/requirements.txt')
    def test_source_delivery_and_rerun_preserve_runtime_state(self):
        # Real Git bundle transfer and real Ansible file operations. Only external
        # AWS and Docker commands are replaced; no application stack is started.
        with tempfile.TemporaryDirectory(prefix='bmh-host-rehearsal-') as temporary:
            folder = Path(temporary)
            source, target, home, tools = [folder / name for name in ['source', 'target', 'home', 'bin']]
            for path in [source, home, tools]: path.mkdir()
            (source / '.gitignore').write_text('.deploy/\nnginx/ssl/\nlogs/\nbackups/\n')
            (source / 'application.txt').write_text('synthetic source')
            def git(*args):
                return subprocess.run(['git', '-C', str(source), *args], check=True, capture_output=True, text=True).stdout.strip()
            git('init')
            git('add', '.')
            git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '-m', 'synthetic fixture')
            for name, body in [('aws', 'echo 000000000000'), ('docker', 'cat >/dev/null')]:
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
                       ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'))
            configuration = (ANSIBLE / 'tasks/configuration.yml').read_text().replace(
                'src: environment.j2', 'src: ' + str(ANSIBLE / 'templates/environment.j2')).replace(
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
            run(success=False)
            self.assertFalse((target / '.git').exists())
            run(configure)
            self.assertFalse((target / '.git').exists())
            self.assertFalse((target / 'application.txt').exists())
            environment = target / '.deploy/environment'
            configured = environment.read_text()
            for original, changed in [('BMH_ENVIRONMENT=staging', 'BMH_ENVIRONMENT=prod'),
                                      ('BMH_BACKUP_EXPECTED_BUCKET_OWNER=000000000000',
                                       'BMH_BACKUP_EXPECTED_BUCKET_OWNER=111111111111')]:
                environment.write_text(configured.replace(original, changed))
                run(success=False)
                self.assertFalse((target / '.git').exists())
            environment.write_text(configured)
            run()
            certificate = target / 'nginx/ssl/key.pem'
            certificate.write_text('synthetic certificate state')
            backup = target / 'backups/keep.sql'
            backup.write_text('synthetic backup')
            (target / '.deploy/current-image').write_text('synthetic previous image')
            run(configure)
            run()
            self.assertEqual(certificate.read_text(), 'synthetic certificate state')
            self.assertEqual(backup.read_text(), 'synthetic backup')
            self.assertEqual((target / '.deploy/current-image').read_text(), 'synthetic previous image')
            self.assertEqual((target / '.deploy/environment').stat().st_mode & 0o777, 0o600)
            self.assertEqual((target / 'application.txt').read_text(), 'synthetic source')
            self.assertFalse(list(folder.glob('*.bundle')))
            (target / 'application.txt').write_text('local tracked edit')
            result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play)], env=env, capture_output=True, text=True, timeout=120)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((target / 'application.txt').read_text(), 'local tracked edit')

    def test_required_check_rejects_failed_cancelled_and_skipped_dependencies(self):
        import sys
        import yaml
        workflow = yaml.safe_load((ROOT / '.github/workflows/application.yml').read_text())
        step = workflow['jobs']['checks']['steps'][0]
        code = '\n'.join(step['run'].splitlines()[1:-1])
        jobs = dict(changes=dict(result='success', outputs={}),
                    unit=dict(result='success', outputs={}),
                    integration=dict(result='success', outputs={'css_sha256': 'c' * 64}),
                    recovery=dict(result='success', outputs={}),
                    visual=dict(result='success', outputs={'css_sha256': 'c' * 64}),
                    infrastructure=dict(result='success', outputs={}))
        for dependency in jobs:
            for status, expected in [('success', True), ('failure', False), ('cancelled', False), ('skipped', False)]:
                with self.subTest(dependency=dependency, status=status):
                    jobs[dependency]['result'] = status
                    result = subprocess.run([sys.executable, '-c', code],
                        env=dict(os.environ, CHECK_RESULTS=json.dumps(jobs), APP_CHECKS='true', INFRA_CHECKS='true'), capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, expected, result.stderr)
            jobs[dependency]['result'] = 'success'
        jobs['visual']['outputs']['css_sha256'] = 'd' * 64
        result = subprocess.run([sys.executable, '-c', code],
            env=dict(os.environ, CHECK_RESULTS=json.dumps(jobs), APP_CHECKS='true', INFRA_CHECKS='true'), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)

    def test_publication_keeps_tested_image_ids_and_returns_both_digests(self):
        import sys
        import yaml
        workflow = yaml.safe_load((ROOT / '.github/workflows/application.yml').read_text())
        step = next(s for s in workflow['jobs']['release']['steps'] if s.get('id') == 'publish')
        code = '\n'.join(step['run'].splitlines()[1:-1])
        with tempfile.TemporaryDirectory(prefix='bmh-publication-test-') as temporary:
            folder = Path(temporary)
            tools = folder / 'bin'
            tools.mkdir()
            (folder / 'test-artifacts/verification').mkdir(parents=True)
            for name, program in {
                'git': 'import os,sys\nprint(os.environ["GITHUB_SHA"] if sys.argv[1] == "rev-parse" else os.getenv("DIRTY", ""))\n',
                'docker': 'import os,sys\na=sys.argv[1:]\n'
                    'if a[:2] == ["image", "inspect"]:\n'
                    '    print(os.environ["REGISTRY_ID"] if "@" in a[-1] else os.environ["LOCAL_ID"])\n'
                    'elif a[0] == "push": print("digest: sha256:" + "b" * 64 + " size: 123")\n',
            }.items():
                path = tools / name
                path.write_text('#!' + sys.executable + '\n' + program)
                path.chmod(0o755)
            identity = 'sha256:' + 'a' * 64
            env = dict(os.environ, PATH=str(tools) + ':' + os.environ['PATH'], GITHUB_SHA='c' * 40,
                APP_IMAGE='ghcr.io/example/app:sha-' + 'c' * 40, BMH_TEST_APP_IMAGE=identity,
                BMH_TEST_NGINX_IMAGE=identity, LOCAL_ID=identity, REGISTRY_ID=identity,
                GITHUB_OUTPUT=str(folder / 'output'))
            for change, success in [({}, True), ({'DIRTY': ' M app.py'}, False),
                                    ({'LOCAL_ID': 'changed'}, False), ({'REGISTRY_ID': 'changed'}, False)]:
                (folder / 'output').unlink(missing_ok=True)
                result = subprocess.run([sys.executable, '-c', code], cwd=folder,
                    env=dict(env, **change), capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                if success:
                    outputs = dict(line.split('=', 1) for line in (folder / 'output').read_text().splitlines())
                    self.assertEqual(outputs['image'], 'ghcr.io/example/app@sha256:' + 'b' * 64)
                    self.assertEqual(outputs['nginx_image'], 'ghcr.io/example/app-nginx@sha256:' + 'b' * 64)
