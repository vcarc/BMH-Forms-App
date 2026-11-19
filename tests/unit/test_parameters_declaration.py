"""infra/parameters.yml is the one list of SSM parameters; Configure must cover it and keep values out of logs."""
import ast
from pathlib import Path
import re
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


def production_secrets():
    # Read the names without importing config.py: the infrastructure job has no app dependencies installed.
    tree = ast.parse((ROOT / 'config.py').read_text())
    return next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'PRODUCTION_SECRETS' for t in node.targets))


def declared():
    return yaml.safe_load((ROOT / 'infra/parameters.yml').read_text())


def walk(tasks):
    for task in tasks:
        yield task
        for key in ('block', 'rescue', 'always'):
            yield from walk(task.get(key, []))


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestParametersDeclaration(unittest.TestCase):
    def test_every_entry_is_well_formed_and_unique(self):
        seen = set()
        for entry in declared():
            self.assertEqual(set(entry), {'name', 'path', 'type', 'creator'} | ({'user'} if entry['creator'] == 'iam-key' else set()))
            self.assertIn(entry['path'], ('app', 'backup'))
            self.assertIn(entry['type'], ('String', 'SecureString'))
            self.assertIn(entry['creator'], ('person', 'terraform', 'generated', 'iam-key'))
            if entry['creator'] == 'iam-key':
                self.assertIn(entry['user'], ('server', 'email'))
            self.assertNotIn((entry['path'], entry['name']), seen)
            seen.add((entry['path'], entry['name']))

    def test_every_secret_the_app_requires_is_rendered_from_a_declared_parameter(self):
        # env.j2 lines look like: quoted('MAIL_SERVER', bmh_ssm[app ~ 'mail-server'].Value)
        rendered = dict(re.findall(r"quoted\('(\w+)', bmh_ssm\[app ~ '([\w-]+)'\]", (ANSIBLE / 'templates/env.j2').read_text()))
        app = {e['name'] for e in declared() if e['path'] == 'app'}
        for key in production_secrets():
            self.assertIn(key, rendered)
            self.assertIn(rendered[key], app)

    def test_covers_what_the_server_files_need(self):
        names = {(e['path'], e['name']) for e in declared()}
        for name in ['db-root-password', 'domain', 'server-access-key', 'server-secret-key', 'mail-username', 'mail-password']:
            self.assertIn(('app', name), names)
        for name in ['bucket', 'region', 'alert-recipient']:
            self.assertIn(('backup', name), names)

    def test_tasks_that_handle_values_do_not_log_them(self):
        markers = ('get-parameters', 'bmh_ssm_json', 'src: env.j2', 'src: aws-credentials.j2')
        checked = 0
        for path in (ANSIBLE / 'configure.yml', ANSIBLE / 'tasks/configuration.yml'):
            document = yaml.safe_load(path.read_text())
            tasks = [t for play in document for t in play.get('tasks', [])] if 'hosts' in document[0] else document
            for task in walk(tasks):
                if any(marker in yaml.safe_dump(task) for marker in markers):
                    checked += 1
                    self.assertIs(task.get('no_log'), True, task['name'])
        self.assertGreaterEqual(checked, 4)


if __name__ == '__main__':
    unittest.main()
