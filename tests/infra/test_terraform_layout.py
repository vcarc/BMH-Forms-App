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

# What staging has that production deliberately does not: the disposable server switch and its outputs.
STAGING_ONLY_VARIABLES = {"instance_enabled"}
STAGING_ONLY_OUTPUTS = {"instance_enabled"}
STAGING_ONLY_MODULE_ARGUMENTS = {"instance_enabled", "enable_lightsail_connect"}


def declared(path, kind):
    return set(re.findall(rf'(?m)^{kind} "([^"]+)"', path.read_text()))


def module_arguments(path):
    call = re.search(r'(?ms)^module "environment" \{\n(.*?)^\}', path.read_text())
    return set(re.findall(r'(?m)^  ([a-z0-9_]+)\s*=', call.group(1)))


class TestEnvironmentRootsStayInSync(unittest.TestCase):
    """Staging and production are two thin roots over one module; they must not drift apart."""

    def roots(self):
        return INFRA / "environments/staging", INFRA / "environments/prod"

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


class TestProductionIsReadyBeforeItCanBeSelected(unittest.TestCase):
    """The workflow must not offer prod until the files its scripts read for prod exist."""

    def test_prod_files_exist_once_the_workflow_offers_prod(self):
        workflow = (ROOT / ".github/workflows/infra.yml").read_text()
        options = re.search(r"environment:\n\s+type: choice\n\s+options: \[([^\]]*)\]", workflow)
        self.assertIsNotNone(options, "Could not find the environment choices in infra.yml")
        if "prod" in [name.strip() for name in options.group(1).split(",")]:
            for path in ("infra/environments/prod/terraform.tfvars.json",
                         "infra/environments/prod/.terraform.lock.hcl"):
                self.assertTrue((ROOT / path).exists(), f"{path} is read by the prod path of the CI scripts")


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


class TestEnvironmentConfiguration(unittest.TestCase):
    """terraform.tfvars.json is the reviewed configuration: every key must be a declared variable, and nothing required may be missing."""

    FROM_THE_ENVIRONMENT = {"ssh_cidrs", "https_cidrs"}  # *_ALLOWED_CIDRS repository variable, as TF_VAR_*

    def test_tfvars_match_the_declared_variables(self):
        for env in ("staging",):
            root = ROOT / "infra/environments" / env
            declared = re.findall(r'^variable "(\w+)"', (root / "variables.tf").read_text(), re.M)
            required = {name for name in declared
                        if not re.search(rf'variable "{name}" \{{[^}}]*?\n\s*default\s*=', (root / "variables.tf").read_text(), re.S)}
            keys = set(json.loads((root / "terraform.tfvars.json").read_text()))
            with self.subTest(environment=env):
                self.assertFalse(keys - set(declared), "terraform.tfvars.json sets undeclared variables")
                self.assertFalse(required - keys - self.FROM_THE_ENVIRONMENT, "required variables are not set anywhere")
                self.assertFalse(keys & self.FROM_THE_ENVIRONMENT, "the allowed CIDRs come from the repository variable, not the file")
                self.assertTrue(self.FROM_THE_ENVIRONMENT <= required, "the allowed CIDRs must have no default")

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
        # No ignored side files: a fresh checkout must be able to init and plan.
        for name in ("backend.tf", "backend.hcl", "terraform.tfvars.json"):
            self.assertFalse((root / name).exists(), f"{name} replaced by the committed configuration")

    def test_scripts_read_json_and_never_parse_terraform_files(self):
        # Machine-read values live in terraform.tfvars.json; the state bucket is computed from them, so nothing regexes HCL.
        for path in [*(ROOT / ".github/actions").rglob("*.yml"), *(ROOT / ".github/workflows").glob("*.yml")]:
            text = path.read_text()
            with self.subTest(file=path.name):
                self.assertNotIn("versions.tf", text)
                self.assertNotRegex(text, r"sed -n .*tfvars")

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
