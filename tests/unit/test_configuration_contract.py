"""Keep documented runtime inputs and host selectors aligned with their consumers."""
from pathlib import Path
import re
import unittest

from config import PRODUCTION_SECRETS

ROOT = Path(__file__).resolve().parents[2]


class TestConfigurationContract(unittest.TestCase):
    def test_production_secrets_are_documented(self):
        example = (ROOT / '.env.example').read_text()
        for key in PRODUCTION_SECRETS:
            self.assertRegex(example, r'(?m)^#?\s*' + re.escape(key) + '=', key + ' needs documentation')

    def test_host_template_uses_only_supported_nonsecret_selectors(self):
        template = (ROOT / 'infra/ansible/templates/environment.j2').read_text()
        # The scripts that read .deploy/environment: every key in the template must be used by one of them.
        consumer = ''.join((ROOT / 'scripts' / name).read_text() for name in ('backup.sh', 'server-maintenance.sh'))
        for key in re.findall(r'^([A-Z_]+)=', template, re.M):
            self.assertIn(key, consumer)
        self.assertNotIn('AWS_SECRET_ACCESS_KEY=', template)
