"""Guard the infrastructure workflow contract and destroy allowlist without AWS."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[2]
try:
    import yaml
except ImportError:
    yaml = None


def plan_change(actions, address="module.environment[0].aws_lightsail_instance.staging[0]",
                type_="aws_lightsail_instance", before=None):
    return {"address": address, "type": type_, "mode": "managed",
            "change": {"actions": actions, "before": before or {
                "name": "bmh-staging", "tags_all": {"Project": "BMH", "Environment": "staging"}}}}


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestInfrastructureWorkflow(unittest.TestCase):
    """The contracts that keep plan, apply and configure safe."""

    def setUp(self):
        self.workflow = yaml.safe_load((ROOT / ".github/workflows/infrastructure.yml").read_text())
        self.jobs = self.workflow["jobs"]

    def test_job_order_and_labels(self):
        self.assertEqual([self.jobs[key]["name"] for key in ("checks", "plan", "apply", "configure")],
                         ["1 · Checks", "2 · Plan", "3 · Apply", "4 · Configure server"])
        self.assertEqual(self.jobs["plan"]["needs"], "checks")
        self.assertEqual(self.jobs["apply"]["needs"], "plan")
        self.assertEqual(self.jobs["configure"]["needs"], ["checks", "plan", "apply"])

    def test_plan_has_no_environment_and_changes_nothing(self):
        # A job with an environment gets an environment OIDC subject, which the read-only plan role does not trust.
        self.assertNotIn("environment", self.jobs["plan"])
        self.assertNotIn("apply_plan", json.dumps(self.jobs["plan"]))

    def test_only_protected_main_jobs_mutate(self):
        for name in ("apply", "configure"):
            self.assertEqual(self.jobs[name]["environment"], "${{ inputs.environment }}")
            self.assertIn("refs/heads/main", self.jobs[name]["if"])
        self.assertEqual(self.workflow["concurrency"]["group"], "${{ inputs.environment }}-host")
        self.assertFalse(self.workflow["concurrency"]["cancel-in-progress"])

    def test_jobs_use_the_setup_action_and_variables_are_repository_level(self):
        for name in ("plan", "apply", "configure"):
            uses = [step.get("uses") for step in self.jobs[name]["steps"]]
            self.assertIn("./.github/actions/infra-setup", uses)
        env = self.workflow["env"]
        for variable in ("AWS_ACCOUNT_ID", "AWS_REGION", "SSM_REGION"):
            self.assertEqual(env[variable], "${{ vars.%s }}" % variable)

    def test_infrastructure_checks_are_reusable_and_aws_free(self):
        checks = yaml.safe_load((ROOT / ".github/workflows/infra-checks.yml").read_text())
        trigger = checks.get("on", checks.get(True))
        self.assertIn("workflow_call", trigger)
        self.assertEqual(checks["permissions"], {"contents": "read"})
        self.assertNotIn("id-token", json.dumps(checks))


@unittest.skipUnless(shutil.which("jq"), "Requires jq")
class TestPlanGuard(unittest.TestCase):
    """scripts/ci/terraform.sh plan_guard on saved-plan JSON, without AWS."""

    def guard(self, action, changes, environment="staging"):
        with tempfile.TemporaryDirectory(prefix="infra-policy-") as temporary:
            path = Path(temporary)
            (path / "plan.json").write_text(json.dumps({"resource_changes": changes}))
            (path / "infra-inputs.json").write_text(json.dumps({
                "instance_name": "bmh-staging", "dns_record": {"zone_id": "ZTEST", "name": "staging.example.test"}}))
            env = dict(os.environ, ENVIRONMENT=environment, AWS_ENV_NAME="staging", INFRA_ACTION=action,
                       TF_DIR=str(ROOT / "infra/environments/staging"), RUNNER_TEMP=temporary)
            return subprocess.run(["bash", str(ROOT / "scripts/ci/terraform.sh"), "plan_guard"],
                                  env=env, capture_output=True, text=True)

    def test_create_and_plan_allow_creates_and_updates(self):
        for action in ("plan", "create"):
            self.assertEqual(self.guard(action, [plan_change(["create"]), plan_change(["update"])]).returncode, 0)

    def test_create_and_plan_reject_deletes_and_replacements(self):
        for action in ("plan", "create"):
            self.assertNotEqual(self.guard(action, [plan_change(["delete"])]).returncode, 0)
            self.assertNotEqual(self.guard(action, [plan_change(["delete", "create"])]).returncode, 0)

    def test_destroy_allows_only_the_expected_disposable_resource(self):
        self.assertEqual(self.guard("destroy", [plan_change(["delete"])]).returncode, 0)
        other = {"name": "other-server", "tags_all": {"Project": "BMH", "Environment": "staging"}}
        self.assertNotEqual(self.guard("destroy", [plan_change(["delete"], before=other)]).returncode, 0)
        unlisted = plan_change(["delete"], address="module.environment[0].aws_iam_policy.host[0]", type_="aws_iam_policy")
        self.assertNotEqual(self.guard("destroy", [unlisted]).returncode, 0)

    def test_production_cannot_be_destroyed(self):
        rejected = self.guard("destroy", [], environment="production")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Production cannot be destroyed", rejected.stderr)


@unittest.skipUnless(shutil.which("jq"), "Requires jq")
class TestInfrastructureScripts(unittest.TestCase):
    """prepare, plan_summary, verify_plan and host_info without AWS; Terraform is a stub."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="infra-scripts-")
        self.addCleanup(self.directory.cleanup)
        self.temp = Path(self.directory.name)
        self.tf_dir = self.temp / "env"
        self.tf_dir.mkdir()
        shutil.copy(ROOT / "infra/environments/staging/environment.tfvars.json", self.tf_dir)
        (self.temp / "bin").mkdir()
        stub = self.temp / "bin/terraform"
        stub.write_text('#!/usr/bin/env bash\n[ "$2" = output ] && cat "$FAKE_OUTPUTS" || echo "{}"\n')
        stub.chmod(0o755)
        self.env = dict(
            os.environ, ENVIRONMENT="staging", AWS_ENV_NAME="staging", INFRA_ACTION="create",
            TF_DIR=str(self.tf_dir), RUNNER_TEMP=str(self.temp), PLAN_DIR=str(self.temp / "plan"),
            GITHUB_ENV=str(self.temp / "env.out"), GITHUB_OUTPUT=str(self.temp / "output.out"),
            GITHUB_STEP_SUMMARY=str(self.temp / "summary.out"), AWS_ACCOUNT_ID="123456789012",
            AWS_REGION="us-east-1", SSM_REGION="sa-east-1", TF_STATE_BUCKET="bucket", TF_STATE_REGION="us-east-1",
            GITHUB_SHA="0123456789abcdef", GITHUB_RUN_ID="1",
            PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}")
        for name in ("env.out", "output.out", "summary.out"):
            (self.temp / name).touch()

    def run_script(self, script, command, **extra):
        return subprocess.run(["bash", str(ROOT / "scripts/ci" / script), command],
                              env=dict(self.env, **extra), capture_output=True, text=True)

    def edit_configuration(self, change):
        path = self.tf_dir / "environment.tfvars.json"
        configuration = json.loads(path.read_text())
        change(configuration)
        path.write_text(json.dumps(configuration))

    def test_prepare_writes_inputs_and_backend(self):
        result = self.run_script("terraform.sh", "prepare")
        self.assertEqual(result.returncode, 0, result.stderr)
        backend = (self.temp / "backend.hcl").read_text()
        self.assertIn('key = "bmh/staging/terraform.tfstate"', backend)
        self.assertIn('bucket = "bmh-terraform-state-123456789012-us-east-1"', backend)
        inputs = json.loads((self.temp / "infra-inputs.json").read_text())
        self.assertEqual(inputs["aws_account_id"], "123456789012")
        self.assertTrue(inputs["permissions_boundaries"]["host"].startswith("arn:aws:iam::123456789012:policy/"))

    def test_prepare_accepts_an_environment_without_boundaries(self):
        self.edit_configuration(lambda configuration: configuration.pop("permissions_boundaries"))
        self.assertEqual(self.run_script("terraform.sh", "prepare").returncode, 0)

    def test_prepare_rejects_unsafe_configuration_and_settings(self):
        rejected = (
            lambda configuration: configuration.update(secret_values={"db-password": "x"}),
            lambda configuration: configuration.update(host_user_name="bmh-app-other"),
            lambda configuration: configuration.update(aws_account_id="1"),
        )
        for change in rejected:
            with self.subTest(change=change):
                self.setUp()
                self.edit_configuration(change)
                self.assertNotEqual(self.run_script("terraform.sh", "prepare").returncode, 0)
        self.assertNotEqual(self.run_script("terraform.sh", "prepare", AWS_ACCOUNT_ID="abc").returncode, 0)

    def test_summary_counts_replacements(self):
        (self.temp / "plan").mkdir()
        (self.temp / "plan/plan.txt").write_text("plan text <b>")
        (self.temp / "plan.json").write_text(json.dumps({"resource_changes": [
            {"change": {"actions": ["delete", "create"]}}, {"change": {"actions": ["no-op"]}}]}))
        self.assertEqual(self.run_script("terraform.sh", "plan_summary", POLICY_RESULT="failure").returncode, 0)
        summary = (self.temp / "summary.out").read_text()
        self.assertIn("1 replace", summary)
        self.assertNotIn("No infrastructure changes", summary)
        self.assertIn("Plan policy rejected", summary)
        self.assertIn("&lt;b&gt;", summary)

    def test_verify_plan_rejects_a_missing_or_foreign_plan(self):
        self.assertNotEqual(self.run_script("terraform.sh", "verify_plan").returncode, 0)
        (self.temp / "plan").mkdir()
        (self.temp / "plan/plan.tfplan").write_text("plan")
        (self.temp / "plan/metadata.json").write_text(json.dumps({"revision": "another-commit"}))
        (self.temp / "infra-inputs.json").write_text("{}")
        (self.temp / "backend.hcl").write_text("")
        result = self.run_script("terraform.sh", "verify_plan", GITHUB_SHA="abc", GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1",
                                 TERRAFORM_VERSION="1", GITHUB_WORKSPACE=str(ROOT), RUNNER_OS="Linux", RUNNER_ARCH="X64")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match", result.stderr)

    def host_info(self, outputs):
        (self.temp / "outputs.json").write_text(json.dumps(outputs))
        (self.temp / "infra-inputs.json").write_text(json.dumps({
            "aws_account_id": "123456789012", "instance_name": "bmh-staging", "app_parameters": {"domain": "staging.example.test"}}))
        return self.run_script("host.sh", "host_info", FAKE_OUTPUTS=str(self.temp / "outputs.json"))

    def test_host_info_treats_an_unapplied_environment_as_having_no_host(self):
        for outputs in ({}, {"instance_enabled": {"value": False}}):
            (self.temp / "output.out").write_text("")
            self.assertEqual(self.host_info(outputs).returncode, 0)
            self.assertIn("active=false", (self.temp / "output.out").read_text())

    def test_host_info_rejects_a_host_that_is_not_this_environment(self):
        outputs = {"instance_enabled": {"value": True}, "instance_name": {"value": "bmh-staging"},
                   "domain": {"value": "staging.example.test."},
                   "host_configuration": {"value": {"bmh_environment": "prod", "bmh_account_id": "123456789012", "bmh_region": "us-east-1"}}}
        self.assertNotEqual(self.host_info(outputs).returncode, 0)
        outputs["host_configuration"]["value"]["bmh_environment"] = "staging"
        (self.temp / "output.out").write_text("")
        self.assertEqual(self.host_info(outputs).returncode, 0)
        self.assertIn("instance=bmh-staging", (self.temp / "output.out").read_text())
        self.assertNotEqual(self.host_info({"instance_enabled": {"value": "yes"}}).returncode, 0)


class TestCertificateArchive(unittest.TestCase):
    def test_restore_checks_paths_and_preserves_private_key_permissions(self):
        import io
        import tarfile
        with tempfile.TemporaryDirectory(prefix="bmh-certificate-test-") as temporary:
            destination = Path(temporary) / "app/nginx/ssl"
            program = (ROOT / "infra/ansible/templates/certificates.py.j2").read_text()
            program = program.replace("/opt/bmh-forms-app/nginx/ssl", str(destination))
            program = program.replace("pwd.getpwnam('ubuntu')", "pwd.getpwuid(os.getuid())")

            def archive(unsafe=False):
                data = io.BytesIO()
                with tarfile.open(fileobj=data, mode="w:gz") as stream:
                    if unsafe:
                        member = tarfile.TarInfo("../outside")
                        member.size = 1
                        stream.addfile(member, io.BytesIO(b"x"))
                    else:
                        for name, value in (("archive/staging.example.test/fullchain1.pem", b"certificate"),
                                            ("archive/staging.example.test/privkey1.pem", b"private key")):
                            member = tarfile.TarInfo(name)
                            member.size = len(value)
                            member.mode = 0o600
                            stream.addfile(member, io.BytesIO(value))
                        for name, target in (("live/staging.example.test/fullchain.pem", "../../archive/staging.example.test/fullchain1.pem"),
                                             ("live/staging.example.test/privkey.pem", "../../archive/staging.example.test/privkey1.pem"),
                                             ("cert.pem", "live/staging.example.test/fullchain.pem"),
                                             ("key.pem", "live/staging.example.test/privkey.pem")):
                            member = tarfile.TarInfo(name)
                            member.type = tarfile.SYMTYPE
                            member.linkname = target
                            stream.addfile(member)
                return data.getvalue()

            restored = subprocess.run(["python3", "-c", program, "restore", "staging.example.test"],
                                      input=archive(), capture_output=True)
            self.assertEqual(restored.returncode, 0, restored.stderr)
            self.assertEqual((destination / "key.pem").read_bytes(), b"private key")
            self.assertEqual((destination / "key.pem").stat().st_mode & 0o777, 0o600)
            saved = subprocess.run(["python3", "-c", program, "save", "staging.example.test"],
                                   capture_output=True)
            self.assertEqual(saved.returncode, 0, saved.stderr)
            with tarfile.open(fileobj=io.BytesIO(saved.stdout), mode="r:gz") as stream:
                self.assertTrue(any(member.name.endswith("privkey1.pem") for member in stream))
            rejected = subprocess.run(["python3", "-c", program, "restore", "staging.example.test"],
                                      input=archive(unsafe=True), capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertFalse((destination.parent / "outside").exists())
