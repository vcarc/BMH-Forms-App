"""Health decisions and CloudWatch publishing; no live AWS or application imports."""
import configparser
from datetime import datetime, timedelta, timezone
import math
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    import backup_health as health
finally:
    sys.path.pop(0)


class TestBackupHealth(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='bmh-health-test-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.args = health.arguments(['--state-dir', str(self.directory)])
        self.now = datetime(2030, 1, 2, 12, tzinfo=timezone.utc)
        self.success = dict(kind='daily', bucket='synthetic-backups',
            manifest_key='mysql/daily/20300102T120000Z-' + 'a' * 32 + '.json',
            completed_at=self.now.isoformat())
        self.path = self.directory / 'backup-status/daily-success.json'
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(self.success))
        self.run = patch.object(health, 'checked_run', side_effect=lambda command, *a: 'inactive' if command[0] == 'systemctl' else '').start()
        self.addCleanup(patch.stopall)

    def test_health_is_fresh_success_with_no_terminal_failure(self):
        for state in ('inactive', 'active', 'activating'):
            with self.subTest(state=state):
                self.assertEqual(health.evaluate(self.success, state, self.now, 30), 'healthy')
        self.assertEqual(health.evaluate(self.success, 'failed', self.now, 30), 'failed')
        self.assertEqual(health.evaluate(None, 'inactive', self.now, 30), 'missing')
        self.success['completed_at'] = (self.now - timedelta(hours=30)).isoformat()
        self.assertEqual(health.evaluate(self.success, 'inactive', self.now, 30), 'healthy')
        self.assertEqual(health.evaluate(self.success, 'inactive',
                                        self.now + timedelta(microseconds=1), 30), 'overdue')

    def test_invalid_or_future_records_never_report_healthy(self):
        cases = [[], {}, dict(self.success, kind='manual'), dict(self.success, bucket=''),
                 dict(self.success, manifest_key='invalid'),
                 dict(self.success, completed_at='2030-01-02T12:00:00'),
                 dict(self.success, completed_at=(self.now + timedelta(minutes=6)).isoformat())]
        for value in cases:
            with self.subTest(value=value):
                self.assertEqual(health.evaluate(value, 'inactive', self.now, 30), 'invalid')

    def test_metrics_have_stable_dimensions_and_explicit_cloudwatch_region(self):
        with patch.dict(os.environ, dict(AWS_REGION='sa-east-1', AWS_DEFAULT_REGION='sa-east-1',
                AWS_ACCESS_KEY_ID='synthetic-id', AWS_SECRET_ACCESS_KEY='synthetic-secret',
                AWS_SESSION_TOKEN='synthetic-token', AWS_SECURITY_TOKEN='synthetic-token')):
            result = health.check(self.args, self.now)
        self.assertEqual(result, {'status': 'healthy', 'metrics_published': True})
        command, label, timeout, environment = self.run.call_args.args
        self.assertEqual(command[command.index('--region') + 1], 'us-east-1')
        self.assertEqual(command[command.index('--profile') + 1], 'bmh-app-prod')
        self.assertEqual(command[command.index('--namespace') + 1], 'BMH/Backups')
        data = json.loads(command[command.index('--metric-data') + 1])
        self.assertEqual({v['MetricName']: v['Value'] for v in data}, {'BackupHealthy': 1, 'Heartbeat': 1})
        for item in data:
            self.assertEqual(item['Dimensions'], [
                {'Name': 'Environment', 'Value': 'prod'},
                {'Name': 'Server', 'Value': 'bmh-forms-app'}])
            self.assertEqual(item['StorageResolution'], 60)
            self.assertEqual(item['Timestamp'], self.now.isoformat())
        for name in ('AWS_REGION', 'AWS_DEFAULT_REGION', 'AWS_ACCESS_KEY_ID',
                     'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_SECURITY_TOKEN'):
            self.assertNotIn(name, environment)
        self.assertEqual(environment['AWS_MAX_ATTEMPTS'], '3')
        self.assertEqual(timeout, 60)
        self.assertFalse(any('ssm' in call.args[0] for call in self.run.call_args_list))

    def test_terminal_failure_then_new_success_recovers_without_notification_state(self):
        self.run.side_effect = lambda command, *a: 'failed' if command[0] == 'systemctl' else ''
        self.assertEqual(health.check(self.args, self.now)['status'], 'failed')
        data = json.loads(self.run.call_args.args[0][self.run.call_args.args[0].index('--metric-data') + 1])
        self.assertEqual(data[0]['Value'], 0)
        self.run.side_effect = lambda command, *a: 'inactive' if command[0] == 'systemctl' else ''
        self.assertEqual(health.check(self.args, self.now)['status'], 'healthy')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_missing_unreadable_oversize_or_symlink_records_publish_unhealthy(self):
        self.path.unlink()
        self.assertEqual(health.check(self.args, self.now)['status'], 'missing')
        for content in ('invalid-json', 'x' * 16385):
            self.path.write_text(content)
            self.assertEqual(health.check(self.args, self.now)['status'], 'invalid')
        self.path.unlink()
        target = self.directory / 'reference'
        target.write_text(json.dumps(self.success))
        self.path.symlink_to(target)
        self.assertEqual(health.check(self.args, self.now)['status'], 'invalid')
        self.assertEqual(json.loads(target.read_text()), self.success)

    def test_monitoring_or_publication_errors_never_report_success(self):
        for failure in ('query', 'publish', 'invalid-state'):
            with self.subTest(failure=failure):
                self.run.reset_mock()
                def command(args, *unused):
                    if args[0] == 'systemctl':
                        if failure == 'query': raise health.BackupError('State unavailable')
                        return 'unknown' if failure == 'invalid-state' else 'inactive'
                    raise health.BackupError('Publication unavailable')
                self.run.side_effect = command
                with self.assertRaises(health.BackupError):
                    health.check(self.args, self.now)
                if failure != 'publish':
                    self.assertEqual(self.run.call_count, 1)

    def test_cli_returns_nonzero_for_publication_failure(self):
        def command(args, *unused):
            if args[0] == 'systemctl':
                return 'inactive'
            raise health.BackupError('Publication unavailable')

        self.run.side_effect = command
        with patch.object(sys, 'stderr'), patch.object(sys, 'stdout') as output:
            self.assertEqual(health.main(['--state-dir', str(self.directory)]), 1)
            output.write.assert_not_called()
        self.assertEqual(self.run.call_count, 2)
        self.assertIn('put-metric-data', self.run.call_args.args[0])

    def test_success_hook_publishes_health_without_retrying_backup_on_metric_failure(self):
        unit = configparser.ConfigParser(interpolation=None, strict=False)
        unit.read(ROOT / 'deploy/systemd/bmh-backup@.service')
        hook = unit['Service']['ExecStartPost']
        # systemd's '-' prefix ignores metric failure after a successful backup.
        self.assertTrue(hook.startswith('-'))
        command = shlex.split(hook[1:])
        self.assertEqual(command[:2], ['/usr/bin/python3',
            '/opt/bmh-forms-app/scripts/backup_health.py'])
        args = health.arguments(command[2:] + ['--state-dir', str(self.directory)])
        self.run.side_effect = lambda command, *a: 'activating' if command[0] == 'systemctl' else ''
        self.assertEqual(health.check(args, self.now)['status'], 'healthy')
        data = json.loads(self.run.call_args.args[0][self.run.call_args.args[0].index('--metric-data') + 1])
        self.assertEqual({item['MetricName']: item['Value'] for item in data},
                         {'BackupHealthy': 1, 'Heartbeat': 1})
        self.run.side_effect = health.BackupError('Publication unavailable')
        with self.assertRaises(health.BackupError):
            health.check(args, self.now)
        self.assertEqual(unit['Unit']['OnFailure'], 'bmh-backup-alert@%i.service')

    def test_invalid_arguments_and_removed_email_options_are_rejected(self):
        for argv in (['--region', 'invalid'], ['--max-age-hours', 'nan'],
                     ['--max-age-hours', '0'], ['--profile', ' '], ['--test-email'], ['--failed']):
            with self.subTest(argv=argv), patch.object(sys, 'stderr'), self.assertRaises(SystemExit):
                health.arguments(argv)

    def test_staging_metrics_and_profile_are_isolated_and_old_prod_records_are_invalid(self):
        (self.directory / 'environment').write_text(
            'BMH_ENVIRONMENT=staging\nBMH_BACKUP_SERVER=synthetic-staging\n'
            'BMH_BACKUP_METRIC_REGION=us-east-1\n')
        args = health.arguments(['--state-dir', str(self.directory)])
        self.assertEqual(args.profile, 'bmh-app-staging')
        self.assertEqual(health.check(args, self.now)['status'], 'invalid')
        self.success['environment'] = 'staging'
        self.path.write_text(json.dumps(self.success))
        self.assertEqual(health.check(args, self.now)['status'], 'healthy')
        command = self.run.call_args.args[0]
        self.assertEqual(command[command.index('--profile') + 1], 'bmh-app-staging')
        metrics = json.loads(command[command.index('--metric-data') + 1])
        for metric in metrics:
            self.assertEqual(metric['Dimensions'], [
                {'Name': 'Environment', 'Value': 'staging'},
                {'Name': 'Server', 'Value': 'synthetic-staging'}])

    def test_staging_profile_mismatch_is_rejected_before_publication(self):
        with patch.dict(os.environ, {'BMH_ENVIRONMENT': 'staging'}, clear=True), \
             patch.object(sys, 'stderr'), self.assertRaises(SystemExit):
            health.arguments(['--profile', 'bmh-app-prod', '--state-dir', str(self.directory)])
        self.run.assert_not_called()


class TestBackupMonitorSchedule(unittest.TestCase):
    def test_start_limit_allows_calendar_boot_and_retry_activations(self):
        service = configparser.ConfigParser(interpolation=None, strict=False)
        timer = configparser.ConfigParser(interpolation=None, strict=False)
        service.read(ROOT / 'deploy/systemd/bmh-backup-monitor@.service')
        timer.read(ROOT / 'deploy/systemd/bmh-backup-monitor@.timer')

        def seconds(value):
            # Only the duration notation used by these units; reject unexpected formats.
            match = re.fullmatch(r'(\d+)(s|min|h)', value)
            self.assertIsNotNone(match, f'Unsupported unit duration: {value}')
            return int(match[1]) * {'s': 1, 'min': 60, 'h': 3600}[match[2]]

        self.assertEqual(timer['Timer']['OnCalendar'], '*-*-* *:00:00 UTC')
        period = 3600
        window = seconds(service['Unit']['StartLimitIntervalSec'])
        retry = seconds(service['Service']['RestartSec'])
        # Allow all scheduled starts plus retry and boot headroom in one window.
        required = math.ceil(window / period) + math.ceil(window / retry)
        required += int('OnBootSec' in timer['Timer'])
        self.assertGreaterEqual(int(service['Unit']['StartLimitBurst']), required,
            'The monitor start limit would suppress scheduled health publication')
