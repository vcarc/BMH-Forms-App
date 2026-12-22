"""infra/parameters.yml is the one list of SSM parameters; the server files must use it and the playbooks keep values out of logs.

Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import ast
import re
from pathlib import Path
import unittest

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / 'infra/ansible'

# A task that touches one of these handles a secret value, so its output must not reach the log.
SECRET_MARKERS = ('get-parameters', 'bmh_ssm:', 'src: env.j2', 'aws_secret_access_key', 'create-access-key',
                  'bmh_created.stdout', 'bmh_smtp', 'ansible.builtin.password', 'entry.1.value')


def production_secrets():
    # Read the names without importing config.py: the infrastructure job has no app dependencies installed.
    tree = ast.parse((ROOT / 'config.py').read_text())
    return next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'PRODUCTION_SECRETS' for t in node.targets))


def declared():
    return yaml.safe_load((ROOT / 'infra/parameters.yml').read_text())


def stored_key_users():
    """The IAM users whose access key is stored in Parameter Store: every service user bootstrap creates, except the restore operator's.
    Read from Terraform, so a user cannot be declared here without existing there (or the other way round)."""
    kinds = set(re.findall(r'kind = "([a-z]+)"', (ROOT / 'infra/bootstrap/provisioning.tf').read_text()))
    return kinds - {'restore'}  # the restore key is held by the operator, never stored in SSM or put on a server


def walk(tasks):
    for task in tasks:
        yield task
        for key in ('block', 'rescue', 'always'):
            yield from walk(task.get(key, []))


def tasks_of(path):
    document = yaml.safe_load(path.read_text())
    if 'hosts' not in document[0]:
        return list(walk(document))
    return [task for play in document for section in ('pre_tasks', 'tasks', 'handlers') for task in walk(play.get(section, []))]


class TestParametersDeclaration(unittest.TestCase):
    def test_every_entry_is_well_formed_and_unique(self):
        seen = set()
        for entry in declared():
            self.assertEqual(set(entry), {'name', 'path', 'type', 'creator'} | ({'user'} if entry['creator'] == 'iam-key' else set()))
            self.assertIn(entry['path'], ('app', 'backup'))
            self.assertIn(entry['type'], ('String', 'SecureString'))
            self.assertIn(entry['creator'], ('person', 'terraform', 'generated', 'iam-key'))
            if entry['creator'] == 'iam-key':
                self.assertIn(entry['user'], stored_key_users())
            self.assertNotIn((entry['path'], entry['name']), seen)
            seen.add((entry['path'], entry['name']))

    def test_every_iam_user_with_a_stored_key_is_declared_with_exactly_one_pair(self):
        users = {entry['user'] for entry in declared() if entry['creator'] == 'iam-key'}
        self.assertEqual(users, stored_key_users())
        for user in users:
            names = sorted(entry['name'] for entry in declared() if entry.get('user') == user)
            self.assertEqual(len(names), 2, user)
        # Each service has its own pair of parameters: the agent's key is never the server's.
        self.assertEqual({e['name'] for e in declared() if e.get('user') == 'logs'}, {'logs-access-key', 'logs-secret-key'})
        self.assertEqual({e['name'] for e in declared() if e.get('user') == 'server'}, {'server-access-key', 'server-secret-key'})

    def test_the_server_files_render_from_the_declared_parameters_and_hold_every_app_secret(self):
        # Only the declared parameters exist: a name a template reads but nobody declares fails with StrictUndefined.
        parameters = {('/bmh/staging/' if e['path'] == 'app' else '/bmh/backup/staging/') + e['name']: {'Type': e['type'], 'Value': 'x'} for e in declared()}
        engine = Environment(loader=FileSystemLoader(str(ANSIBLE / 'templates')), undefined=StrictUndefined, trim_blocks=True)
        values = dict(bmh_ssm=parameters, bmh_environment='staging', bmh_server='server', bmh_region='us-east-1', bmh_account_id='1', bmh_domain='x', bmh_db_revision='r1', bmh_redis_revision='r2')
        engine.get_template('environment.j2').render(**values)
        keys = {line.split('=', 1)[0] for line in engine.get_template('env.j2').render(**values).splitlines()}
        # The database and Redis passwords are mounted files (config.py reads NAME_FILE), so they are not .env keys.
        files = {'DB_PASSWORD', 'REDIS_PASSWORD'}
        self.assertLessEqual(set(production_secrets()) - files, keys)
        self.assertFalse(files & keys)
        compose = (ROOT / 'docker-compose.prod.yml').read_text()
        for name in files:
            self.assertIn(name + '_FILE: /run/secrets/', compose)

    def test_tasks_that_handle_secret_values_do_not_log_them(self):
        checked = 0
        for path in [ANSIBLE / 'configure.yml', ANSIBLE / 'deploy.yml', ANSIBLE / 'create-secrets.yml', *(ANSIBLE / 'tasks').glob('*.yml')]:
            for task in tasks_of(path):
                if 'block' not in task and any(marker in yaml.safe_dump(task) for marker in SECRET_MARKERS):
                    checked += 1
                    self.assertIs(task.get('no_log'), True, path.name + ': ' + task['name'])
        self.assertGreaterEqual(checked, 8)


if __name__ == '__main__':
    unittest.main()
