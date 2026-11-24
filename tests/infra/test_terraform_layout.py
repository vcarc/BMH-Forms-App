"""Keep the Terraform environment roots and the staging plan policy consistent without AWS or Terraform.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "infra"
MODULE = INFRA / "modules/environment"

# What production has that staging does not: a static IP, which stays null until one is named.
PRODUCTION_ONLY_VARIABLES = {"static_ip_name"}
PRODUCTION_ONLY_MODULE_ARGUMENTS = {"static_ip_name"}


def declared(path, kind):
    return set(re.findall(rf'(?m)^{kind} "([^"]+)"', path.read_text()))


def module_arguments(path):
    call = re.search(r'(?ms)^module "environment" \{\n(.*?)^\}', path.read_text())
    return set(re.findall(r'(?m)^  ([a-z0-9_]+)\s*=', call.group(1)))


class TestEnvironmentRootsStayInSync(unittest.TestCase):
    """Staging and production are two thin roots over one module; they must not drift apart."""

    def roots(self):
        return INFRA / "environments/staging", INFRA / "environments/prod"

    def test_the_roots_differ_only_by_the_static_ip(self):
        staging_root, production_root = self.roots()
        for what, read, production_only in (
                ("variables", lambda root: declared(root / "variables.tf", "variable"), PRODUCTION_ONLY_VARIABLES),
                ("outputs", lambda root: declared(root / "outputs.tf", "output"), set()),
                ("module arguments", lambda root: module_arguments(root / "main.tf"), PRODUCTION_ONLY_MODULE_ARGUMENTS)):
            with self.subTest(what=what):
                staging, production = read(staging_root), read(production_root)
                self.assertEqual(production - staging, production_only)
                self.assertEqual(staging - production, set())


class TestStagingPlanPolicy(unittest.TestCase):
    """The destroy allowlist names real module resources, so a rename cannot silently weaken or break it."""

    def test_every_allowlisted_address_exists_in_the_module(self):
        policy = json.loads((INFRA / "environments/staging/plan-policy.json").read_text())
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
    """terraform.tfvars.json is the reviewed configuration: every key must be a declared variable, and nothing required may be missing."""

    def test_tfvars_match_the_declared_variables(self):
        for tfvars in sorted((ROOT / "infra/environments").glob("*/terraform.tfvars.json")):
            root = tfvars.parent
            env = root.name
            declared = re.findall(r'^variable "(\w+)"', (root / "variables.tf").read_text(), re.M)
            required = {name for name in declared
                        if not re.search(rf'variable "{name}" \{{[^}}]*?\n\s*default\s*=', (root / "variables.tf").read_text(), re.S)}
            keys = set(json.loads((root / "terraform.tfvars.json").read_text()))
            with self.subTest(environment=env):
                self.assertFalse(keys - set(declared), "terraform.tfvars.json sets undeclared variables")
                self.assertFalse(required - keys, "required variables are not set anywhere")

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

    def test_synthetic_data_is_the_same_in_each_environment_and_in_the_bootstrap(self):
        provisioning = re.search(r"(?ms)^provisioning\s*=\s*\{\n(.*?)^\}", (INFRA / "bootstrap/terraform.tfvars").read_text()).group(1)
        for path in sorted((INFRA / "environments").glob("*/terraform.tfvars.json")):
            env = path.parent.name
            entry = re.search(rf"(?ms)^  {env}\s*=\s*\{{(.*?)^  \}}", provisioning)
            self.assertIsNotNone(entry, f"{env} is not provisioned in the bootstrap")
            in_bootstrap = re.search(r"(?m)^\s*synthetic_data\s*=\s*(true|false)\s*$", entry.group(1))
            with self.subTest(environment=env):
                self.assertEqual(json.loads(path.read_text()).get("synthetic_data", False),
                                 in_bootstrap is not None and in_bootstrap.group(1) == "true")

    def test_backend_bucket_is_the_account_state_bucket_named_in_the_configuration(self):
        tfvars = json.loads((ROOT / "infra/environments/staging/terraform.tfvars.json").read_text())
        account, region = tfvars["aws_account_id"], tfvars["aws_region"]
        for env in ("staging", "prod"):
            backend = (ROOT / "infra/environments" / env / "versions.tf").read_text()
            with self.subTest(environment=env):
                self.assertIn(f'bucket       = "bmh-terraform-state-{account}-{region}"', backend)
                self.assertIn(f'key          = "bmh/{env}/terraform.tfstate"', backend)


if __name__ == "__main__":
    unittest.main()
