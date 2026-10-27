"""Keep documented runtime inputs and host selectors aligned with their consumers."""
import ast
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestConfigurationContract(unittest.TestCase):
    def test_production_parameters_are_documented_and_provisioned(self):
        tree = ast.parse((ROOT / 'app/parameter_store.py').read_text())
        parameters = next(ast.literal_eval(node.value) for node in tree.body
                          if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'PARAMETERS' for t in node.targets))
        example = (ROOT / '.env.example').read_text()
        commissioning = (ROOT / 'scripts/setup_credentials.py').read_text()
        # AWS_ACCESS_KEY/AWS_SECRET_KEY are Flask aliases for runtime AWS credentials, not dotenv inputs.
        aliases = {'AWS_ACCESS_KEY', 'AWS_SECRET_KEY'}
        for key, suffix, _, _ in parameters:
            if key in aliases:
                continue
            self.assertRegex(example, r'(?m)^#?\s*' + re.escape(key) + '=', key + ' needs documentation')
            self.assertIn(repr(suffix), commissioning, suffix + ' needs host provisioning support')

    def test_host_template_uses_only_supported_nonsecret_selectors(self):
        template = (ROOT / 'infra/ansible/templates/environment.j2').read_text()
        consumer = (ROOT / 'scripts/lib/environment.sh').read_text()
        allowed = consumer.split('case "$name" in', 1)[1].split(';;', 1)[0]
        for key in re.findall(r'^([A-Z_]+)=', template, re.M):
            self.assertIn(key, allowed)
        self.assertNotIn('AWS_SECRET_ACCESS_KEY=', template)
