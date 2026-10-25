"""Host provisioning contracts and a disposable filesystem rehearsal.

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
        self.assertEqual(os.geteuid(), 0, "Run in tests/support/ansible/Dockerfile")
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
            script = ('source "' + str(ROOT / 'scripts/lib/compose.sh') + '"\n'
                      'compose() { while [ "$1" != -ec ]; do shift; done; '
                      'shift; program=$1; shift; name=$1; shift 2; '
                      'sh -ec "$program" "$name" "$CERTIFICATE_ROOT" "$@"; }\n'
                      'prepare_production_certificate staging.example.test managed\n')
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
            for name in ['production.sh', 'compose.sh', 'environment.sh']:
                shutil.copyfile(ROOT / 'scripts/lib' / name, target / 'scripts/lib' / name)
            (target / 'scripts/load_secrets.sh').write_text('export DOMAIN=staging.example.test\n')
            calls = folder / 'calls'
            scripts = {
                'bootstrap_host.sh': 'printf "%s\\n" "$1" > .deploy/current-image',
                'deploy.sh': 'printf "%s\\n" "$1" > .deploy/current-image',
                'generate-ssl.sh': 'test "$1" = staging.example.test',
                'setup_backups.sh': ':',
            }
            for name, body in scripts.items():
                (target / 'scripts' / name).write_text(
                    '#!/bin/bash\nset -eu\nprintf "%s\\n" "' + name + ' $*" >> "$CALL_LOG"\n' + body + '\n')
            for name, body in {
                'docker': 'printf "%s\\n" STATIC_FILE_VERSION=fixture-release',
                'curl': 'printf "HTTP/1.1 200 OK\\r\\nx-bmh-release: %s\\r\\n" "$FIXTURE_RELEASE"',
            }.items():
                command = tools / name
                command.write_text('#!/bin/sh\nset -eu\n' + body + '\n')
                command.chmod(0o755)
            image = 'ghcr.io/example/app@sha256:' + '1' * 64
            variables = dict(bmh_root=str(target), bmh_user=getpass.getuser(),
                             bmh_environment='staging', bmh_image=image,
                             bmh_migration_mode='compatible-migrations',
                             bmh_enable_backups='{{ backups_enabled }}',
                             bmh_enable_backup_monitoring='{{ monitoring_enabled }}')
            play = folder / 'release.yml'
            play.write_text(yaml.safe_dump([dict(
                name='Release rehearsal', hosts='localhost', gather_facts=False,
                vars=variables,
                environment=dict(PATH=str(tools) + ':' + os.environ['PATH'],
                                 CALL_LOG=str(calls), FIXTURE_RELEASE='{{ fixture_release }}'),
                tasks=[{'ansible.builtin.import_tasks': str(ANSIBLE / 'tasks/release.yml')}])]))
            env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(folder / 'local'),
                       ANSIBLE_REMOTE_TEMP=str(folder / 'remote'))
            env.pop('PROJECT_ROOT', None)

            def run(release='fixture-release', success=True, backups=True, monitoring=True):
                result = subprocess.run([
                    'ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play),
                    '-e', json.dumps(dict(fixture_release=release, backups_enabled=backups,
                                         monitoring_enabled=monitoring))], env=env,
                    capture_output=True, text=True, timeout=90)
                if success:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                return calls.read_text().splitlines() if calls.exists() else []

            first = run()
            self.assertIn('bootstrap_host.sh ' + image, first)
            self.assertIn('generate-ssl.sh staging.example.test', first)
            self.assertIn('setup_backups.sh ', first)
            self.assertEqual((target / '.deploy/ansible-image').read_text(), image + '\n')
            before = len(first)
            repeated = run()[before:]
            self.assertFalse(any(line.startswith(('bootstrap_host.sh ', 'deploy.sh ')) for line in repeated))
            # Manual deployment changed the live image; do not trust the old Ansible marker.
            (target / '.deploy/current-image').write_text('previous-image\n')
            updated = run()[len(first) + len(repeated):]
            self.assertIn('deploy.sh ' + image + ' --compatible-migrations', updated)
            (target / '.deploy/ansible-image').unlink()
            run(release='wrong-release', success=False)
            self.assertFalse((target / '.deploy/ansible-image').exists())
            before_disabled = len(calls.read_text().splitlines())
            disabled = run(backups=False, monitoring=False)[before_disabled:]
            self.assertFalse(any(line.startswith('setup_backups.sh ') for line in disabled))
            before_invalid = calls.read_text()
            for backups, monitoring in [(True, False), (False, True)]:
                run(success=False, backups=backups, monitoring=monitoring)
                self.assertEqual(calls.read_text(), before_invalid)

    @unittest.skipUnless(shutil.which('ansible-playbook'), 'Install infra/ansible/requirements.txt')
    def test_pipeline_caches_builds_and_runs_python_checks_independently(self):
        import yaml
        jobs = yaml.safe_load((ROOT / '.github/workflows/pipeline.yml').read_text())['jobs']
        self.assertNotIn('needs', jobs['python_checks'])
        self.assertNotIn('needs', jobs['visual'])
        self.assertEqual(set(jobs['release']['needs']),
                         {'visual', 'infrastructure_checks', 'python_checks'})
        for job in ('visual', 'python_checks', 'release'):
            builds = [step['with'] for step in jobs[job]['steps']
                      if step.get('uses', '').startswith('docker/build-push-action@')]
            self.assertTrue(builds)
            for build in builds:
                self.assertTrue(build['load'])
                self.assertFalse(build.get('push', False))
                self.assertIn('type=gha,scope=', build['cache-from'])
        steps = jobs['release']['steps']
        candidate = [step for step in steps
                     if step.get('with', {}).get('file') == 'Dockerfile.prod'
                     and 'target' not in step['with']]
        self.assertEqual(len(candidate), 1)
        runtime = next(step for step in steps if step.get('name') == 'Verify application runtime')
        self.assertIn('--no-build --runtime-only', runtime['run'])

    def test_pipeline_publication_checks_the_verified_image_before_and_after_push(self):
        import sys
        import yaml

        workflow = yaml.safe_load((ROOT / '.github/workflows/pipeline.yml').read_text())
        self.assertIn('python_checks', workflow['jobs']['release']['needs'])
        self.assertNotIn('needs', workflow['jobs']['python_checks'])
        steps = workflow['jobs']['release']['steps']
        publish = next(step for step in steps if step.get('id') == 'publish')
        code = publish['run'].splitlines()
        self.assertEqual(code[0], "python3 - <<'PY'")
        self.assertEqual(code[-1], 'PY')
        code = '\n'.join(code[1:-1])
        revision = '1' * 40
        image_id = 'sha256:' + 'a' * 64
        digest = 'sha256:' + 'b' * 64
        image = 'ghcr.io/example/app:sha-' + revision
        with tempfile.TemporaryDirectory(prefix='bmh-publish-rehearsal-') as temporary:
            folder = Path(temporary)
            report = folder / 'test-artifacts/verification'
            report.mkdir(parents=True)
            tools = folder / 'bin'
            tools.mkdir()
            docker = tools / 'docker'
            docker.write_text('#!' + sys.executable + '\n' + """import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open('docker-calls.jsonl', 'a') as stream:
    stream.write(json.dumps(args) + '\\n')
if args[:2] == ['image', 'inspect']:
    print(os.getenv('REGISTRY_IMAGE_ID' if '@' in args[-1] else 'LOCAL_IMAGE_ID'))
elif args[0] == 'push':
    print('sha-fixture: digest: ' + os.environ['REGISTRY_DIGEST'] + ' size: 123')
""")
            docker.chmod(0o755)
            base = dict(image=image, image_id=image_id, revision=revision,
                        source_clean=True, visual_css_sha256='c' * 64, checks='runtime')
            env = dict(os.environ, PATH=str(tools) + ':' + os.environ['PATH'],
                       PYTHON_CHECKS_RESULT='success', APP_IMAGE=image, GITHUB_SHA=revision, GITHUB_OUTPUT=str(folder / 'output'),
                       VISUAL_CSS_SHA256='c' * 64, LOCAL_IMAGE_ID=image_id,
                       REGISTRY_IMAGE_ID=image_id, REGISTRY_DIGEST=digest)
            cases = [
                ('success', {}, {}, True),
                ('Python checks failed', {}, {'PYTHON_CHECKS_RESULT': 'failure'}, False),
                ('unknown scope', {'checks': 'unknown'}, {}, False),
                ('dirty checkout', {'source_clean': False}, {}, False),
                ('different CSS', {'visual_css_sha256': 'd' * 64}, {}, False),
                ('changed tag', {}, {'LOCAL_IMAGE_ID': 'sha256:' + 'd' * 64}, False),
                ('different registry image', {}, {'REGISTRY_IMAGE_ID': 'sha256:' + 'd' * 64}, False),
            ]
            for name, values, settings, success in cases:
                with self.subTest(case=name):
                    (report / 'verified-image.json').write_text(json.dumps(dict(base, **values)))
                    (report / 'release.json').unlink(missing_ok=True)
                    (folder / 'docker-calls.jsonl').unlink(missing_ok=True)
                    result = subprocess.run([sys.executable, '-c', code], cwd=folder,
                        env=dict(env, **settings), capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                    if success:
                        release = json.loads((report / 'release.json').read_text())
                        self.assertEqual(release['image'], 'ghcr.io/example/app@' + digest)
                    else:
                        self.assertFalse((report / 'release.json').exists())
                        if name != 'different registry image':
                            calls = (folder / 'docker-calls.jsonl')
                            recorded = calls.read_text() if calls.exists() else ''
                            self.assertNotIn('"push"', recorded)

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
            tasks = (ANSIBLE / 'tasks/application.yml').read_text()
            tasks = tasks.replace('src: environment.j2', 'src: ' + str(ANSIBLE / 'templates/environment.j2'))
            taskfile = folder / 'application.yml'
            taskfile.write_text(tasks)
            variables = dict(self.values, bmh_source=str(source), bmh_root=str(target),
                             bmh_home=str(home), bmh_user=getpass.getuser(), bmh_commit=git('rev-parse', 'HEAD'))
            import yaml
            play.write_text(yaml.safe_dump([dict(name='Host filesystem rehearsal', hosts='localhost', gather_facts=False,
                vars=variables, environment={'PATH': str(tools) + ':' + os.environ['PATH']},
                tasks=[{'ansible.builtin.import_tasks': str(taskfile)}])]))
            env = dict(os.environ, GHCR_USERNAME='synthetic', GHCR_TOKEN='synthetic-token',
                       ANSIBLE_LOCAL_TEMP=str(folder / 'local'), ANSIBLE_REMOTE_TEMP=str(folder / 'remote'))
            def run():
                result = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(play)], env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout
            run()
            certificate = target / 'nginx/ssl/key.pem'
            certificate.write_text('synthetic certificate state')
            backup = target / 'backups/keep.sql'
            backup.write_text('synthetic backup')
            (target / '.deploy/current-image').write_text('synthetic previous image')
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
