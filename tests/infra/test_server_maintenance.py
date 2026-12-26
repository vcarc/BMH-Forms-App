"""scripts/server-maintenance.sh (health check and alert, run as the deployment user) and scripts/server-update.sh (the weekly update, the one script root runs),
with stub commands: silent when healthy, one alert email when not, reboot only when pending and the lock held until then.

Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class MaintenanceCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='bmh-maintenance-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / 'scripts').mkdir()
        (self.root / '.deploy').mkdir()
        for name in ('server-maintenance.sh', 'lib.sh'):
            shutil.copy(ROOT / 'scripts' / name, self.root / 'scripts')
        # The installed layout puts the scripts of the active release under `current`; here the folder is its own release.
        (self.root / 'current').symlink_to('.')
        (self.root / '.deploy/environment').write_text(
            'BMH_ENVIRONMENT=staging\nBMH_DOMAIN=staging.example.test\nBMH_BACKUP_METRIC_REGION=us-east-1\n'
            'BMH_ALERT_TOPIC_ARN=arn:aws:sns:us-east-1:000000000000:bmh-staging-backup-alerts\n')
        (self.root / 'host.lock').touch()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.calls = self.root / 'calls'
        self.calls.touch()
        stubs = {
            # A container query lists one id of the stack (none when STOPPED is set), except the unhealthy filter, which lists one only when UNHEALTHY is
            # set. With OTHER_PROJECT set, a query that does not name the stack's Compose project also lists another project's container.
            # DOCKER_FAILS_ON: a query whose arguments contain this text fails (Docker could not answer).
            'docker': 'case "$*" in *"${DOCKER_FAILS_ON:-no such text}"*) exit 1 ;; esac\n'
                      'case "$*" in *health=unhealthy*) [ -z "${UNHEALTHY:-}" ] || echo abc ;; *) [ -n "${STOPPED:-}" ] || echo abc ;; esac\n'
                      'case "$*" in *label=com.docker.compose.project=bmh-forms-app*) ;; *) [ -z "${OTHER_PROJECT:-}" ] || echo other ;; esac',
            'curl': 'exit "${CURL_RC:-0}"',
            # The served certificate has CERT_DAYS left; the check asks for its own minimum in seconds: x509 -noout -checkend SECONDS.
            'openssl': 'case "$1" in s_client) ;; x509) [ "$((${CERT_DAYS:-60} * 86400))" -gt "$4" ] ;; esac',
            'sleep': 'echo "sleep $*" >> "$CALLS"',
            'apt-get': 'echo "apt-get $*" >> "$CALLS"; exit "${APT_RC:-0}"',
            'unattended-upgrade': 'echo unattended-upgrade >> "$CALLS"',
            'systemctl': 'echo "systemctl $*" >> "$CALLS"',
            'aws': 'echo "aws $*" >> "$CALLS"',
            # runuser -u USER -- COMMAND...: the stand-in runs COMMAND as the test user.
            'runuser': 'echo "runuser $*" >> "$CALLS"; shift 3; exec "$@"',
        }
        for name, body in stubs.items():
            path = self.bin / name
            path.write_text('#!/bin/sh\n' + body + '\n')
            path.chmod(0o755)

    def environment(self, **extra):
        return dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}', CALLS=str(self.calls), BMH_LOCK_FILE=str(self.root / 'host.lock'),
                    BMH_REBOOT_FLAG=str(self.root / 'reboot-required'), BMH_USER='tester', BMH_ROOT=str(self.root), BMH_REBOOT_WAIT='0', **extra)

    def alerts(self):
        return [line for line in self.calls.read_text().splitlines() if line.startswith('aws sns publish')]


class TestHealthCheck(MaintenanceCase):
    def run_script(self, *arguments, **extra):
        return subprocess.run(['bash', str(self.root / 'scripts/server-maintenance.sh'), *arguments], env=self.environment(**extra),
                              capture_output=True, text=True, timeout=60)

    def test_a_healthy_server_is_silent(self):
        result = self.run_script('check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.alerts(), [])

    def test_a_certificate_whose_renewal_has_just_become_due_is_not_a_problem(self):
        # The shortest lifetime Let's Encrypt has announced is 45 days, renewed when a third of it (15 days) is left.
        result = self.run_script('check', CERT_DAYS='14')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.alerts(), [])

    def test_each_problem_sends_exactly_one_alert_and_fails_the_unit(self):
        # A Docker that cannot list the unhealthy containers is a problem, never "none unhealthy".
        for problem in ({'UNHEALTHY': '1'}, {'DOCKER_FAILS_ON': 'health=unhealthy'}, {'CURL_RC': '22'}, {'CERT_DAYS': '9'}):
            with self.subTest(problem=problem):
                self.calls.write_text('')
                result = self.run_script('check', **problem)
                self.assertEqual(result.returncode, 1)
                alerts = self.alerts()
                self.assertEqual(len(alerts), 1)
                self.assertIn('--topic-arn arn:aws:sns:us-east-1:000000000000:bmh-staging-backup-alerts', alerts[0])
                self.assertIn('--region us-east-1', alerts[0])

    def test_a_docker_that_cannot_list_unhealthy_containers_fails_the_check_for_that_reason(self):
        result = self.run_script('check', DOCKER_FAILS_ON='health=unhealthy')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Problem: the containers could not be listed', result.stdout + result.stderr)
        self.assertEqual(len(self.alerts()), 1)

    def test_containers_of_another_compose_project_are_ignored(self):
        # Its unhealthy container is not this stack's problem, and its running service does not stand in for one that stopped here.
        result = self.run_script('check', OTHER_PROJECT='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.alerts(), [])
        result = self.run_script('check', OTHER_PROJECT='1', STOPPED='1')
        self.assertEqual(result.returncode, 1)
        [alert] = self.alerts()
        self.assertIn('web is not running', alert)

    def test_the_alert_mode_sends_the_subject_and_message_it_is_given(self):
        result = self.run_script('alert', 'certificate renewal failed', 'It did not work.')
        self.assertEqual(result.returncode, 0, result.stderr)
        [alert] = self.alerts()
        self.assertIn('--subject BMH staging: certificate renewal failed', alert)
        self.assertIn('It did not work.', alert)

    def test_an_unknown_mode_is_refused(self):
        self.assertEqual(self.run_script('nothing').returncode, 2)
        self.assertEqual(self.run_script('update').returncode, 2)


class TestWeeklyUpdate(MaintenanceCase):
    def run_update(self, **extra):
        return subprocess.run(['bash', str(ROOT / 'scripts/server-update.sh')], env=self.environment(**extra), capture_output=True, text=True, timeout=60)

    def test_update_installs_updates_checks_and_stays_up_when_no_reboot_is_pending(self):
        result = self.run_update()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertIn('unattended-upgrade', calls)
        self.assertIn('runuser -u tester -- ' + str(self.root / 'current/scripts/server-maintenance.sh') + ' check', calls)
        self.assertNotIn('systemctl reboot', calls)
        self.assertEqual(self.alerts(), [])

    def test_the_release_is_only_ever_run_as_the_deployment_user(self):
        self.run_update(APT_RC='100', CURL_RC='22')
        for line in self.calls.read_text().splitlines():
            if 'server-maintenance.sh' in line and not line.startswith('runuser'):
                self.fail('root ran the release directly: ' + line)

    def test_update_reboots_only_when_a_reboot_is_pending_and_waits_for_it_with_the_lock_held(self):
        (self.root / 'reboot-required').touch()
        result = self.run_update()
        calls = self.calls.read_text()
        self.assertIn('systemctl reboot', calls)
        # After asking for the reboot the script only waits (the lock stays held); the stand-in reboot never comes, so it reports that.
        self.assertLess(calls.index('systemctl reboot'), calls.index('sleep 0'))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.alerts()), 1)
        self.assertIn('weekly reboot did not happen', self.alerts()[0])

    def test_a_failed_update_sends_one_alert_still_runs_the_check_and_does_not_reboot(self):
        (self.root / 'reboot-required').touch()
        result = self.run_update(APT_RC='100')
        self.assertEqual(result.returncode, 100)
        self.assertEqual(len(self.alerts()), 1)
        self.assertIn('weekly update failed', self.alerts()[0])
        self.assertIn('server-maintenance.sh check', self.calls.read_text())
        self.assertNotIn('systemctl reboot', self.calls.read_text())

    def test_a_failed_update_does_not_hide_an_unhealthy_site(self):
        result = self.run_update(APT_RC='100', CURL_RC='22')
        self.assertEqual(result.returncode, 100)
        subjects = self.alerts()
        self.assertEqual(len(subjects), 2)
        self.assertTrue(any('weekly update failed' in alert for alert in subjects))
        self.assertTrue(any('health check failed' in alert for alert in subjects))

    def test_update_waits_for_a_running_deploy_and_gives_up_with_one_alert(self):
        # Hold the lock for the whole run; the script's 30-minute wait is shortened by a stub flock.
        (self.bin / 'flock').write_text('#!/bin/sh\nexit 1\n')
        (self.bin / 'flock').chmod(0o755)
        result = self.run_update()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('waiting up to 30 minutes', result.stdout)
        self.assertEqual(len(self.alerts()), 1)
        self.assertNotIn('apt-get', self.calls.read_text())

    def test_the_script_root_runs_sources_nothing_from_the_release_folders(self):
        text = (ROOT / 'scripts/server-update.sh').read_text()
        code = [line for line in text.splitlines() if not line.lstrip().startswith('#')]
        self.assertFalse([line for line in code if line.lstrip().startswith(('. ', 'source '))])
        self.assertFalse([line for line in code if 'lib.sh' in line])


if __name__ == '__main__':
    unittest.main()
