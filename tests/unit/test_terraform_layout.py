"""Keep the Terraform environment roots and the staging plan policy consistent without AWS or Terraform."""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "infra"
MODULE = INFRA / "modules/environment"

# What staging has that production deliberately does not: the disposable server switch and its outputs.
STAGING_ONLY_VARIABLES = {"instance_enabled"}
STAGING_ONLY_OUTPUTS = {"instance_enabled", "public_ip"}
STAGING_ONLY_MODULE_ARGUMENTS = {"instance_enabled", "enable_lightsail_connect"}


def declared(path, kind):
    return set(re.findall(rf'(?m)^{kind} "([^"]+)"', path.read_text()))


def module_arguments(path):
    call = re.search(r'(?ms)^module "environment" \{\n(.*?)^\}', path.read_text())
    return set(re.findall(r'(?m)^  ([a-z0-9_]+)\s*=', call.group(1)))


class TestEnvironmentRootsStayInSync(unittest.TestCase):
    """Staging and production are two thin roots over one module; they must not drift apart."""

    def roots(self):
        return INFRA / "environments/staging", INFRA / "environments/production"

    def test_variables_differ_only_by_the_staging_server_switch(self):
        staging, production = (declared(root / "variables.tf", "variable") for root in self.roots())
        self.assertEqual(staging - production, STAGING_ONLY_VARIABLES)
        self.assertEqual(production - staging, set())

    def test_outputs_differ_only_by_the_staging_server_state(self):
        staging, production = (declared(root / "outputs.tf", "output") for root in self.roots())
        self.assertEqual(staging - production, STAGING_ONLY_OUTPUTS)
        self.assertEqual(production - staging, set())

    def test_module_calls_differ_only_by_the_staging_server_inputs(self):
        staging, production = (module_arguments(root / "main.tf") for root in self.roots())
        self.assertEqual(staging - production, STAGING_ONLY_MODULE_ARGUMENTS)
        self.assertEqual(production - staging, set())

    def test_every_root_passes_only_inputs_the_module_declares(self):
        module_inputs = declared(MODULE / "variables.tf", "variable")
        for root in self.roots():
            with self.subTest(root=root.name):
                self.assertEqual(module_arguments(root / "main.tf") - module_inputs - {"source", "count", "providers"}, set())


class TestStagingPlanPolicy(unittest.TestCase):
    """The destroy allowlist names real module resources, so a rename cannot silently weaken or break it."""

    def test_every_allowlisted_address_exists_in_the_module(self):
        policy = json.loads((INFRA / "environments/staging/plan-policy.json").read_text())
        module_text = "\n".join(path.read_text() for path in MODULE.glob("*.tf"))
        self.assertTrue(policy["disposable"])
        for entry in policy["disposable"]:
            with self.subTest(address=entry["address"]):
                match = re.fullmatch(r'module\.environment\[0\]\.(\w+)\.(\w+)(?:\[(.+)\])?', entry["address"])
                self.assertIsNotNone(match, "Unexpected address shape")
                resource_type, name, key = match.groups()
                self.assertEqual(resource_type, entry["type"])
                self.assertIn(f'resource "{resource_type}" "{name}"', module_text)
                if key and key.startswith('"'):
                    self.assertRegex(module_text, rf'(?m)^\s+{re.escape(key.strip(chr(34)))}\s*=')


if __name__ == "__main__":
    unittest.main()
