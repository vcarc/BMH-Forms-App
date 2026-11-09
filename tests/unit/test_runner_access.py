"""Runner SSH setup with synthetic AWS responses; no network or AWS credentials."""
import base64
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import signal
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('runner_access', ROOT / 'scripts/runner_access.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
AWS_COMMAND = runner.aws


class TestRunnerAccess(unittest.TestCase):
    def setUp(self):
        self.args = runner.arguments(['--instance', 'synthetic-staging', '--environment', 'staging',
                                      '--runner-ip', '203.0.113.10', '--', 'synthetic-command'])
        self.details = dict(instanceName='synthetic-staging', protocol='ssh',
            expiresAt=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
            ipAddress='203.0.113.20', username='ubuntu',
            privateKey='-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic\n-----END OPENSSH PRIVATE KEY-----',
            certKey='synthetic-certificate',
            hostKeys=[dict(algorithm='ssh-ed25519', publicKey=base64.b64encode(b'synthetic-host-key').decode())])
        self.states = []
        def response(region, operation, **kwargs):
            if operation == 'get-instance':
                return {'instance': {'tags': [{'key': 'Project', 'value': 'BMH'}, {'key': 'Environment', 'value': 'staging'}]}}
            if operation == 'get-instance-port-states':
                return {'portStates': self.states}
            if operation == 'get-instance-access-details':
                return {'accessDetails': self.details}
            return {}
        self.response = response
        self.aws = patch.object(runner, 'aws', side_effect=response).start()
        self.addCleanup(patch.stopall)

    def operations(self, name):
        return [call.kwargs for call in self.aws.call_args_list if call.args[1] == name]

    def test_temporary_keys_strict_host_verification_and_exact_ip_cleanup(self):
        with runner.access(self.args) as environment:
            config = Path(environment['BMH_SSH_CONFIG'])
            directory = config.parent
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertIn('StrictHostKeyChecking yes', config.read_text())
            self.assertIn('ControlPersist no', config.read_text())
            # Long silent tasks (the first backup) must survive idle network timeouts.
            self.assertIn('ServerAliveInterval 30', config.read_text())
            self.assertIn('ServerAliveCountMax 10', config.read_text())
            self.assertIn('203.0.113.20 ssh-ed25519', (directory / 'known_hosts').read_text())
            self.assertEqual((directory / 'identity').stat().st_mode & 0o777, 0o600)
            self.assertEqual(environment['ANSIBLE_HOST_KEY_CHECKING'], 'True')
        self.assertFalse(directory.exists())
        self.assertEqual(self.operations('open-instance-public-ports'), self.operations('close-instance-public-ports'))
        self.assertEqual(self.operations('open-instance-public-ports')[0]['port_info'],
                         dict(fromPort=22, toPort=22, protocol='tcp', cidrs=['203.0.113.10/32']))

    def test_existing_access_is_not_modified(self):
        self.states = [dict(state='open', protocol='tcp', fromPort=22, toPort=22, cidrs=['203.0.113.0/24'])]
        with runner.access(self.args): pass
        self.assertFalse(self.operations('open-instance-public-ports'))
        self.assertFalse(self.operations('close-instance-public-ports'))

    def test_https_and_command_failure_still_remove_only_added_access(self):
        self.args.https = True
        for existing_ssh in (False, True):
            with self.subTest(existing_ssh=existing_ssh):
                self.aws.reset_mock()
                self.states = ([dict(state='open', protocol='tcp', fromPort=22,
                                     toPort=22, cidrs=['203.0.113.0/24'])]
                               if existing_ssh else [])
                with self.assertRaisesRegex(RuntimeError, 'synthetic command failed'):
                    with runner.access(self.args):
                        raise RuntimeError('synthetic command failed')
                opened = [c['port_info']['fromPort'] for c in
                          self.operations('open-instance-public-ports')]
                closed = [c['port_info']['fromPort'] for c in
                          self.operations('close-instance-public-ports')]
                self.assertEqual(opened, [443] if existing_ssh else [22, 443])
                self.assertEqual(closed, list(reversed(opened)))

    def test_wrong_environment_is_rejected_before_keys_or_firewall_changes(self):
        self.args.environment = 'prod'
        with self.assertRaises(runner.AccessError):
            with runner.access(self.args): self.fail('Unexpected access')
        self.assertEqual(self.aws.call_count, 1)

    def test_missing_host_keys_and_expired_keys_never_open_ports(self):
        # Missing host keys are retried until the 600 s startup deadline; a fake clock
        # replaces the real sleeps so the test proves the same give-up in no time.
        clock = SimpleNamespace(now=0.0)
        def sleep(seconds): clock.now += seconds
        patch.object(runner, 'time', SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep)).start()
        for field, value in [('hostKeys', []), ('expiresAt', '2000-01-01T00:00:00Z')]:
            with self.subTest(field=field):
                original = self.details[field]
                self.details[field] = value
                with self.assertRaises(runner.AccessError):
                    with runner.access(self.args): self.fail('Unexpected access')
                self.details[field] = original
        self.assertEqual(clock.now, 600)
        self.assertFalse(self.operations('open-instance-public-ports'))

    def test_uncertain_open_is_closed_and_cleanup_failure_is_reported(self):
        def failed_open(region, operation, **kwargs):
            if operation == 'open-instance-public-ports': raise runner.AccessError('timeout')
            return self.response(region, operation, **kwargs)
        self.aws.side_effect = failed_open
        with self.assertRaisesRegex(runner.AccessError, 'timeout'):
            with runner.access(self.args): self.fail('Unexpected access')
        self.assertEqual(len(self.operations('close-instance-public-ports')), 1)
        def failed_close(region, operation, **kwargs):
            if operation == 'close-instance-public-ports': raise runner.AccessError('denied')
            return self.response(region, operation, **kwargs)
        self.aws.side_effect = failed_close
        with self.assertRaisesRegex(runner.AccessError, 'Could not remove runner .* inspect the server firewall'):
            with runner.access(self.args): pass

    def test_timeout_stops_the_child_process_group(self):
        for ignores_term in (False, True):
            with self.subTest(ignores_term=ignores_term):
                process = Mock(pid=12345)
                timeout = subprocess.TimeoutExpired('synthetic-command', 1)
                process.wait.side_effect = ([timeout, timeout, 0] if ignores_term
                                            else [timeout, 0])
                with patch.object(runner.subprocess, 'Popen', return_value=process), patch.object(runner.os, 'killpg') as kill:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        runner.run_command(['synthetic-command'], {}, 1)
                self.assertEqual([item.args for item in kill.call_args_list],
                                 [(12345, signal.SIGTERM), (12345, signal.SIGKILL)]
                                 if ignores_term else [(12345, signal.SIGTERM)])

    def test_arguments_and_cidr_cannot_expand_access(self):
        for value in ['203.0.113.0/24', '0.0.0.0', '127.0.0.1', 'not-an-ip']:
            with self.subTest(value=value), self.assertRaises(runner.AccessError):
                runner.runner_address(value)
        with patch.object(sys, 'stderr'), self.assertRaises(SystemExit):
            runner.arguments(['--instance', 'bad;command', '--environment', 'staging', '--', 'true'])


    def test_aws_error_does_not_expose_response_or_credentials(self):
        with patch.object(runner.subprocess, 'run', return_value=SimpleNamespace(
                returncode=1, stdout='synthetic-private-key', stderr='synthetic-secret')):
            with self.assertRaises(runner.AccessError) as error:
                AWS_COMMAND('us-east-1', 'get-instance-access-details', instance_name='synthetic-staging')
        self.assertNotIn('synthetic-private-key', str(error.exception))
        self.assertNotIn('synthetic-secret', str(error.exception))
