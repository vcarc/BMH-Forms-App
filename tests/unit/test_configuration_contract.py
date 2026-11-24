"""Keep documented runtime inputs aligned with their consumers."""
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
