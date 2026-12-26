"""Keep the two Terraform environment roots, the shared module and the bootstrap inputs consistent without AWS or Terraform.

Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "infra"
ENVIRONMENTS = INFRA / "environments"
MODULE = INFRA / "modules/environment"
BOOTSTRAP = INFRA / "bootstrap"


def read(*parts):
    return Path(*parts).read_text()


def module_text():
    return "\n".join(path.read_text() for path in sorted(MODULE.glob("*.tf")))


class TestEnvironmentRoots(unittest.TestCase):
    """Staging and prod are two roots with their own state; each states its own values, and nothing reads them from a file."""

    def test_the_environments_folder_holds_exactly_the_two_roots(self):
        self.assertEqual(sorted(path.name for path in ENVIRONMENTS.iterdir() if path.is_dir()), ["prod", "staging"])
        self.assertEqual([path.name for path in ENVIRONMENTS.iterdir() if path.is_file()], [])

    def test_each_root_has_its_own_literal_state_key_and_tags(self):
        for environment in ("staging", "prod"):
            root = ENVIRONMENTS / environment
            with self.subTest(environment=environment):
                self.assertIn(f'key          = "bmh/{environment}/terraform.tfstate"', read(root, "versions.tf"))
                self.assertEqual(read(root, "providers.tf").count(f'Environment = "{environment}"'), 2)
                self.assertIn(f'environment              = "{environment}"', read(root, "main.tf"))
                self.assertTrue((root / ".terraform.lock.hcl").exists())
                self.assertEqual(sorted(path.name for path in root.glob("*.tfvars*")), [], "a root states its values in main.tf, not in a values file")

    def test_both_roots_use_the_account_state_bucket_and_the_bootstrap_account(self):
        tfvars = read(BOOTSTRAP, "terraform.tfvars")
        account, region, bucket = (re.search(rf'^{key}\s*=\s*"([^"]+)"', tfvars, re.M).group(1) for key in ("aws_account_id", "aws_region", "state_bucket_name"))
        self.assertEqual(bucket, f"bmh-terraform-state-{account}-{region}")
        for environment in ("staging", "prod"):
            root = ENVIRONMENTS / environment
            with self.subTest(environment=environment):
                self.assertIn(f'bucket       = "{bucket}"', read(root, "versions.tf"))
                self.assertEqual(read(root, "providers.tf").count(f'allowed_account_ids = ["{account}"]'), 2)

    def test_the_two_roots_differ_only_where_the_environments_really_differ(self):
        staging, prod = read(ENVIRONMENTS, "staging/main.tf"), read(ENVIRONMENTS, "prod/main.tf")
        # Staging is open only to the addresses a person keeps in Parameter Store and is disposable.
        self.assertIn('name     = "/bmh/staging/allowed-cidrs"', staging)
        self.assertIn("force_destroy            = true", staging)
        # Prod is public with the browser SSH client only, and its backups are never deleted with the bucket.
        self.assertIn("ssh_cidrs                = []", prod)
        self.assertIn('https_cidrs              = ["0.0.0.0/0"]', prod)
        self.assertIn("force_destroy            = false", prod)
        self.assertNotIn("allowed-cidrs", prod)
        # Prod keeps the live server's address and DNS record untouched until they are moved by hand.
        self.assertNotIn("dns_record", prod)
        self.assertNotIn("static_ip_name", prod)

    def test_staging_declares_the_same_dns_record_as_the_bootstrap_grants(self):
        """The record is written twice (the root creates it, the bootstrap lets the apply role change it); a drift would deny the apply."""
        root = read(ENVIRONMENTS, "staging/main.tf")
        declared = re.search(r'domain\s*=\s*"([^"]+)"\s*dns_record = \{\s*zone_id = "([^"]+)"', root)
        granted = re.search(r'staging = \{\s*dns_record = \{ zone_id = "([^"]+)", name = "([^"]+)" \}', read(BOOTSTRAP, "terraform.tfvars"))
        self.assertIsNotNone(declared)
        self.assertIsNotNone(granted)
        # The root declares (domain, zone); the bootstrap grants (zone, name): the same two values.
        self.assertEqual((declared.group(2), declared.group(1)), granted.groups())


class TestStagingCanBeDestroyedAndProdCannot(unittest.TestCase):
    """A plain terraform destroy must be able to remove everything Terraform created in staging, while prod keeps its protections."""

    def test_the_module_has_no_prevent_destroy_that_would_block_a_staging_destroy(self):
        self.assertNotIn("prevent_destroy", module_text())

    def test_the_backup_bucket_is_deleted_with_its_backups_only_when_the_environment_says_so(self):
        text = module_text()
        self.assertRegex(text, r"force_destroy\s*=\s*var\.force_destroy")
        variable = re.search(r'variable "force_destroy" \{(.*?)\n\}', text, re.S).group(1)
        self.assertNotIn("default", variable, "every root must state force_destroy; a forgotten value must not decide it")

    def test_the_backup_bucket_name_is_derived_the_same_way_in_the_module_and_in_the_bootstrap_policies(self):
        """Bootstrap's IAM policies name the bucket by its derived name, so both derivations must agree, including the account-regional suffix."""
        module = module_text()
        self.assertIn('bucket_namespace = "account-regional"', module)
        module_name = re.search(r'backup_bucket_name = "([^"]+)"', module).group(1)
        bootstrap_name = re.search(r'bucket\s+= "(bmh-\$\{environment\}-backups[^"]+)"', read(BOOTSTRAP, "provisioning.tf")).group(1)

        def normalise(name):
            name = re.sub(r"^\$\{local\.name_prefix\}|^bmh-\$\{environment\}", "<prefix>", name)
            return re.sub(r"\$\{[^}]*account[^}]*\}", "<account>", name).replace("${var.aws_region}", "<region>")

        self.assertEqual(normalise(module_name), "<prefix>-backups-<account>-<region>-an")
        self.assertEqual(normalise(module_name), normalise(bootstrap_name))

    def test_the_alert_recipient_stays_a_sensitive_value_in_every_plan(self):
        """Terraform hides a value read with .value as (sensitive value) in the plan and the run summary; insecure_value would print the address."""
        text = module_text()
        self.assertIn("endpoint  = data.aws_ssm_parameter.alert_recipient.value", text)
        self.assertNotIn("alert_recipient.insecure_value", text)

    def test_the_module_has_no_switch_that_keeps_part_of_an_environment_alive(self):
        text = module_text()
        for gone in ("instance_enabled", "synthetic_data", "import_existing"):
            self.assertNotIn(gone, text)
            for root in ("staging", "prod"):
                self.assertNotIn(gone, read(ENVIRONMENTS, root, "main.tf"))

    def test_no_moved_or_import_block_is_left_in_the_code(self):
        for path in list(ENVIRONMENTS.glob("*/*.tf")) + list(MODULE.glob("*.tf")):
            with self.subTest(path=path.name):
                self.assertNotRegex(path.read_text(), r"(?m)^(moved|import|removed)\s*\{")

    def test_the_bootstrap_allocates_a_static_ip_normally_and_never_destroys_it(self):
        """An import block would need the address to exist already, so a new environment could not get one; an existing one is imported by hand."""
        for path in BOOTSTRAP.glob("*.tf"):
            with self.subTest(path=path.name):
                self.assertNotRegex(path.read_text(), r"(?m)^import\s*\{")
        self.assertRegex(read(BOOTSTRAP, "provisioning.tf"), r'resource "aws_lightsail_static_ip" "environment" \{[^}]*prevent_destroy = true')

    def test_the_bootstrap_gives_only_staging_a_destroy_policy_and_names_every_resource(self):
        text = read(BOOTSTRAP, "provisioning.tf")
        self.assertIn('setintersection(local.infrastructure_roles, toset(["staging"]))', text)
        policy = text[text.index('resource "aws_iam_role_policy" "staging_destroy"'):]
        self.assertIn('"ssm:DeleteParameter"', policy)
        self.assertNotIn("ssm:DeleteParameters", policy)
        for name in ("db-user", "domain", "bucket", "region"):
            self.assertIn(f'"{name}"', policy)
        self.assertNotIn("alert-recipient", policy)


class TestBootstrapInputs(unittest.TestCase):
    def test_bootstrap_is_committed_configuration_with_the_literal_state_backend(self):
        tfvars = read(BOOTSTRAP, "terraform.tfvars")
        declared = re.findall(r'^variable "(\w+)"', read(BOOTSTRAP, "variables.tf"), re.M)
        self.assertFalse(set(re.findall(r"^(\w+)\s*=", tfvars, re.M)) - set(declared), "terraform.tfvars sets undeclared variables")
        account, region, bucket = (re.search(rf'^{key}\s*=\s*"([^"]+)"', tfvars, re.M).group(1)
                                   for key in ("aws_account_id", "aws_region", "state_bucket_name"))
        backend = read(BOOTSTRAP, "versions.tf")
        self.assertEqual(bucket, f"bmh-terraform-state-{account}-{region}")
        self.assertIn(f'bucket              = "{bucket}"', backend)
        self.assertIn('key                 = "bmh/bootstrap/terraform.tfstate"', backend)
        self.assertIn(f'allowed_account_ids = ["{account}"]', backend)

    def test_the_bootstrap_reads_no_file_from_the_environment_roots(self):
        for path in BOOTSTRAP.glob("*.tf"):
            with self.subTest(path=path.name):
                text = path.read_text()
                for gone in ("tfvars.json", "environments_directory", "synthetic_data", "environment_values"):
                    self.assertNotIn(gone, text)

    def test_the_create_secrets_playbook_uses_the_same_account_and_region_as_the_roots(self):
        playbook = read(INFRA, "ansible/create-secrets.yml")
        account = re.search(r"bmh_account_id: '(\d{12})'", playbook).group(1)
        region = re.search(r"bmh_ssm_region: (\S+)", playbook).group(1)
        self.assertIn(f'allowed_account_ids = ["{account}"]', read(ENVIRONMENTS, "prod/providers.tf"))
        self.assertIn(f'region              = "{region}"', read(ENVIRONMENTS, "prod/providers.tf"))


if __name__ == "__main__":
    unittest.main()
