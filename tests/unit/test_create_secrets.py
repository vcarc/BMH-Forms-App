"""create-secrets.yml fills in only what is missing, never overwrites, never prints a value and refuses prod.

The static checks need only PyYAML; the runs use a fake `aws` on PATH and need ansible-playbook (infra/ansible/requirements.txt).
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / 'infra/ansible'
FILES = [ANSIBLE / 'create-secrets.yml', ANSIBLE / 'tasks/create-iam-key.yml']

# Keeps its state in $FAKE_AWS (one file per parameter), logs every call to $FAKE_AWS/calls, fails put-parameter when FAIL_PUT is set.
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
    path = store + '/' + body['Name'].replace('/', '%')
    if os.path.exists(path):
        sys.exit(254)
    open(path, 'w').write(body['Value'])
elif action == 'get-parameter':
    name = args[args.index('--name') + 1]
    print('email-smtp.sa-east-1.amazonaws.com' if name.endswith('mail-server') else open(store + '/' + name.replace('/', '%')).read())
elif action == 'get-caller-identity':
    print(os.environ.get('FAKE_ACCOUNT', '128902946203'))
elif action == 'list-access-keys':
    user = args[args.index('--user-name') + 1]
    created = home + '/key-' + user
    print(os.environ.get('USER_KEYS', '') if user == os.environ.get('KEYS_USER', user) else '', 'AKIAFAKEKEY' if os.path.exists(created) else '')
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


def tasks(items):
    for task in items:
        yield task
        for key in ('block', 'rescue', 'always'):
            yield from tasks(task.get(key, []))


def all_tasks():
    return list(tasks(yaml.safe_load(FILES[0].read_text())[0]['tasks'])) + list(tasks(yaml.safe_load(FILES[1].read_text())))


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestCreateSecretsStatic(unittest.TestCase):
    def test_parses_and_is_a_localhost_playbook(self):
        play = yaml.safe_load(FILES[0].read_text())[0]
        self.assertEqual(play['hosts'], 'localhost')
        self.assertIn('prod', FILES[0].read_text())

    def test_value_tasks_use_no_log(self):
        for task in all_tasks():
            text = json.dumps(task)
            # The put task is the one exception: it prints only the AWS error code, so its result can be shown.
            if 'block' not in task and 'An error occurred' not in text and any(word in text for word in ('put-parameter', 'create-access-key', 'delete-access-key', 'bmh_created.stdout')):
                self.assertIs(task.get('no_log'), True, task.get('name'))

    def test_never_overwrites(self):
        text = ''.join(f.read_text() for f in FILES)
        self.assertNotIn('--overwrite', text.replace('--no-overwrite', ''))
        self.assertEqual(text.count('put-parameter'), text.count('--no-overwrite'))

    def test_handles_every_generated_and_iam_key_entry(self):
        text = FILES[0].read_text()
        for entry in yaml.safe_load((ROOT / 'infra/parameters.yml').read_text()):
            if entry['creator'] == 'generated':
                self.assertIn("'generated'", text)
            if entry['creator'] == 'iam-key':
                self.assertIn("'iam-key'", text)
        iam = FILES[1].read_text()
        self.assertIn('bmh-{{ item }}-{{ bmh_environment }}', iam)
        for user, names in {'server': ('server-access-key', 'server-secret-key'), 'email': ('mail-username', 'mail-password')}.items():
            declared = [e['name'] for e in yaml.safe_load((ROOT / 'infra/parameters.yml').read_text()) if e.get('user') == user]
            self.assertEqual(declared, list(names))
            for name in names:
                self.assertIn(f"'{name}'", iam)


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
@unittest.skipUnless(shutil.which('ansible-playbook'), 'needs ansible-playbook')
class TestCreateSecretsRun(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home)
        os.mkdir(self.home + '/ssm')
        os.mkdir(self.home + '/bin')
        fake = Path(self.home, 'bin/aws')
        fake.write_text(FAKE_AWS)
        fake.chmod(0o755)

    def run_playbook(self, environment='staging', **env):
        return subprocess.run(
            ['ansible-playbook', str(ANSIBLE / 'create-secrets.yml')] + (['-e', f'bmh_environment={environment}'] if environment is not None else []),
            capture_output=True, text=True, cwd=self.home,
            env={**os.environ, 'PATH': self.home + '/bin:' + os.environ['PATH'], 'FAKE_AWS': self.home,
                 'ANSIBLE_LOCALHOST_WARNING': 'False', **env})

    def stored(self):
        return sorted(os.listdir(self.home + '/ssm'))

    def test_refuses_prod(self):
        result = self.run_playbook('prod')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('production is refused', result.stdout)
        self.assertEqual(self.stored(), [])

    def test_creates_what_is_missing_then_changes_nothing(self):
        first = self.run_playbook()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        for name in ('secret-key', 'db-password', 'db-root-password', 'redis-password', 'server-access-key', 'server-secret-key', 'mail-username', 'mail-password'):
            self.assertIn(f'%bmh%staging%{name}', self.stored())
        self.assertEqual(Path(self.home, 'ssm/%bmh%staging%server-secret-key').read_text(), 'fake-secret-value')
        self.assertEqual(Path(self.home, 'ssm/%bmh%staging%mail-username').read_text(), 'AKIAFAKEKEY')
        # The SES SMTP password is AWS's SigV4 derivation of the secret, never the secret itself.
        signature = b'AWS4fake-secret-value'
        for message in ('11111111', 'sa-east-1', 'ses', 'aws4_request', 'SendRawEmail'):
            signature = hmac.new(signature, message.encode(), hashlib.sha256).digest()
        self.assertEqual(Path(self.home, 'ssm/%bmh%staging%mail-password').read_text(), base64.b64encode(b'\x04' + signature).decode())
        self.assertIn('Not created here', first.stdout)
        self.assert_temp_files_removed()
        self.assertNotIn('fake-secret-value', first.stdout + first.stderr)
        before = {n: Path(self.home, 'ssm', n).read_text() for n in self.stored()}
        second = self.run_playbook()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertRegex(second.stdout, r'changed=0\b')
        self.assertEqual(before, {n: Path(self.home, 'ssm', n).read_text() for n in self.stored()})

    def smtp_password(self):
        return Path(self.home, 'ssm/%bmh%staging%mail-password').read_text()

    def test_replaces_a_login_that_is_not_a_key_of_the_email_user(self):
        Path(self.home, 'ssm/%bmh%staging%mail-username').write_text('AKIASHAREDOLD')
        Path(self.home, 'ssm/%bmh%staging%mail-password').write_text('old-password')
        result = self.run_playbook()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(Path(self.home, 'ssm/%bmh%staging%mail-username').read_text(), 'AKIAFAKEKEY')
        self.assertNotEqual(self.smtp_password(), 'old-password')
        self.assertNotIn('AKIASHAREDOLD', result.stdout + result.stderr)
        calls = Path(self.home, 'calls').read_text().splitlines()
        deleted = calls.index('ssm delete-parameters --region sa-east-1 --names /bmh/staging/mail-username /bmh/staging/mail-password')
        self.assertTrue(any(c.startswith('ssm put-parameter') for c in calls[deleted:]))

    def test_keeps_the_old_login_when_a_step_fails_before_it_was_cleared(self):
        Path(self.home, 'ssm/%bmh%staging%mail-username').write_text('AKIASHAREDOLD')
        Path(self.home, 'ssm/%bmh%staging%mail-password').write_text('old-password')
        # The SMTP derivation (the only python3 call with SendRawEmail) fails after the new key exists.
        fake = Path(self.home, 'bin/python3')
        fake.write_text('#!/bin/sh\ncase "$*" in *SendRawEmail*) exit 1;; esac\nexec ' + sys.executable + ' "$@"\n')
        fake.chmod(0o755)
        result = self.run_playbook()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(Path(self.home, 'ssm/%bmh%staging%mail-username').read_text(), 'AKIASHAREDOLD')
        self.assertEqual(self.smtp_password(), 'old-password')
        calls = Path(self.home, 'calls').read_text()
        self.assertIn('iam delete-access-key --user-name bmh-email-staging --access-key-id AKIAFAKEKEY', calls)
        self.assertNotIn('delete-parameters', calls)

    def test_never_touches_a_login_that_is_a_key_of_the_email_user(self):
        Path(self.home, 'ssm/%bmh%staging%mail-username').write_text('AKIAOWN')
        Path(self.home, 'ssm/%bmh%staging%mail-password').write_text('own-password')
        result = self.run_playbook(USER_KEYS='AKIAOWN', KEYS_USER='bmh-email-staging')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(Path(self.home, 'ssm/%bmh%staging%mail-username').read_text(), 'AKIAOWN')
        self.assertEqual(self.smtp_password(), 'own-password')
        self.assertNotIn('--user-name bmh-email-staging --output json', Path(self.home, 'calls').read_text())

    def test_stops_when_only_one_half_of_a_pair_exists(self):
        Path(self.home, 'ssm/%bmh%staging%server-access-key').write_text('AKIAOLD')
        result = self.run_playbook()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Only one of', result.stdout)

    def test_stops_when_the_user_has_a_key_but_ssm_has_none(self):
        result = self.run_playbook(USER_KEYS='AKIAEXISTING')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('already has an access key', result.stdout)
        self.assertNotIn('create-access-key', Path(self.home, 'calls').read_text())

    def test_deletes_the_new_key_when_storing_it_fails(self):
        result = self.run_playbook(FAIL_PUT='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('The new key and the stored parameters were removed', result.stdout)
        self.assertIn('iam delete-access-key --user-name bmh-email-staging --access-key-id AKIAFAKEKEY', Path(self.home, 'calls').read_text())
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

    def test_keeps_the_original_reason_when_nothing_was_removed(self):
        result = self.run_playbook(USER_KEYS='AKIAEXISTING')
        self.assertIn('already has an access key', result.stdout)
        self.assertNotIn('were removed', result.stdout)
        self.assertNotIn('Cleanup FAILED', result.stdout)

    def test_refuses_anything_but_staging(self):
        for name in ('Prod', ' prod', 'production', None):
            result = self.run_playbook(name)
            self.assertNotEqual(result.returncode, 0, name)
            self.assertIn('Only staging is allowed', result.stdout, name)
        self.assertFalse(Path(self.home, 'calls').exists())

    def test_refuses_another_aws_account(self):
        result = self.run_playbook(FAKE_ACCOUNT='111111111111')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('lives in 128902946203', result.stdout)
        self.assertNotIn('put-parameter', Path(self.home, 'calls').read_text())


if __name__ == '__main__':
    unittest.main()
