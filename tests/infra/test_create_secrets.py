"""create-secrets.yml fills in only what is missing, never overwrites, never prints a value and accepts only staging and prod.

The runs use a fake `aws` on PATH. Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / 'infra/ansible'

# Keeps its state in $FAKE_AWS (one file per parameter), logs every call to $FAKE_AWS/calls, fails put-parameter when FAIL_PUT is set.
# USER_KEYS are access keys every IAM user already has.
FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
home = os.environ['FAKE_AWS']
args = sys.argv[1:]
open(home + '/calls', 'a').write(' '.join(args) + '\n')
service, action = args[0], args[1]
store = home + '/ssm'
if action == 'describe-parameters':
    print(json.dumps(sorted(n.replace('%', '/') for n in os.listdir(store))))
elif action == 'put-parameter':
    source = args[args.index('--cli-input-json') + 1]
    if source == 'file:///dev/stdin':
        sys.stderr.write('An error occurred (ParamValidation) when calling the PutParameter operation: Invalid JSON received.\n')
        sys.exit(252)
    body = json.load(open(source[len('file://'):]))
    open(home + '/putfiles', 'a').write(source[len('file://'):] + '\n')
    if os.environ.get('FAIL_PUT') and body['Name'].endswith(('server-secret-key', 'mail-password')):
        sys.stderr.write('An error occurred (AccessDenied) when calling the PutParameter operation: ' + body['Value'] + '\n')
        sys.exit(254)
    if os.environ.get('FAIL_NAME') == body['Name']:
        sys.stderr.write('An error occurred (ThrottlingException) when calling the PutParameter operation: ' + body['Value'] + '\n')
        sys.exit(254)
    path = store + '/' + body['Name'].replace('/', '%')
    if os.path.exists(path) and '--overwrite' not in args:
        sys.exit(254)
    open(path, 'w').write(body['Value'])
elif action == 'get-parameter':
    print('email-smtp.sa-east-1.amazonaws.com')
elif action == 'get-caller-identity':
    print(os.environ.get('FAKE_ACCOUNT', '128902946203'))
elif action == 'list-access-keys':
    print(os.environ.get('USER_KEYS', ''), 'AKIAFAKEKEY' if os.path.exists(home + '/key-' + args[args.index('--user-name') + 1]) else '')
elif action in ('delete-parameters', 'delete-access-key'):
    if action == 'delete-parameters' and not os.environ.get('FAIL_DELETE'):
        for name in args[args.index('--names') + 1:]:
            if os.path.exists(store + '/' + name.replace('/', '%')):
                os.remove(store + '/' + name.replace('/', '%'))
    if action == 'delete-access-key' and not os.environ.get('FAIL_DELETE') and os.path.exists(home + '/key-' + args[args.index('--user-name') + 1]):
        os.remove(home + '/key-' + args[args.index('--user-name') + 1])
    sys.exit(1 if os.environ.get('FAIL_DELETE') else 0)
elif action == 'create-access-key':
    open(home + '/key-' + args[args.index('--user-name') + 1], 'w').close()
    print(json.dumps({'AccessKey': {'AccessKeyId': 'AKIAFAKEKEY', 'SecretAccessKey': 'fake-secret-value'}}))
'''



class TestCreateSecretsStatic(unittest.TestCase):
    def test_overwrites_only_in_a_rotation(self):
        files = [*ANSIBLE.glob('*.yml'), *(ANSIBLE / 'tasks').glob('*.yml')]
        # Every parameter is stored by the one shared task file, which overwrites only when bmh_rotate names something.
        self.assertEqual([f for f in files if 'put-parameter' in f.read_text()], [ANSIBLE / 'tasks/store-parameters.yml'])
        text = (ANSIBLE / 'tasks/store-parameters.yml').read_text()
        self.assertEqual(text.count('put-parameter'), 1)
        self.assertIn("'--overwrite' if bmh_rotate | default([]) | length > 0 else '--no-overwrite'", text)
        self.assertEqual(''.join(f.read_text() for f in files).count("'--overwrite'"), 1)


class TestCreateSecretsRun(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home)
        os.mkdir(self.home + '/ssm')
        os.mkdir(self.home + '/bin')
        fake = Path(self.home, 'bin/aws')
        fake.write_text(FAKE_AWS)
        fake.chmod(0o755)

    def run_playbook(self, environment='staging', playbook=ANSIBLE / 'create-secrets.yml', **env):
        return subprocess.run(
            ['ansible-playbook', str(playbook)] + (['-e', f'bmh_environment={environment}'] if environment is not None else []),
            capture_output=True, text=True, cwd=self.home,
            env={**os.environ, 'PATH': self.home + '/bin:' + os.environ['PATH'], 'FAKE_AWS': self.home,
                 'ANSIBLE_LOCALHOST_WARNING': 'False', **env})

    def rotate(self, names, confirm='staging', **env):
        return subprocess.run(
            ['ansible-playbook', str(ANSIBLE / 'create-secrets.yml'), '-e', 'bmh_environment=staging', '-e', json.dumps({'bmh_rotate': names}),
             '-e', f'bmh_rotate_confirm={confirm}'], capture_output=True, text=True, cwd=self.home,
            env={**os.environ, 'PATH': self.home + '/bin:' + os.environ['PATH'], 'FAKE_AWS': self.home, 'ANSIBLE_LOCALHOST_WARNING': 'False', **env})

    def existing(self, *names):
        for name in names:
            self.parameter('staging', name).write_text('old-' + name)

    def values(self):
        return {name: Path(self.home, 'ssm', name).read_text() for name in self.stored()}

    def test_rotates_only_the_named_passwords_and_prints_none(self):
        self.existing('db-password', 'redis-password', 'db-root-password', 'secret-key')
        result = self.rotate(['db-password', 'redis-password'])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.stored()), 4)
        for name in ('db-password', 'redis-password'):
            value = self.parameter('staging', name).read_text()
            self.assertRegex(value, r'^[A-Za-z0-9]{48}$')
            self.assertNotIn(value, result.stdout + result.stderr + self.calls())
        self.assertEqual(self.parameter('staging', 'db-root-password').read_text(), 'old-db-root-password')
        self.assertEqual(self.parameter('staging', 'secret-key').read_text(), 'old-secret-key')
        self.assertNotIn('iam ', self.calls())
        self.assert_temp_files_removed()

    def test_refuses_a_rotation_before_writing_anything(self):
        self.existing('db-password', 'secret-key')
        before = self.values()
        for names, confirm in ((['secret-key'], 'staging'), (['db-password', 'db-password'], 'staging'), ('db-password', 'staging'),
                               (['db-password'], 'prod'), (['db-password'], ''), (['db-password', 'redis-password'], 'staging')):
            with self.subTest(names=names, confirm=confirm):
                result = self.rotate(names, confirm)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Nothing was changed', result.stdout)
                self.assertEqual(self.values(), before)

    def test_a_partly_failed_rotation_says_so_and_can_be_run_again(self):
        self.existing('db-password', 'redis-password')
        result = self.rotate(['db-password', 'redis-password'], FAIL_NAME='/bmh/staging/redis-password')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Could not store /bmh/staging/redis-password: ThrottlingException', result.stdout)
        self.assertIn('Confirmed as changed: /bmh/staging/db-password.', result.stdout)
        self.assertNotIn('Rotated:', result.stdout)
        self.assertEqual(self.parameter('staging', 'redis-password').read_text(), 'old-redis-password')
        self.assertNotIn(self.parameter('staging', 'db-password').read_text(), result.stdout + result.stderr)
        self.assert_temp_files_removed()
        again = self.rotate(['redis-password'])
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertNotEqual(self.parameter('staging', 'redis-password').read_text(), 'old-redis-password')

    def stored(self):
        return sorted(os.listdir(self.home + '/ssm'))

    def parameter(self, environment, name):
        return Path(self.home, f'ssm/%bmh%{environment}%{name}')

    def calls(self):
        return Path(self.home, 'calls').read_text()

    def test_creates_what_is_missing_then_changes_nothing(self):
        first = self.run_playbook()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        for name in ('secret-key', 'db-password', 'db-root-password', 'redis-password', 'server-access-key', 'server-secret-key', 'logs-access-key', 'logs-secret-key', 'mail-username', 'mail-password'):
            self.assertIn(f'%bmh%staging%{name}', self.stored())
        self.assertEqual(self.parameter('staging', 'server-secret-key').read_text(), 'fake-secret-value')
        self.assertEqual(self.parameter('staging', 'mail-username').read_text(), 'AKIAFAKEKEY')
        # The SES SMTP password is AWS's SigV4 derivation of the secret, never the secret itself.
        signature = b'AWS4fake-secret-value'
        for message in ('11111111', 'sa-east-1', 'ses', 'aws4_request', 'SendRawEmail'):
            signature = hmac.new(signature, message.encode(), hashlib.sha256).digest()
        self.assertEqual(self.parameter('staging', 'mail-password').read_text(), base64.b64encode(b'\x04' + signature).decode())
        self.assertIn('Not created here', first.stdout)
        self.assert_temp_files_removed()
        self.assertNotIn('fake-secret-value', first.stdout + first.stderr)
        before = {n: Path(self.home, 'ssm', n).read_text() for n in self.stored()}
        second = self.run_playbook()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertRegex(second.stdout, r'changed=0\b')
        self.assertEqual(before, {n: Path(self.home, 'ssm', n).read_text() for n in self.stored()})

    def test_never_touches_an_existing_login(self):
        self.parameter('staging', 'mail-username').write_text('AKIAOWN')
        self.parameter('staging', 'mail-password').write_text('own-password')
        result = self.run_playbook()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parameter('staging', 'mail-username').read_text(), 'AKIAOWN')
        self.assertEqual(self.parameter('staging', 'mail-password').read_text(), 'own-password')
        self.assertNotIn('--user-name bmh-email-staging --output json', self.calls())

    def test_prod_creates_only_what_is_missing_and_keeps_a_foreign_mail_login(self):
        self.parameter('prod', 'mail-username').write_text('AKIAHANDMADE')
        self.parameter('prod', 'mail-password').write_text('hand-made-password')
        self.parameter('prod', 'db-password').write_text('kept-password')
        result = self.run_playbook('prod')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.parameter('prod', 'mail-username').read_text(), 'AKIAHANDMADE')
        self.assertEqual(self.parameter('prod', 'mail-password').read_text(), 'hand-made-password')
        self.assertEqual(self.parameter('prod', 'db-password').read_text(), 'kept-password')
        for name in ('secret-key', 'db-root-password', 'redis-password', 'server-access-key', 'server-secret-key', 'logs-access-key', 'logs-secret-key'):
            self.assertIn(f'%bmh%prod%{name}', self.stored())
        calls = self.calls()
        self.assertIn('iam create-access-key --user-name bmh-server-prod', calls)
        self.assertIn('iam create-access-key --user-name bmh-logs-prod', calls)
        self.assertNotIn('bmh-email-prod', calls)
        self.assertNotIn('delete-parameters', calls)

    def test_stops_when_only_one_half_of_a_pair_exists(self):
        self.parameter('staging', 'server-access-key').write_text('AKIAOLD')
        result = self.run_playbook()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Only one of', result.stdout)

    def test_stops_when_the_user_has_a_key_but_ssm_has_none(self):
        result = self.run_playbook(USER_KEYS='AKIAEXISTING')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('already has an access key', result.stdout)
        self.assertNotIn('create-access-key', self.calls())
        # Nothing was created, so nothing is reported as removed or left to delete by hand.
        self.assertNotIn('were removed', result.stdout)
        self.assertNotIn('Cleanup FAILED', result.stdout)

    def test_deletes_the_new_key_when_storing_it_fails(self):
        result = self.run_playbook(FAIL_PUT='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('The new key and the stored parameters were removed', result.stdout)
        self.assertIn('iam delete-access-key --user-name bmh-email-staging --access-key-id AKIAFAKEKEY', self.calls())
        self.assertNotIn('fake-secret-value', result.stdout + result.stderr)
        # Only the AWS error code and the parameter name are shown; the temp files are gone.
        self.assertIn('Could not store /bmh/staging/mail-password: AccessDenied', result.stdout)
        self.assertNotIn('An error occurred', result.stdout + result.stderr)
        self.assert_temp_files_removed()

    def assert_temp_files_removed(self):
        paths = Path(self.home, 'putfiles').read_text().split()
        self.assertTrue(paths)
        self.assertFalse([p for p in paths if os.path.exists(p)])

    def test_says_to_delete_by_hand_when_the_cleanup_fails(self):
        result = self.run_playbook(FAIL_PUT='1', FAIL_DELETE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Cleanup FAILED: delete by hand', result.stdout)
        self.assertNotIn('were removed', result.stdout)

    def test_refuses_anything_but_staging_or_prod(self):
        for name in ('Prod', ' prod', 'production', None):
            result = self.run_playbook(name)
            self.assertNotEqual(result.returncode, 0, name)
            self.assertIn('Pass -e bmh_environment=staging or prod', result.stdout, name)
        self.assertFalse(Path(self.home, 'calls').exists())

    def test_refuses_another_aws_account(self):
        result = self.run_playbook(FAKE_ACCOUNT='111111111111')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('lives in 128902946203', result.stdout)
        self.assertNotIn('put-parameter', self.calls())


if __name__ == '__main__':
    unittest.main()
