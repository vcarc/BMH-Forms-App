"""Keep the single Terraform environment root, its values files and the staging plan policy consistent without AWS or Terraform.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "infra"
ENVIRONMENTS = INFRA / "environments"
MODULE = INFRA / "modules/environment"

class TestStagingPlanPolicy(unittest.TestCase):
    """The destroy allowlist names real module resources, so a rename cannot silently weaken or break it."""

    def test_every_allowlisted_address_exists_in_the_module(self):
        policy = json.loads((ENVIRONMENTS / "staging/plan-policy.json").read_text())
        module_text = "\n".join(path.read_text() for path in MODULE.glob("*.tf"))
        self.assertTrue(policy["disposable"])
        for entry in policy["disposable"]:
            with self.subTest(address=entry["address"]):
                match = re.fullmatch(r'module\.environment\.(\w+)\.(\w+)(?:\[(.+)\])?', entry["address"])
                self.assertIsNotNone(match, "Unexpected address shape")
                resource_type, name, key = match.groups()
                self.assertEqual(resource_type, entry["type"])
                self.assertIn(f'resource "{resource_type}" "{name}"', module_text)
                if key and key.startswith('"'):
                    self.assertRegex(module_text, rf'(?m)^\s+{re.escape(key.strip(chr(34)))}\s*=')


class TestEnvironmentConfiguration(unittest.TestCase):
    """Each environment's terraform.tfvars.json is its reviewed configuration: every key must be a declared variable, and nothing required may be missing."""

    def test_every_values_file_matches_the_declared_variables(self):
        variables = (ENVIRONMENTS / "variables.tf").read_text()
        declared = re.findall(r'^variable "(\w+)"', variables, re.M)
        # The pipeline passes `environment` as -var from the folder name, so a values file never sets it.
        required = {name for name in declared if name != "environment"
                    and not re.search(rf'variable "{name}" \{{[^}}]*?\n\s*default\s*=', variables, re.S)}
        files = sorted(ENVIRONMENTS.glob("*/terraform.tfvars.json"))
        self.assertTrue(files)
        for tfvars in files:
            keys = set(json.loads(tfvars.read_text()))
            with self.subTest(environment=tfvars.parent.name):
                self.assertFalse(keys - set(declared), "terraform.tfvars.json sets undeclared variables")
                self.assertFalse(required - keys, "required variables are not set anywhere")
                self.assertNotIn("environment", keys, "the plan step passes -var environment=<folder name>; a second copy can disagree")

    def test_an_environment_that_may_hold_real_data_states_import_existing(self):
        """Such an environment already owns its Parameter Store settings and A record; without an explicit import_existing the first apply
        would try to create them and fail half-way (they cannot be overwritten), so the first values file must say true or false."""
        for tfvars in sorted(ENVIRONMENTS.glob("*/terraform.tfvars.json")):
            values = json.loads(tfvars.read_text())
            if values.get("synthetic_data") is not True:
                with self.subTest(environment=tfvars.parent.name):
                    self.assertIsInstance(values.get("import_existing"), bool, "set import_existing to true (resources already exist) or false")

    def test_bootstrap_is_committed_configuration_with_the_literal_state_backend(self):
        root = ROOT / "infra/bootstrap"
        tfvars = (root / "terraform.tfvars").read_text()
        declared = re.findall(r'^variable "(\w+)"', (root / "variables.tf").read_text(), re.M)
        self.assertFalse(set(re.findall(r"^(\w+)\s*=", tfvars, re.M)) - set(declared), "terraform.tfvars sets undeclared variables")
        account, region, bucket = (re.search(rf'^{key}\s*=\s*"([^"]+)"', tfvars, re.M).group(1)
                                   for key in ("aws_account_id", "aws_region", "state_bucket_name"))
        backend = (root / "versions.tf").read_text()
        self.assertEqual(bucket, f"bmh-terraform-state-{account}-{region}")
        self.assertIn(f'bucket              = "{bucket}"', backend)
        self.assertIn('key                 = "bmh/bootstrap/terraform.tfstate"', backend)
        self.assertIn(f'allowed_account_ids = ["{account}"]', backend)

    def test_backend_bucket_is_the_account_state_bucket_and_the_key_comes_from_the_environment(self):
        tfvars = json.loads((ENVIRONMENTS / "staging/terraform.tfvars.json").read_text())
        account, region = tfvars["aws_account_id"], tfvars["aws_region"]
        backend = (ENVIRONMENTS / "versions.tf").read_text()
        self.assertIn(f'bucket       = "bmh-terraform-state-{account}-{region}"', backend)
        self.assertNotRegex(backend, r'(?m)^\s*key\s*=', "the state key must come from -backend-config, not the code")


if __name__ == "__main__":
    unittest.main()
