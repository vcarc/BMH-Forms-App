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
        consumer = (ROOT / 'scripts/lib/environment.sh').read_text()
        allowed = consumer.split('case "$name" in', 1)[1].split(';;', 1)[0]
        for key in re.findall(r'^([A-Z_]+)=', template, re.M):
            self.assertIn(key, allowed)
        self.assertNotIn('AWS_SECRET_ACCESS_KEY=', template)
