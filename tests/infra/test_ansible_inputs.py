"""Keep the Ansible controller pins and the host environment template aligned with the app files they depend on.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


def pins(path):
    return dict(re.findall(r'^([a-zA-Z0-9_.-]+)==([^\s\\]+)', (ROOT / path).read_text(), re.M))


class TestAnsibleInputs(unittest.TestCase):
    def test_controller_packages_have_the_same_version_as_the_app_lock(self):
        base = pins('requirements/base.txt')
        controller = pins('infra/ansible/requirements.txt')
        shared = base.keys() & controller.keys()
        self.assertTrue(shared, 'The two locks must share at least one package')
        for package in shared:
            self.assertEqual(controller[package], base[package], package + ' differs in the Ansible lock')

    def test_host_template_uses_only_supported_nonsecret_selectors(self):
        template = (ROOT / 'infra/ansible/templates/environment.j2').read_text()
        # The scripts that read .deploy/environment: every key in the template must be used by one of them.
        consumer = ''.join((ROOT / 'scripts' / name).read_text() for name in ('backup.sh', 'server-maintenance.sh'))
        for key in re.findall(r'^([A-Z_]+)=', template, re.M):
            self.assertIn(key, consumer)
        self.assertNotIn('AWS_SECRET_ACCESS_KEY=', template)
