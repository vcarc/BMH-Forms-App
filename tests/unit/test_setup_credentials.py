"""Credential commissioning with synthetic IAM/SSM responses; no AWS calls."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

spec = importlib.util.spec_from_file_location('setup_credentials', Path(__file__).resolve().parents[2] / 'scripts/setup_credentials.py')
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class Missing(Exception):
    response = {'Error': {'Code': 'ParameterNotFound'}}


class TestCredentialSetup(unittest.TestCase):
    def setUp(self):
        self.ssm = Mock()
        self.ssm.get_parameter.side_effect = Missing()
        self.iam = Mock()
        self.iam.list_access_keys.return_value = {'AccessKeyMetadata': []}
        self.iam.create_access_key.return_value = {'AccessKey': {'AccessKeyId': 'synthetic-id', 'SecretAccessKey': 'synthetic-secret'}}

    def pair(self, environment='staging'):
        return setup.key_pair(self.iam, self.ssm, 'synthetic-user', '/bmh/' + environment, environment)

    def test_create_pair_without_overwriting_and_encrypt_secret(self):
        self.assertEqual(self.pair(), ['synthetic-id', 'synthetic-secret'])
        calls = self.ssm.put_parameter.call_args_list
        self.assertFalse(calls[0].kwargs['Overwrite'])
        self.assertEqual(calls[1].kwargs['Type'], 'SecureString')
        self.assertEqual(calls[1].kwargs['KeyId'], 'alias/aws/ssm')

    def test_existing_active_pair_is_preserved(self):
        self.ssm.get_parameter.side_effect = [
            {'Parameter': {'Type': 'String', 'Value': 'synthetic-id'}},
            {'Parameter': {'Type': 'SecureString', 'Value': 'synthetic-secret'}}]
        self.iam.list_access_keys.return_value = {'AccessKeyMetadata': [{'AccessKeyId': 'synthetic-id', 'Status': 'Active'}]}
        self.pair()
        self.iam.create_access_key.assert_not_called()
        self.ssm.put_parameter.assert_not_called()

    def test_partial_pair_is_refused(self):
        self.ssm.get_parameter.side_effect = [{'Parameter': {'Type': 'String', 'Value': 'synthetic-id'}}, Missing()]
        with self.assertRaises(setup.SetupError): self.pair()
        self.iam.create_access_key.assert_not_called()

    def test_production_and_orphan_keys_are_never_replaced(self):
        with self.assertRaises(setup.SetupError): self.pair('prod')
        self.iam.list_access_keys.return_value = {'AccessKeyMetadata': [{'AccessKeyId': 'orphan', 'Status': 'Active'}]}
        with self.assertRaises(setup.SetupError): self.pair()
        self.iam.create_access_key.assert_not_called()

    def test_second_write_failure_removes_only_owned_parameter_and_key(self):
        self.ssm.put_parameter.side_effect = [None, RuntimeError('synthetic failure')]
        with self.assertRaises(setup.SetupError): self.pair()
        self.ssm.delete_parameter.assert_called_once_with(Name='/bmh/staging/aws-access-key')
        self.iam.delete_access_key.assert_called_once_with(UserName='synthetic-user', AccessKeyId='synthetic-id')

    def test_aws_read_error_is_not_treated_as_missing(self):
        self.ssm.get_parameter.side_effect = RuntimeError('private response')
        with self.assertRaisesRegex(setup.SetupError, 'Unable to read'): self.pair()
        self.iam.create_access_key.assert_not_called()

    def test_missing_external_values_prevents_any_creation(self):
        with self.assertRaisesRegex(setup.SetupError, 'external'):
            setup.commission(self.iam, self.ssm, 'staging', {}, 'host', 'backup')
        self.iam.create_access_key.assert_not_called()
        self.ssm.put_parameter.assert_not_called()

    PLANNED = {'domain': 'staging.example.test', 'db-user': 'synthetic-user'}
    HAND_MADE = ['mail-server', 'mail-sender', 'mail-username', 'mail-password', 'recaptcha-site-key', 'recaptcha-secret-key']

    def listing(self, existing):
        """ssm.describe_parameters answering like AWS does for a name filter: the existing path -> type pairs asked for."""
        def describe(**request):
            wanted = request['ParameterFilters'][0]['Values']
            return {'Parameters': [{'Name': path, 'Type': kind} for path, kind in existing.items() if path in wanted]}
        self.ssm.describe_parameters.side_effect = describe

    def hand_made(self, environment='staging'):
        return {f'/bmh/{environment}/{name}': setup.PARAMETER_KINDS[name] for name in self.HAND_MADE}

    def test_preflight_lists_only_hand_made_parameters_and_never_reads_a_value(self):
        self.listing(self.hand_made())
        setup.check_external_parameters(self.ssm, 'staging', self.PLANNED)
        asked = self.ssm.describe_parameters.call_args.kwargs['ParameterFilters'][0]['Values']
        self.assertEqual(set(asked), set(self.hand_made()))  # not the generated secrets, not what Terraform plans
        self.ssm.get_parameter.assert_not_called()
        self.ssm.put_parameter.assert_not_called()
        self.iam.create_access_key.assert_not_called()

    def test_preflight_reports_everything_missing_in_one_message(self):
        self.listing({})
        with self.assertRaises(setup.SetupError) as caught:
            setup.check_external_parameters(self.ssm, 'staging', self.PLANNED)
        message = str(caught.exception)
        for path, kind in self.hand_made().items():
            self.assertIn(f'{path} ({kind})', message)
        self.assertIn('infra/README.md, section 3', message)
        self.assertNotIn('stdin', message)
        self.assertNotIn('/bmh/staging/db-password', message)  # generated, never hand-made
        self.assertNotIn('alert-recipient', message)  # only required when backup monitoring is on
        self.ssm.put_parameter.assert_not_called()

    def test_the_alert_recipient_is_one_more_entry_in_the_same_list_when_monitoring_is_on(self):
        self.listing(self.hand_made())
        setup.check_external_parameters(self.ssm, 'staging', self.PLANNED)  # monitoring off: not asked for
        with self.assertRaises(setup.SetupError) as caught:
            setup.check_external_parameters(self.ssm, 'staging', self.PLANNED, monitoring=True)
        self.assertEqual(str(caught.exception).count('Create the missing'), 1)
        self.assertIn('/bmh/backup/staging/alert-recipient (String)', str(caught.exception))
        self.listing({**self.hand_made(), '/bmh/backup/staging/alert-recipient': 'String'})
        setup.check_external_parameters(self.ssm, 'staging', self.PLANNED, monitoring=True)

    def test_preflight_reports_wrong_types_together_with_missing_ones(self):
        existing = self.hand_made()
        existing['/bmh/staging/mail-password'] = 'String'
        del existing['/bmh/staging/mail-server']
        self.listing(existing)
        with self.assertRaises(setup.SetupError) as caught:
            setup.check_external_parameters(self.ssm, 'staging', self.PLANNED)
        message = str(caught.exception)
        self.assertIn('/bmh/staging/mail-server (String)', message)
        self.assertIn('/bmh/staging/mail-password (is String, must be SecureString)', message)

    def test_preflight_follows_pages_and_reports_access_errors(self):
        pages = iter([
            {'Parameters': [{'Name': path, 'Type': kind} for path, kind in list(self.hand_made().items())[:3]], 'NextToken': 'more'},
            {'Parameters': [{'Name': path, 'Type': kind} for path, kind in list(self.hand_made().items())[3:]]}])
        self.ssm.describe_parameters.side_effect = lambda **request: next(pages)
        setup.check_external_parameters(self.ssm, 'staging', self.PLANNED)
        self.ssm.describe_parameters.side_effect = RuntimeError('private response')
        with self.assertRaisesRegex(setup.SetupError, 'Unable to list Parameter Store') as caught:
            setup.check_external_parameters(self.ssm, 'staging', self.PLANNED)
        self.assertNotIn('private response', str(caught.exception))

    def test_configure_uses_the_same_message_and_never_mentions_stdin(self):
        with self.assertRaises(setup.SetupError) as caught:
            setup.commission(self.iam, self.ssm, 'staging', {}, 'host')
        message = str(caught.exception)
        self.assertIn('/bmh/staging/mail-password (SecureString)', message)
        self.assertIn('/bmh/staging/mail-server (String)', message)
        self.assertIn('infra/README.md, section 3', message)
        self.assertNotIn('stdin', message)
        self.iam.create_access_key.assert_not_called()

    def test_preflight_refuses_planned_secrets_instead_of_bypassing_checks(self):
        with self.assertRaises(setup.SetupError):
            setup.check_external_parameters(self.ssm, 'staging', {'mail-password': 'private-value'})
        self.ssm.describe_parameters.assert_not_called()

    def test_preflight_cli_checks_account_and_does_not_require_ssh_or_stdin(self):
        import sys
        session = Mock()
        sts = Mock()
        sts.get_caller_identity.return_value = {'Account': '000000000000'}
        session.client.side_effect = lambda service, **kwargs: {'sts': sts, 'ssm': self.ssm}[service]
        argv = ['setup_credentials.py', '--check-only', '--environment', 'staging',
                '--ssm-region', 'eu-west-1', '--account-id', '000000000000']
        with patch.object(sys, 'argv', argv), patch.dict('os.environ', {}, clear=True), \
             patch('boto3.Session', return_value=session), \
             patch.object(setup, 'check_external_parameters') as check, \
             patch.object(setup, 'deliver') as deliver, patch.object(sys, 'stdin') as stdin:
            self.assertEqual(setup.main(), 0)
            check.assert_called_once_with(self.ssm, 'staging', {}, False)
            stdin.read.assert_not_called()
            deliver.assert_not_called()
        self.assertEqual({call.args[0] for call in session.client.call_args_list}, {'sts', 'ssm'})

    def test_preflight_cli_reads_planned_values_and_monitoring_from_the_configuration(self):
        import sys, tempfile
        session = Mock()
        sts = Mock()
        sts.get_caller_identity.return_value = {'Account': '000000000000'}
        session.client.side_effect = lambda service, **kwargs: {'sts': sts, 'ssm': self.ssm}[service]
        with tempfile.TemporaryDirectory() as directory:
            configuration = Path(directory) / 'terraform.tfvars.json'
            configuration.write_text(json.dumps({'aws_account_id': '000000000000', 'ssm_region': 'eu-west-1',
                                                 'enable_backup_monitoring': True, 'app_parameters': self.PLANNED}))
            argv = ['setup_credentials.py', '--check-only', '--environment', 'staging', '--ssm-region', 'eu-west-1',
                    '--account-id', '000000000000', '--configuration', str(configuration)]
            with patch.object(sys, 'argv', argv), patch.dict('os.environ', {}, clear=True), \
                 patch('boto3.Session', return_value=session), patch.object(setup, 'check_external_parameters') as check:
                self.assertEqual(setup.main(), 0)
                check.assert_called_once_with(self.ssm, 'staging', self.PLANNED, True)

    def test_delivery_requires_matching_environment(self):
        with patch.dict('os.environ', {'BMH_SSH_CONFIG': '/synthetic/config', 'BMH_SSH_HOST': 'bmh-target', 'BMH_SSH_ENVIRONMENT': 'prod'}):
            with self.assertRaises(setup.SetupError): setup.deliver(['id', 'secret'], 'staging')

    def test_delivery_uses_stdin_not_arguments_and_suppresses_output(self):
        with patch.dict('os.environ', {'BMH_SSH_CONFIG': '/synthetic/config', 'BMH_SSH_HOST': 'bmh-target', 'BMH_SSH_ENVIRONMENT': 'staging'}), patch.object(setup.subprocess, 'run', return_value=Mock(returncode=0)) as run:
            setup.deliver(['synthetic-id', 'synthetic-secret'], 'staging')
        self.assertNotIn('synthetic-secret', str(run.call_args.args))
        self.assertEqual(json.loads(run.call_args.kwargs['input'])['secret'], 'synthetic-secret')
        self.assertTrue(run.call_args.kwargs['capture_output'])

    def test_remote_install_is_atomic_private_and_preserves_other_profiles(self):
        import os
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / '.aws').mkdir()
            path = home / '.aws/credentials'
            path.write_text('[operator]\naws_access_key_id = unrelated\n')
            result = subprocess.run([sys.executable, '-c', setup.INSTALL],
                input=json.dumps(dict(profile='bmh-app-staging', access='synthetic-id', secret='synthetic-secret')),
                text=True, capture_output=True, env=dict(os.environ, HOME=folder))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual((home / '.aws').stat().st_mode & 0o777, 0o700)
            self.assertIn('[operator]', path.read_text())
            self.assertIn('[bmh-app-staging]', path.read_text())

    def test_complete_setup_and_rerun_preserve_all_values(self):
        store = {}
        pairs = {user: [f'synthetic-{user}-id', f'synthetic-{user}-secret']
                 for user in ('host', 'backup')}
        active_keys = {}
        def create_key(*, UserName):
            access, secret = pairs[UserName]
            active_keys[UserName] = [{'AccessKeyId': access, 'Status': 'Active'}]
            return {'AccessKey': {'AccessKeyId': access, 'SecretAccessKey': secret}}
        self.iam.create_access_key.side_effect = create_key
        self.iam.list_access_keys.side_effect = lambda *, UserName: {
            'AccessKeyMetadata': active_keys.get(UserName, [])}
        def get(**kwargs):
            if kwargs['Name'] not in store: raise Missing()
            return {'Parameter': store[kwargs['Name']]}
        def put(**kwargs):
            self.assertNotIn(kwargs['Name'], store)
            store[kwargs['Name']] = dict(Value=kwargs['Value'], Type=kwargs['Type'])
        self.ssm.get_parameter.side_effect = get
        self.ssm.put_parameter.side_effect = put
        for name, value in [('bucket', 'synthetic-bucket'), ('region', 'us-east-1')]:
            store['/bmh/backup/staging/' + name] = dict(Value=value, Type='String')
        external = {name: 'synthetic-' + name for name in ['domain', 'db-user', 'mail-server', 'mail-sender', 'mail-username', 'mail-password', 'recaptcha-site-key', 'recaptcha-secret-key']}
        with patch.object(setup, 'deliver') as deliver:
            setup.commission(self.iam, self.ssm, 'staging', external, 'host', 'backup')
            before = {name: value.copy() for name, value in store.items()}
            setup.commission(self.iam, self.ssm, 'staging', {}, 'host', 'backup')
            self.assertEqual(store, before)
            self.assertEqual(self.iam.create_access_key.call_count, 2)
            self.assertEqual(deliver.call_args_list, [
                call(pairs['host'], 'staging'), call(pairs['host'], 'staging')])
        for prefix, user in [('/bmh/staging', 'host'), ('/bmh/backup/staging', 'backup')]:
            self.assertEqual(store[prefix + '/aws-access-key']['Value'], pairs[user][0])
            self.assertEqual(store[prefix + '/aws-secret-key']['Value'], pairs[user][1])

    def test_backups_disabled_never_reads_backup_parameters_or_creates_backup_keys(self):
        external = {name: 'synthetic-' + name for name in [
            'domain', 'db-user', 'mail-server', 'mail-sender', 'mail-username',
            'mail-password', 'recaptcha-site-key', 'recaptcha-secret-key']}
        with patch.object(setup, 'deliver') as deliver:
            setup.commission(self.iam, self.ssm, 'staging', external, 'host')
        self.iam.create_access_key.assert_called_once_with(UserName='host')
        self.assertTrue(all('/bmh/backup/' not in call.kwargs['Name']
                            for call in self.ssm.get_parameter.call_args_list))
        self.assertTrue(all('/bmh/backup/' not in call.kwargs['Name']
                            for call in self.ssm.put_parameter.call_args_list))
        deliver.assert_called_once_with(['synthetic-id', 'synthetic-secret'], 'staging')

    def test_enabled_backups_require_complete_metadata_before_creating_keys(self):
        external = {name: 'synthetic-' + name for name in [
            'domain', 'db-user', 'mail-server', 'mail-sender', 'mail-username',
            'mail-password', 'recaptcha-site-key', 'recaptcha-secret-key']}
        for missing in ['bucket', 'region']:
            with self.subTest(missing=missing):
                def get(**kwargs):
                    name = kwargs['Name']
                    if name.startswith('/bmh/backup/') and not name.endswith('/' + missing):
                        return {'Parameter': {'Type': 'String', 'Value': 'synthetic-metadata'}}
                    raise Missing()
                self.ssm.get_parameter.side_effect = get
                with self.assertRaisesRegex(setup.SetupError, '/bmh/backup/staging/bucket or /bmh/backup/staging/region: apply Terraform with backups enabled'):
                    setup.commission(self.iam, self.ssm, 'staging', external, 'host', 'backup')
                self.iam.create_access_key.assert_not_called()
                self.ssm.put_parameter.assert_not_called()

    def test_inactive_key_or_wrong_parameter_type_is_refused(self):
        self.ssm.get_parameter.side_effect = [
            {'Parameter': {'Type': 'String', 'Value': 'synthetic-id'}},
            {'Parameter': {'Type': 'SecureString', 'Value': 'synthetic-secret'}}]
        self.iam.list_access_keys.return_value = {'AccessKeyMetadata': [{'AccessKeyId': 'synthetic-id', 'Status': 'Inactive'}]}
        with self.assertRaises(setup.SetupError): self.pair()
        self.ssm.get_parameter.side_effect = None
        self.ssm.get_parameter.return_value = {'Parameter': {'Type': 'String', 'Value': 'synthetic-secret'}}
        with self.assertRaises(setup.SetupError): setup.read_parameter(self.ssm, '/synthetic', 'SecureString')
        self.iam.create_access_key.assert_not_called()

    def test_cleanup_failure_requires_explicit_recovery(self):
        self.ssm.put_parameter.side_effect = [None, RuntimeError('synthetic')]
        self.iam.delete_access_key.side_effect = RuntimeError('private response')
        with self.assertRaisesRegex(setup.SetupError, 'inspect partial'):
            self.pair()

    def environment(self, backups=False, monitoring=False, drop=(), retype=None, blank=()):
        """Fake SSM holding every parameter the gate needs; drop, retype and blank break individual ones."""
        listed = {path: kind for path, kind, _ in setup.required_all('staging', backups, monitoring)}
        listed.update(retype or {})
        for path in drop:
            del listed[path]
        values = {path: ('' if path in blank else 'private-value-' + path[-8:]) for path in listed}
        self.listing(listed)
        self.ssm.get_parameter.side_effect = lambda Name, WithDecryption: {'Parameter': {'Name': Name, 'Type': listed[Name], 'Value': values[Name]}}

    def gate(self, backups=False, monitoring=False):
        setup.check_environment_parameters(self.ssm, 'staging', 'sa-east-1', backups, monitoring)

    def test_gate_asks_for_every_application_parameter_and_the_key_pair(self):
        names = {path for path, _, _ in setup.required_all('staging', False, False)}
        self.assertEqual(names, {f'/bmh/staging/{name}' for name in setup.PARAMETER_KINDS} | {'/bmh/staging/aws-access-key', '/bmh/staging/aws-secret-key'})
        backup = {path for path, _, _ in setup.required_all('staging', True, True)} - names
        self.assertEqual(backup, {f'/bmh/backup/staging/{name}' for name in ['bucket', 'region', 'aws-access-key', 'aws-secret-key', 'alert-recipient']})
        self.assertEqual({path for path, _, _ in setup.required_all('staging', True, False)} - names, backup - {'/bmh/backup/staging/alert-recipient'})

    def test_gate_passes_when_everything_is_there_and_writes_nothing(self):
        for backups, monitoring in [(False, False), (True, False), (True, True)]:
            self.environment(backups, monitoring)
            self.gate(backups, monitoring)
        self.ssm.put_parameter.assert_not_called()
        self.iam.create_access_key.assert_not_called()

    def test_gate_reports_missing_wrong_type_and_empty_together_with_environment_and_region(self):
        self.environment(True, True, drop=['/bmh/staging/mail-server', '/bmh/backup/staging/bucket'],
                         retype={'/bmh/staging/db-password': 'String'}, blank=['/bmh/staging/redis-password', '/bmh/staging/domain'])
        with self.assertRaises(setup.SetupError) as caught:
            self.gate(True, True)
        message = str(caught.exception)
        self.assertEqual(message, '\n'.join([
            'Parameter Store check failed for staging in sa-east-1; nothing was deployed.',
            'Missing (create these, see infra/README.md, section 3):',
            '  /bmh/staging/mail-server (String)',
            '  /bmh/backup/staging/bucket (String)',
            'Wrong type (recreate with the right type):',
            '  /bmh/staging/db-password (is String, must be SecureString)',
            'Empty (set a value):',
            '  /bmh/staging/redis-password',
            '  /bmh/staging/domain']))

    def test_gate_names_only_the_groups_that_have_problems(self):
        self.environment(blank=['/bmh/staging/secret-key'])
        with self.assertRaises(setup.SetupError) as caught:
            self.gate()
        self.assertNotIn('Missing', str(caught.exception))
        self.assertNotIn('Wrong type', str(caught.exception))
        self.assertIn('Empty (set a value):\n  /bmh/staging/secret-key', str(caught.exception))

    def test_gate_never_prints_a_value_and_never_reads_the_alert_recipient(self):
        self.environment(True, True, blank=['/bmh/staging/mail-password'], retype={'/bmh/staging/mail-username': 'String'})
        with self.assertRaises(setup.SetupError) as caught:
            self.gate(True, True)
        self.assertNotIn('private-value', str(caught.exception))
        read = [call.kwargs['Name'] for call in self.ssm.get_parameter.call_args_list]
        self.assertNotIn('/bmh/backup/staging/alert-recipient', read)
        self.assertNotIn('/bmh/staging/mail-username', read)  # wrong type: reported without reading it
        self.assertTrue(all(call.kwargs['WithDecryption'] for call in self.ssm.get_parameter.call_args_list))

    def test_gate_read_errors_name_the_path_and_the_aws_code_but_never_the_text(self):
        class AwsError(Exception):
            response = {'Error': {'Code': 'AccessDeniedException', 'Message': 'private response secret-value'}}
        self.environment()
        real = self.ssm.get_parameter.side_effect

        def read(Name, WithDecryption):
            if Name == '/bmh/staging/db-password':
                raise AwsError('private response secret-value')
            return real(Name=Name, WithDecryption=WithDecryption)
        self.ssm.get_parameter.side_effect = read
        with self.assertRaises(setup.SetupError) as caught:
            self.gate()
        message = str(caught.exception)
        self.assertIn('Unreadable (check the role, the key and the parameter):\n  Unable to read /bmh/staging/db-password (AccessDeniedException)', message)
        self.assertNotIn('secret-value', message)
        self.assertNotIn('private', message)

    def test_complete_without_check_only_is_a_usage_error(self):
        import contextlib, io, sys
        with patch.object(sys, 'argv', ['setup_credentials.py', '--complete', '--environment', 'staging', '--ssm-region', 'sa-east-1',
                                        '--account-id', '000000000000']), contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as caught:
                setup.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('--complete is only valid with --check-only', err.getvalue())

    def test_gate_cli_uses_the_configuration_and_prints_nothing_about_values(self):
        import contextlib, io, sys, tempfile
        session = Mock()
        sts = Mock()
        sts.get_caller_identity.return_value = {'Account': '000000000000'}
        session.client.side_effect = lambda service, **kwargs: {'sts': sts, 'ssm': self.ssm}[service]
        self.environment(True, True, blank=['/bmh/staging/mail-password'])
        with tempfile.TemporaryDirectory() as directory:
            configuration = Path(directory) / 'terraform.tfvars.json'
            configuration.write_text(json.dumps({'aws_account_id': '000000000000', 'ssm_region': 'sa-east-1',
                                                 'enable_backups': True, 'enable_backup_monitoring': True}))
            argv = ['setup_credentials.py', '--check-only', '--complete', '--environment', 'staging', '--ssm-region', 'sa-east-1',
                    '--account-id', '000000000000', '--configuration', str(configuration)]
            out, err = io.StringIO(), io.StringIO()
            with patch.object(sys, 'argv', argv), patch.dict('os.environ', {}, clear=True), patch('boto3.Session', return_value=session), \
                 contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(setup.main(), 1)
            self.assertIn('Empty (set a value):\n  /bmh/staging/mail-password', err.getvalue())
            asked = {path for call in self.ssm.describe_parameters.call_args_list for path in call.kwargs['ParameterFilters'][0]['Values']}
            self.assertIn('/bmh/backup/staging/alert-recipient', asked)  # monitoring and backups come from the configuration
            self.environment(False, False)
            configuration.write_text(json.dumps({'aws_account_id': '000000000000', 'ssm_region': 'sa-east-1'}))
            with patch.object(sys, 'argv', argv), patch.dict('os.environ', {}, clear=True), patch('boto3.Session', return_value=session), \
                 contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(setup.main(), 0)
            self.assertNotIn('private-value', out.getvalue() + err.getvalue())
            argv.remove('--configuration'), argv.remove(str(configuration))
            with patch.object(sys, 'argv', argv), patch.dict('os.environ', {}, clear=True), patch('boto3.Session', return_value=session), \
                 contextlib.redirect_stderr(err):
                self.assertEqual(setup.main(), 1)  # without the configuration it cannot know whether backups are on
