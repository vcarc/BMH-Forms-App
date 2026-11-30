"""scripts/server-maintenance.sh with stub commands: silent when healthy, one alert email when not, reboot only when pending.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestServerCare(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='bmh-maintenance-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / 'scripts').mkdir()
        (self.root / '.deploy').mkdir()
        shutil.copy(ROOT / 'scripts/server-maintenance.sh', self.root / 'scripts')
        (self.root / '.deploy/environment').write_text(
            'BMH_ENVIRONMENT=staging\nBMH_DOMAIN=staging.example.test\nBMH_BACKUP_METRIC_REGION=us-east-1\n'
            'BMH_ALERT_TOPIC_ARN=arn:aws:sns:us-east-1:000000000000:bmh-staging-backup-alerts\n')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.calls = self.root / 'calls'
        self.calls.touch()
        stubs = {
            # A container query lists one id, except the unhealthy filter, which lists one only when UNHEALTHY is set.
            'docker': 'case "$*" in *health=unhealthy*) [ -z "${UNHEALTHY:-}" ] || echo abc ;; *) echo abc ;; esac',
            'curl': 'exit "${CURL_RC:-0}"',
            'openssl': 'case "$1" in s_client) ;; x509) exit "${CERT_RC:-0}" ;; esac',
            'sleep': 'true',
            'apt-get': 'echo "apt-get $*" >> "$CALLS"; exit "${APT_RC:-0}"',
            'unattended-upgrade': 'echo unattended-upgrade >> "$CALLS"',
            'systemctl': 'echo "systemctl $*" >> "$CALLS"',
            'aws': 'echo "aws $*" >> "$CALLS"',
        }
        for name, body in stubs.items():
            path = self.bin / name
            path.write_text('#!/bin/sh\n' + body + '\n')
            path.chmod(0o755)

    def run_script(self, mode, **extra):
        env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}', CALLS=str(self.calls),
                   BMH_REBOOT_FLAG=str(self.root / 'reboot-required'), **extra)
        return subprocess.run(['bash', str(self.root / 'scripts/server-maintenance.sh'), mode], env=env,
                              capture_output=True, text=True, timeout=60)

    def alerts(self):
        return [line for line in self.calls.read_text().splitlines() if line.startswith('aws sns publish')]

    def test_a_healthy_server_is_silent(self):
        result = self.run_script('check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.alerts(), [])

    def test_each_problem_sends_exactly_one_alert_and_fails_the_unit(self):
        for problem in ({'UNHEALTHY': '1'}, {'CURL_RC': '22'}, {'CERT_RC': '1'}):
            with self.subTest(problem=problem):
                self.calls.write_text('')
                result = self.run_script('check', **problem)
                self.assertEqual(result.returncode, 1)
                alerts = self.alerts()
                self.assertEqual(len(alerts), 1)
                self.assertIn('--topic-arn arn:aws:sns:us-east-1:000000000000:bmh-staging-backup-alerts', alerts[0])
                self.assertIn('--region us-east-1', alerts[0])

    def test_update_installs_updates_and_stays_up_when_no_reboot_is_pending(self):
        result = self.run_script('update')
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertNotIn('docker', calls)
        self.assertIn('unattended-upgrade', calls)
        self.assertNotIn('systemctl reboot', calls)
        self.assertEqual(self.alerts(), [])

    def test_update_reboots_only_when_a_reboot_is_pending(self):
        (self.root / 'reboot-required').touch()
        result = self.run_script('update')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('systemctl reboot', self.calls.read_text())
        self.assertEqual(self.alerts(), [])

    def test_a_failed_update_sends_one_alert_and_does_not_reboot(self):
        (self.root / 'reboot-required').touch()
        result = self.run_script('update', APT_RC='100')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.alerts()), 1)
        self.assertNotIn('systemctl reboot', self.calls.read_text())

    def test_a_failed_update_still_runs_the_health_check(self):
        result = self.run_script('update', APT_RC='100', CURL_RC='22')
        self.assertEqual(result.returncode, 100)
        subjects = [alert for alert in self.alerts()]
        self.assertEqual(len(subjects), 2)
        self.assertTrue(any('weekly update failed' in alert for alert in subjects))
        self.assertTrue(any('health check failed' in alert for alert in subjects))

    def test_update_waits_for_a_running_deploy_and_gives_up_with_one_alert(self):
        # Hold the lock for the whole run; the script's 30-minute wait is shortened by a stub flock.
        (self.bin / 'flock').write_text('#!/bin/sh\nexit 1\n')
        (self.bin / 'flock').chmod(0o755)
        result = self.run_script('update')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('waiting up to 30 minutes', result.stdout)
        self.assertEqual(len(self.alerts()), 1)
        self.assertNotIn('apt-get', self.calls.read_text())

    def test_an_unknown_mode_is_refused(self):
        self.assertEqual(self.run_script('nothing').returncode, 2)


if __name__ == '__main__':
    unittest.main()
