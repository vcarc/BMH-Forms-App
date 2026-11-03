"""Exercise host commissioning with recording commands; no sudo, AWS or Docker access."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestBackupSetup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bmh-backup-setup-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'scripts/lib').mkdir(parents=True)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'commands.jsonl'
        self.installed = self.root / 'units'
        self.installed.mkdir()
        for name in ('lib/deployment.sh', 'lib/compose.sh', 'lib/environment.sh', 'lib/backups.sh'):
            shutil.copy(ROOT / 'scripts' / name, self.root / 'scripts' / name)
        program = """set -euo pipefail
PROJECT_ROOT=$(pwd -P)
source "$PROJECT_ROOT/scripts/lib/deployment.sh"
source "$PROJECT_ROOT/scripts/lib/backups.sh"
validate_backup_configuration
result=$(configure_backup_scheduling)
printf '%s\\n' "$result"
if ! grep -qx 'BMH_BACKUP_COMMISSIONED=1' <<< "$result"; then
    /usr/bin/python3 "$PROJECT_ROOT/scripts/backup_health.py"
fi
"""
        program = program.replace('/usr/bin/python3', str(self.bin / 'python3'))
        (self.root / 'scripts/backup-setup-fixture.sh').write_text(program)
        # Substitute only the real installation path/PATH in the copied libraries.
        for name in ('deployment.sh', 'backups.sh'):
            helper = self.root / 'scripts/lib' / name
            helper.write_text(helper.read_text().replace('/opt/bmh-forms-app', str(self.root))
                              .replace('/usr/bin/python3', str(self.bin / 'python3'))
                              .replace('/etc/systemd/system/', str(self.installed) + '/')
                              .replace('export PATH=/usr/local/bin:/usr/bin:/bin',
                                       'export PATH="' + str(self.bin) + ':$PATH"'))
        shutil.copytree(ROOT / 'deploy', self.root / 'deploy')
        (self.root / '.deploy').mkdir()
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                        SETUP_LOG=str(self.log))
        stub = r"""import json, os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ['SETUP_LOG'], 'a') as stream:
    stream.write(json.dumps([name, *args]) + '\n')
if name == 'sudo':
    if args[0] == '-n':
        if os.getenv('NO_SUDO'): sys.exit(1)
        args = args[1:]
    os.execvp(args[0], args)
if name == 'install':
    import shutil
    for source in args[6:-1]: shutil.copy(source, Path(args[-1]) / Path(source).name)
if name == 'systemd-analyze' and os.getenv('BAD_UNITS'): sys.exit(1)
if name == 'uname': print('Linux')
if name == 'id': print('1000' if args == ['-u'] else 'synthetic-user')
if name == 'aws':
    if '--version' in args: print('aws-cli/2.31.0')
    else: print('{"IfNoneMatch": "", "ChecksumSHA256": ""}')
if name == 'docker' and 'ps' in args:
    print('' if os.getenv('BAD_DATABASE') else 'a' * 12)
if name == 'python3' and len(args) > 1 and args[0] == '-c' and 'json.load' in args[1]:
    value = json.load(sys.stdin)
    assert 'IfNoneMatch' in value and 'ChecksumSHA256' in value
if name == 'python3' and args == ['-'] and os.getenv('FAIL_PREFLIGHT'): sys.exit(11)
if name == 'python3' and any(a.endswith('/backup_health.py') for a in args) and os.getenv('FAIL_METRICS'): sys.exit(12)
if name == 'flock':
    import fcntl
    flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if {'-n', '--nonblock'} & set(args) else 0)
    try:
        fcntl.flock(int(args[-1]), flags)
    except (BlockingIOError, OSError, ValueError):
        sys.exit(1)
if name == 'systemctl':
    if args[0] == 'show' and os.getenv('FAIL_SERVICE_QUERY'): sys.exit(1)
    if args[0] == 'show': print('activating' if os.getenv('ACTIVE_BACKUP') else 'inactive')
    if args[0] == 'is-failed': sys.exit(1)
    if args[0] == 'daemon-reload' and os.getenv('FAIL_RELOAD'): sys.exit(1)
    if args[0] in ('is-active', 'is-enabled') and any(a.endswith('.timer') for a in args):
        sys.exit(0 if os.getenv('EXISTING_TIMER') else 3)
    if args[0] == 'start' and os.getenv('FAIL_BACKUP'): sys.exit(13)
    if args[0] == 'enable' and os.getenv('FAIL_ENABLE'): sys.exit(14)
"""
        for command in ('uname', 'id', 'aws', 'docker', 'python3', 'sudo', 'systemctl',
                        'systemd-analyze', 'install', 'flock'):
            path = self.bin / command
            path.write_text('#!' + sys.executable + '\n' + stub)
            path.chmod(0o755)

    def run_setup(self, *extra):
        # Represent the environment file delivered by Ansible before scheduling setup.
        settings = self.root / '.deploy/environment'
        if not settings.exists():
            environment = self.env.get('BMH_ENVIRONMENT', 'prod')
            settings.write_text('\n'.join([
                'BMH_ENVIRONMENT=' + environment,
                'SSM_PARAMETER_PREFIX=/bmh/' + environment,
                'AWS_REGION=sa-east-1',
                'BMH_BACKUP_PARAMETER_PREFIX=/bmh/backup/' + environment,
                'BMH_BACKUP_PARAMETER_PROFILE=bmh-app-' + environment,
                'BMH_BACKUP_SERVER=' + ('bmh-staging' if environment == 'staging' else 'bmh-forms-app'),
            ]) + '\n')
            settings.chmod(0o600)
        result = subprocess.run(['bash', str(self.root / 'scripts/backup-setup-fixture.sh'), *extra], env=self.env, cwd=self.root,
                                capture_output=True, text=True, timeout=20)
        return result

    def commands(self, name):
        return [v[1:] for v in map(json.loads, self.log.read_text().splitlines()) if v[0] == name] if self.log.exists() else []

    def assert_not_enabled(self):
        self.assertFalse(any(c[0] == 'enable' for c in self.commands('systemctl')))
        self.assertFalse((self.root / '.deploy/backup-setup-complete').exists())

    def test_first_setup_commissions_before_enabling_and_bypasses_release(self):
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('RELEASE_DISPATCH', result.stdout)
        self.assertIn('BMH_BACKUP_CHANGED=1', result.stdout)
        self.assertIn('BMH_BACKUP_COMMISSIONED=1', result.stdout)
        commands = list(map(json.loads, self.log.read_text().splitlines()))
        backup = commands.index(['systemctl', 'start', 'bmh-backup@synthetic-user.service'])
        publication = next(i for i, c in enumerate(commands) if any(a.endswith('/backup_health.py') for a in c))
        enable = next(i for i, c in enumerate(commands) if c[:2] == ['systemctl', 'enable'])
        self.assertLess(backup, publication)
        self.assertLess(publication, enable)
        self.assertTrue((self.root / '.deploy/backup-setup-complete').exists())
        self.assertFalse(any(c[0] in ('build', 'compose', 'exec') for c in self.commands('docker')))

    def test_staging_setup_preserves_configured_selection_for_scheduled_units(self):
        self.env.update(BMH_ENVIRONMENT='staging', AWS_REGION='sa-east-1')
        path = self.root / '.deploy/environment'
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        settings = dict(line.split('=', 1) for line in path.read_text().splitlines())
        self.assertEqual(settings['BMH_ENVIRONMENT'], 'staging')
        self.assertEqual(settings['SSM_PARAMETER_PREFIX'], '/bmh/staging')
        self.assertEqual(settings['BMH_BACKUP_PARAMETER_PROFILE'], 'bmh-app-staging')
        self.assertEqual(settings['BMH_BACKUP_PARAMETER_PREFIX'], '/bmh/backup/staging')
        self.assertEqual(settings['BMH_BACKUP_SERVER'], 'bmh-staging')
        self.assertNotIn('AWS_SECRET_ACCESS_KEY', settings)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        for unit in (self.root / 'deploy/systemd').glob('bmh-backup*.service'):
            self.assertIn('EnvironmentFile=-/opt/bmh-forms-app/.deploy/environment', unit.read_text())

    def test_repeat_preserves_paused_timers_and_skips_commissioning(self):
        self.assertEqual(self.run_setup().returncode, 0)
        self.log.unlink()
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(c[0] in ('enable', 'disable', 'start', 'stop') for c in self.commands('systemctl')))
        self.assertTrue(any(a.endswith('/backup_health.py') for c in self.commands('python3') for a in c))
        self.assertFalse(self.commands('install'))
        self.assertNotIn('BMH_BACKUP_CHANGED=1', result.stdout)
        self.assertNotIn('BMH_BACKUP_COMMISSIONED=1', result.stdout)

    def test_parameter_failure_does_not_install_or_enable(self):
        self.env['FAIL_PREFLIGHT'] = '1'
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertFalse(self.commands('sudo'))
        self.assert_not_enabled()

    def test_missing_database_does_not_install(self):
        self.env['BAD_DATABASE'] = '1'
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertFalse(self.commands('install'))

    def test_backup_failure_cancels_retry_and_leaves_timers_disabled(self):
        self.env['FAIL_BACKUP'] = '1'
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertIn(['stop', 'bmh-backup@synthetic-user.service'], self.commands('systemctl'))
        self.assertFalse(any(a.endswith('/backup_health.py') for c in self.commands('python3') for a in c))
        self.assert_not_enabled()

    def test_metric_failure_leaves_timers_disabled_and_can_be_retried(self):
        self.env['FAIL_METRICS'] = '1'
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assert_not_enabled()
        del self.env['FAIL_METRICS']
        self.assertEqual(self.run_setup().returncode, 0)

    def test_partial_enable_failure_disables_both_timers(self):
        self.env['FAIL_ENABLE'] = '1'
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertIn(['disable', '--now', 'bmh-backup@synthetic-user.timer',
                       'bmh-backup-monitor@synthetic-user.timer'], self.commands('systemctl'))
        self.assertFalse((self.root / '.deploy/backup-setup-complete').exists())

    def test_shared_deployment_lock_prevents_installation(self):
        (self.root / '.deploy/lock').mkdir()
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertFalse(self.commands('install'))

    def test_uncommissioned_active_schedule_requires_explicit_pause(self):
        self.env['EXISTING_TIMER'] = '1'
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertFalse(self.commands('install'))
        self.assert_not_enabled()


    def test_concurrent_setup_lock_prevents_installation(self):
        with (self.root / '.deploy/backup-setup.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.commands('install'))

    def test_active_service_prevents_unit_replacement(self):
        self.env['ACTIVE_BACKUP'] = '1'
        self.assertNotEqual(self.run_setup().returncode, 0)
        self.assertFalse(self.commands('install'))

    def run_refresh(self):
        return subprocess.run(['bash', '-c',
            'PROJECT_ROOT=$1; source "$PROJECT_ROOT/scripts/lib/deployment.sh"; source "$PROJECT_ROOT/scripts/lib/backups.sh"; '
            'if ! refresh_installed_backup_units; then exit 7; fi', '--', str(self.root)],
            env=self.env, capture_output=True, text=True, timeout=20)

    def prepare_refresh(self):
        (self.root / '.deploy/backup-setup-complete').write_text('Commissioned for synthetic-user\n')
        for unit in (self.root / 'deploy/systemd').iterdir():
            shutil.copy(unit, self.installed / unit.name)
        (self.installed / 'bmh-backup@.timer').write_text('previous timer configuration')

    def test_refresh_skips_uncommissioned_hosts_without_privileged_commands(self):
        self.assertEqual(self.run_refresh().returncode, 0)
        self.assertFalse(self.commands('sudo'))
        self.assertFalse(self.commands('python3'))

    def test_refresh_changes_units_without_touching_schedule_or_running_checks(self):
        self.prepare_refresh()
        # Enabled and paused states must not be queried to decide to start them.
        for enabled in ('', '1'):
            with self.subTest(enabled=enabled):
                self.env['EXISTING_TIMER'] = enabled
                (self.installed / 'bmh-backup@.timer').write_text('previous timer configuration')
                result = self.run_refresh()
                self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.installed / 'bmh-backup@.timer').read_bytes(),
                         (self.root / 'deploy/systemd/bmh-backup@.timer').read_bytes())
        self.assertFalse(any(c[0] in ('enable', 'disable', 'start', 'stop', 'restart') for c in self.commands('systemctl')))
        self.assertFalse(self.commands('python3'))
        self.assertFalse(self.commands('aws'))
        self.assertFalse(self.commands('docker'))

    def test_first_setup_stops_at_once_when_sudo_would_ask_for_a_password(self):
        self.env['NO_SUDO'] = '1'
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Passwordless sudo is required for backup setup; nothing was changed.', result.stderr)
        self.assertFalse(self.commands('install'))
        self.assertFalse(any(c[0] in ('start', 'enable') for c in self.commands('systemctl')))
        self.assertFalse(any(c[:1] == ['-v'] for c in self.commands('sudo')))

    def test_refresh_skips_identical_units_without_requiring_sudo(self):
        self.prepare_refresh()
        shutil.copy(self.root / 'deploy/systemd/bmh-backup@.timer', self.installed)
        self.env['NO_SUDO'] = '1'
        self.assertEqual(self.run_refresh().returncode, 0)
        self.assertFalse(self.commands('sudo'))

    def test_refresh_failures_propagate_without_schedule_changes(self):
        for fault in ('NO_SUDO', 'BAD_UNITS', 'FAIL_RELOAD', 'ACTIVE_BACKUP', 'FAIL_SERVICE_QUERY'):
            with self.subTest(fault=fault):
                self.prepare_refresh()
                self.env[fault] = '1'
                self.assertEqual(self.run_refresh().returncode, 7)
                del self.env[fault]
        self.assertFalse(any(c[0] in ('enable', 'disable', 'start', 'stop') for c in self.commands('systemctl')))

    def test_refresh_respects_setup_lock_and_commissioning_owner(self):
        self.prepare_refresh()
        with (self.root / '.deploy/backup-setup.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.run_refresh().returncode, 7)
        (self.root / '.deploy/backup-setup-complete').write_text('Commissioned for another-user\n')
        self.assertEqual(self.run_refresh().returncode, 7)
        self.assertFalse(self.commands('install'))

    def test_refresh_retries_failed_reload_even_when_installed_files_match(self):
        self.prepare_refresh()
        self.env['FAIL_RELOAD'] = '1'
        self.assertEqual(self.run_refresh().returncode, 7)
        pending = self.root / '.deploy/backup-refresh-pending'
        self.assertTrue(pending.exists())
        self.assertEqual((self.installed / 'bmh-backup@.timer').read_bytes(),
                         (self.root / 'deploy/systemd/bmh-backup@.timer').read_bytes())
        del self.env['FAIL_RELOAD']
        self.log.unlink()
        self.assertEqual(self.run_refresh().returncode, 0)
        self.assertIn(['daemon-reload'], self.commands('systemctl'))
        self.assertFalse(pending.exists())

    def test_explicit_setup_clears_pending_refresh_after_successful_reload(self):
        self.prepare_refresh()
        pending = self.root / '.deploy/backup-refresh-pending'
        pending.write_text('Backup unit reload pending\n')
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(pending.exists())
        self.assertTrue(any(a.endswith('/backup_health.py') for c in self.commands('python3') for a in c))

    def test_setup_rejects_a_different_service_user_without_replacing_units(self):
        (self.root / '.deploy/backup-setup-complete').write_text('Commissioned for another-user\n')
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('another user', result.stderr)
        self.assertFalse(self.commands('install'))
        self.assertFalse(any(c[0] in ('enable', 'disable', 'start', 'stop') for c in self.commands('systemctl')))

    def test_setup_rejects_a_different_compose_project_before_external_checks(self):
        self.env['COMPOSE_PROJECT_NAME'] = 'another-project'
        result = self.run_setup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('COMPOSE_PROJECT_NAME', result.stderr)
        self.assertFalse(self.commands('aws'))
        self.assertFalse(self.commands('docker'))
        self.assertFalse(self.commands('install'))

    def test_setup_rejects_shell_only_aws_files_unavailable_to_scheduled_units(self):
        for variable in ('AWS_CONFIG_FILE', 'AWS_SHARED_CREDENTIALS_FILE'):
            with self.subTest(variable=variable):
                self.env[variable] = str(self.root / 'shell-only-credentials')
                result = self.run_setup()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('shell-only AWS file overrides', result.stderr)
                self.assertFalse(self.commands('install'))
                del self.env[variable]

    def test_ansible_owns_backup_updates_and_environment_configuration(self):
        deployment = (ROOT / 'scripts/deploy.sh').read_text()
        setup = (ROOT / 'infra/ansible/tasks/backups.yml').read_text()
        self.assertNotIn('refresh_installed_backup_units', deployment)
        self.assertIn('configure_backup_scheduling', setup)
        self.assertIn('refresh_installed_backup_units', (ROOT / 'scripts/lib/backups.sh').read_text())
        self.assertIn("'BMH_BACKUP_CHANGED=1'", setup)
        self.assertIn('register: bmh_backup_configuration', setup)
        self.assertIn('Publish health for an existing backup schedule', setup)
        self.assertNotIn('no_log: true', setup)
        self.assertIn("<<'PYCODE' 2>/dev/null", (ROOT / 'scripts/lib/backups.sh').read_text())
        self.assertNotIn('mv "$temporary" "$settings"', setup)
