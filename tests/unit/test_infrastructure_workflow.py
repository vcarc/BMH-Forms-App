"""Guard the infrastructure workflow contract and destroy allowlist without AWS."""
import json
import os
import re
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


def load_workflow(name):
    workflow = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
    return workflow, workflow.get("on", workflow.get(True))


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestInfrastructureWorkflow(unittest.TestCase):
    """infrastructure.yml only decides what runs and when; terraform.yml and ansible.yml do the work."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("infrastructure.yml")
        self.jobs = self.workflow["jobs"]
        self.terraform, self.terraform_trigger = load_workflow("terraform.yml")
        self.terraform_jobs = self.terraform["jobs"]
        self.ansible, self.ansible_trigger = load_workflow("ansible.yml")

    def test_entry_point_is_pure_glue(self):
        self.assertEqual(list(self.jobs), ["terraform", "configure"])
        self.assertEqual([self.jobs[key]["name"] for key in self.jobs], ["Terraform", "Ansible"])
        self.assertEqual(self.jobs["terraform"]["uses"], "./.github/workflows/terraform.yml")
        self.assertEqual(self.jobs["configure"]["uses"], "./.github/workflows/ansible.yml")
        for job in self.jobs.values():
            self.assertNotIn("steps", job)
        self.assertNotIn("needs", self.jobs["terraform"])
        self.assertEqual(self.jobs["configure"]["needs"], "terraform")

    def test_dispatch_does_not_repeat_the_pull_request_checks(self):
        # infra-checks.yml gates infrastructure pull requests and runs on its own; plan and apply carry their own guards.
        self.assertNotIn("infra-checks", json.dumps(self.workflow))
        checks, trigger = load_workflow("infra-checks.yml")
        self.assertEqual(sorted(trigger), ["workflow_call", "workflow_dispatch"])
        application, _ = load_workflow("application.yml")
        self.assertEqual(application["jobs"]["infrastructure"]["uses"], "./.github/workflows/infra-checks.yml")
        self.assertIn("plan_guard", json.dumps(self.terraform_jobs["plan"]))
        for name in ("apply", "destroy"):
            self.assertIn("infra-verify-plan", json.dumps(self.terraform_jobs[name]))

    def test_dropdown_and_run_title(self):
        action = self.trigger["workflow_dispatch"]["inputs"]["action"]
        self.assertEqual(action["options"], [
            "Terraform Plan", "Terraform Apply & Ansible Configure", "Terraform Destroy", "Ansible Configure"])
        self.assertEqual(action["default"], "Terraform Plan")
        self.assertEqual(self.workflow["run-name"], "${{ inputs.environment }}: ${{ inputs.action }}")

    def test_actions_are_compared_exactly_never_parsed_from_text(self):
        for name in ("infrastructure.yml", "terraform.yml", "ansible.yml"):
            text = (ROOT / ".github/workflows" / name).read_text()
            self.assertNotIn("startsWith", text)
        self.assertEqual(self.terraform["env"]["INFRA_ACTION"], "${{ inputs.action }}")
        self.assertEqual(self.jobs["terraform"]["if"], "${{ inputs.action != 'Ansible Configure' }}")
        self.assertIn("inputs.action == 'Ansible Configure'", self.jobs["configure"]["if"])
        self.assertIn("inputs.action == 'Terraform Apply & Ansible Configure'", self.jobs["configure"]["if"])
        self.assertIn("inputs.action == 'apply'", self.terraform_jobs["apply"]["if"])
        self.assertIn("inputs.action == 'destroy'", self.terraform_jobs["destroy"]["if"])

    def test_workers_are_called_only(self):
        self.assertEqual(list(self.terraform_trigger), ["workflow_call"])
        self.assertEqual(list(self.terraform_trigger["workflow_call"]["inputs"]), ["environment", "action"])
        self.assertEqual(list(self.ansible_trigger), ["workflow_call"])
        self.assertEqual(list(self.ansible_trigger["workflow_call"]["inputs"]), ["environment"])

    def test_callers_pass_the_environment_and_grant_the_oidc_token(self):
        # A called workflow can only keep or lower the caller's permissions, so the caller must grant the OIDC token.
        for name in ("terraform", "configure"):
            self.assertEqual(self.jobs[name]["permissions"], {"contents": "read", "id-token": "write"})
            self.assertEqual(self.jobs[name]["with"]["environment"], "${{ inputs.environment }}")
        self.assertEqual(
            self.jobs["terraform"]["with"]["action"],
            "${{ inputs.action == 'Terraform Plan' && 'plan' || inputs.action == 'Terraform Apply & Ansible Configure' && 'apply' || 'destroy' }}")

    def test_configure_runs_after_an_apply_that_succeeded_or_had_nothing_to_do_and_never_after_destroy(self):
        condition = self.jobs["configure"]["if"]
        self.assertIn("needs.terraform.result == 'success'", condition)
        self.assertNotIn("destroy", condition)

    def test_job_names_and_order(self):
        self.assertEqual([self.terraform_jobs[key]["name"] for key in self.terraform_jobs], ["Plan", "Apply", "Destroy"])
        self.assertEqual(self.terraform_jobs["apply"]["needs"], "plan")
        self.assertEqual(self.terraform_jobs["destroy"]["needs"], "plan")
        self.assertEqual(self.ansible["jobs"]["configure"]["name"], "Configure server")

    def test_plan_has_no_environment_and_changes_nothing(self):
        # A job with an environment gets an environment OIDC subject, which the read-only plan role does not trust.
        self.assertNotIn("environment", self.terraform_jobs["plan"])
        self.assertNotIn("apply_plan", json.dumps(self.terraform_jobs["plan"]))

    def test_only_protected_main_jobs_mutate(self):
        for name in ("apply", "destroy"):
            self.assertEqual(self.terraform_jobs[name]["environment"], "${{ inputs.environment }}")
            self.assertIn("refs/heads/main", self.terraform_jobs[name]["if"])
        self.assertEqual(self.ansible["jobs"]["configure"]["environment"], "${{ inputs.environment }}")
        self.assertIn("refs/heads/main", self.jobs["configure"]["if"])
        # One lock per environment covers the whole run: no apply or destroy while the server is being configured.
        self.assertEqual(self.workflow["concurrency"]["group"], "${{ inputs.environment }}-host")
        self.assertFalse(self.workflow["concurrency"]["cancel-in-progress"])

    def test_apply_and_destroy_are_separate_jobs_that_never_run_each_other_s_action(self):
        self.assertNotIn("destroy", self.terraform_jobs["apply"]["if"])
        self.assertNotIn("apply", self.terraform_jobs["destroy"]["if"])
        # The hand-made parameters are checked once, at the start of Plan (before any approval), and not for a destroy.
        plan_steps = {step["name"]: step for step in self.terraform_jobs["plan"]["steps"]}
        check = plan_steps["Check the hand-made parameters exist"]
        self.assertEqual(check["if"], "${{ inputs.action != 'destroy' }}")
        names = list(plan_steps)
        self.assertLess(names.index(check["name"]), names.index("Create the plan"))
        for name in ("apply", "destroy"):
            self.assertNotIn("check_parameters", json.dumps(self.terraform_jobs[name]))
        for name in ("apply", "destroy"):
            uses = [step.get("uses") for step in self.terraform_jobs[name]["steps"]]
            self.assertIn("./.github/actions/infra-verify-plan", uses)

    def test_jobs_use_the_setup_action_and_variables_are_repository_level(self):
        for name in ("plan", "apply", "destroy"):
            uses = [step.get("uses") for step in self.terraform_jobs[name]["steps"]]
            self.assertIn("./.github/actions/infra-setup", uses)
        self.assertIn("./.github/actions/infra-setup", [step.get("uses") for step in self.ansible["jobs"]["configure"]["steps"]])
        for env in (self.terraform["env"], self.ansible["jobs"]["configure"]["env"]):
            self.assertEqual(env["ALLOWED_CIDRS"], "${{ vars.STAGING_ALLOWED_CIDRS }}")
            # The account and regions are reviewed in terraform.tfvars.json, so no repository variable can change them.
            for variable in ("AWS_ACCOUNT_ID", "AWS_REGION", "SSM_REGION"):
                self.assertNotIn(variable, env)

    def test_infrastructure_checks_are_reusable_and_aws_free(self):
        checks, trigger = load_workflow("infra-checks.yml")
        self.assertIn("workflow_call", trigger)
        self.assertEqual(checks["permissions"], {"contents": "read"})
        self.assertNotIn("id-token", json.dumps(checks))


@unittest.skipUnless(shutil.which("jq"), "Requires jq")
class TestPlanGuard(unittest.TestCase):
    """scripts/ci/terraform.sh plan_guard on saved-plan JSON, without AWS."""

    def guard(self, action, changes, environment="staging"):
        with tempfile.TemporaryDirectory(prefix="infra-policy-") as temporary:
            path = Path(temporary)
            (path / "plan.json").write_text(json.dumps({"resource_changes": changes, "variables": {
                "instance_name": {"value": "bmh-staging"},
                "dns_record": {"value": {"zone_id": "ZTEST", "name": "staging.example.test"}}}}))
            env = dict(os.environ, ENVIRONMENT=environment, INFRA_ACTION=action,
                       TF_DIR=str(ROOT / "infra/environments/staging"), RUNNER_TEMP=temporary)
            return subprocess.run(["bash", str(ROOT / "scripts/ci/terraform.sh"), "plan_guard"],
                                  env=env, capture_output=True, text=True)

    def test_create_and_plan_allow_creates_and_updates(self):
        for action in ("plan", "apply"):
            self.assertEqual(self.guard(action, [plan_change(["create"]), plan_change(["update"])]).returncode, 0)

    def test_create_and_plan_reject_deletes_and_replacements(self):
        for action in ("plan", "apply"):
            self.assertNotEqual(self.guard(action, [plan_change(["delete"])]).returncode, 0)
            self.assertNotEqual(self.guard(action, [plan_change(["delete", "create"])]).returncode, 0)

    def test_destroy_allows_only_the_expected_disposable_resource(self):
        self.assertEqual(self.guard("destroy", [plan_change(["delete"])]).returncode, 0)
        other = {"name": "other-server", "tags_all": {"Project": "BMH", "Environment": "staging"}}
        self.assertNotEqual(self.guard("destroy", [plan_change(["delete"], before=other)]).returncode, 0)
        unlisted = plan_change(["delete"], address="module.environment[0].aws_iam_policy.host[0]", type_="aws_iam_policy")
        self.assertNotEqual(self.guard("destroy", [unlisted]).returncode, 0)

    def test_production_cannot_be_destroyed(self):
        rejected = self.guard("destroy", [], environment="prod")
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
        shutil.copy(ROOT / "infra/environments/staging/terraform.tfvars.json", self.tf_dir)
        (self.temp / "bin").mkdir()
        stub = self.temp / "bin/terraform"
        stub.write_text('#!/usr/bin/env bash\n[ "$2" = output ] && cat "$FAKE_OUTPUTS" || echo "{}"\n')
        stub.chmod(0o755)
        self.env = dict(
            os.environ, ENVIRONMENT="staging", INFRA_ACTION="apply",
            TF_DIR=str(self.tf_dir), RUNNER_TEMP=str(self.temp), PLAN_DIR=str(self.temp / "plan"),
            GITHUB_ENV=str(self.temp / "env.out"), GITHUB_OUTPUT=str(self.temp / "output.out"),
            GITHUB_STEP_SUMMARY=str(self.temp / "summary.out"), AWS_ACCOUNT_ID="123456789012", AWS_REGION="us-east-1",
            ALLOWED_CIDRS="203.0.113.10/32, 198.51.100.0/24",
            GITHUB_SHA="0123456789abcdef", GITHUB_RUN_ID="1",
            PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}")
        for name in ("env.out", "output.out", "summary.out"):
            (self.temp / name).touch()

    def run_script(self, script, command, **extra):
        return subprocess.run(["bash", str(ROOT / "scripts/ci" / script), command],
                              env=dict(self.env, **extra), capture_output=True, text=True)

    def set_tfvar(self, key, value):
        path = self.tf_dir / "terraform.tfvars.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), key: value}))

    def exported(self):
        """The variables prepare hands to later steps, as name -> value."""
        pairs = (line.split("=", 1) for line in (self.temp / "env.out").read_text().splitlines() if "=" in line)
        return dict(pairs)

    def test_prepare_reads_the_environment_from_the_committed_configuration(self):
        result = self.run_script("terraform.sh", "prepare")
        self.assertEqual(result.returncode, 0, result.stderr)
        exported = self.exported()
        committed = json.loads((ROOT / "infra/environments/staging/terraform.tfvars.json").read_text())
        for name, key in (("AWS_ACCOUNT_ID", "aws_account_id"), ("AWS_REGION", "aws_region"), ("SSM_REGION", "ssm_region")):
            self.assertEqual(exported[name], committed[key])
        cidrs = '["203.0.113.10/32","198.51.100.0/24"]'
        self.assertEqual((exported["TF_VAR_ssh_cidrs"], exported["TF_VAR_https_cidrs"]), (cidrs, cidrs))
        self.assertNotIn("TF_CLI_ARGS_init", exported)
        self.assertEqual(sorted(path.name for path in self.temp.iterdir() if path.suffix in (".hcl", ".json")), [])

    def test_prepare_rejects_missing_or_invalid_allowed_cidrs(self):
        for value in ("", "not-a-cidr", "203.0.113.10", "203.0.113.10/32,;rm"):
            with self.subTest(value=value):
                self.assertNotEqual(self.run_script("terraform.sh", "prepare", ALLOWED_CIDRS=value).returncode, 0)

    def test_prepare_error_names_the_variable(self):
        for value in ("", "not-a-cidr"):
            with self.subTest(value=value):
                result = self.run_script("terraform.sh", "prepare", ALLOWED_CIDRS=value)
                self.assertIn("STAGING_ALLOWED_CIDRS", result.stderr)
        self.assertIn("repository variable", self.run_script("terraform.sh", "prepare", ALLOWED_CIDRS="").stderr)

    def test_prepare_rejects_a_configuration_that_is_not_a_json_object(self):
        (self.tf_dir / "terraform.tfvars.json").write_text("aws_account_id = 1")
        result = self.run_script("terraform.sh", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a JSON object", result.stderr)

    def test_prepare_accepts_the_empty_secret_map_and_rejects_a_bad_account_or_region(self):
        self.assertEqual(self.run_script("terraform.sh", "prepare").returncode, 0)
        for key, bad in (("aws_account_id", "abc"), ("aws_region", "mars"), ("ssm_region", "")):
            with self.subTest(key=key):
                self.setUp()
                self.set_tfvar(key, bad)
                self.assertNotEqual(self.run_script("terraform.sh", "prepare").returncode, 0)

    def test_summary_counts_replacements(self):
        (self.temp / "plan").mkdir()
        (self.temp / "plan/plan.txt").write_text("plan text <b>")
        (self.temp / "plan.json").write_text(json.dumps({"resource_changes": [
            {"change": {"actions": ["delete", "create"]}}, {"change": {"actions": ["no-op"]}}]}))
        self.assertEqual(self.run_script("terraform.sh", "plan_summary", POLICY_RESULT="failure").returncode, 0)
        summary = (self.temp / "summary.out").read_text()
        self.assertIn("1 replace", summary)
        self.assertIn("### staging: Terraform Apply", summary)
        self.assertNotIn("No infrastructure changes", summary)
        self.assertIn("Plan policy rejected", summary)
        self.assertIn("&lt;b&gt;", summary)

    def test_verify_plan_rejects_a_missing_or_foreign_plan(self):
        self.assertNotEqual(self.run_script("terraform.sh", "verify_plan").returncode, 0)
        (self.temp / "plan").mkdir()
        (self.temp / "plan/plan.tfplan").write_text("plan")
        (self.temp / "plan/metadata.json").write_text(json.dumps({"revision": "another-commit"}))
        result = self.run_script("terraform.sh", "verify_plan", GITHUB_SHA="abc", GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1",
                                 TERRAFORM_VERSION="1", GITHUB_WORKSPACE=str(ROOT), RUNNER_OS="Linux", RUNNER_ARCH="X64")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match", result.stderr)

    def host_info(self, outputs):
        (self.temp / "outputs.json").write_text(json.dumps(outputs))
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
        outputs["host_configuration"]["value"]["bmh_account_id"] = "999999999999"   # another account's state
        outputs["host_configuration"]["value"]["bmh_environment"] = "staging"
        self.assertNotEqual(self.host_info(outputs).returncode, 0)
        outputs["host_configuration"]["value"]["bmh_account_id"] = "123456789012"
        (self.temp / "output.out").write_text("")
        self.assertEqual(self.host_info(outputs).returncode, 0)
        self.assertIn("instance=bmh-staging", (self.temp / "output.out").read_text())
        configuration = json.loads((self.temp / "configuration.json").read_text())
        # Named from the account and region; test_terraform_layout checks that this is each backend's bucket.
        self.assertEqual(configuration["bmh_certificate_bucket"], "bmh-terraform-state-123456789012-us-east-1")
        self.assertEqual(configuration["bmh_certificate_region"], "us-east-1")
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
