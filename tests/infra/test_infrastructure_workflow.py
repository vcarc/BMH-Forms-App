"""Guard the Infra - Terraform workflow contract and destroy allowlist without AWS.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

from tests.infra.gh_expressions import evaluate_if, interpolate, job_runs

ROOT = Path(__file__).resolve().parents[2]


def plan_change(actions, address="module.environment.aws_lightsail_instance.app[0]",
                type_="aws_lightsail_instance", before=None):
    return {"address": address, "type": type_, "mode": "managed",
            "change": {"actions": actions, "before": before or {
                "name": "bmh-staging", "tags_all": {"Project": "BMH", "Environment": "staging"}}}}


def load_workflow(name):
    workflow = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
    return workflow, workflow.get("on", workflow.get(True))


class TestInfrastructureWorkflow(unittest.TestCase):
    """infra.yml is the only Terraform workflow: run by hand or called by CD. CD does the Ansible work."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("infra.yml")
        self.jobs = self.workflow["jobs"]

    def test_apply_runs_after_the_plan(self):
        """Structural only: GitHub's own job graph (needs) cannot be run locally."""
        self.assertEqual(self.jobs["apply"]["needs"], "plan")

    def test_the_oidc_token_is_granted_per_job_only(self):
        """Structural only: GitHub's token permissions exist only on its runners; this guards the least-privilege security rule."""
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        for job in self.jobs.values():
            self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write"})

    def test_plan_has_no_environment_and_changes_nothing(self):
        """Structural only: a GitHub Environment's OIDC subject exists only on GitHub; this guards the read-only plan role."""
        # A job with an environment gets an environment OIDC subject, which the read-only plan role does not trust.
        plan = self.jobs["plan"]
        self.assertNotIn("environment", plan)
        self.assertNotIn('terraform -chdir="$TF_ROOT" apply', json.dumps(plan))

    def test_the_plan_policy_checks_the_plan_file_before_anything_else_uses_it(self):
        """Structural only: GitHub runs steps in file order, and the policy script itself is tested in TestPlanPolicy."""
        steps = {step["name"]: step for step in self.jobs["plan"]["steps"]}
        order = ["Create the Terraform plan file", "Check the plan against the plan policy", "Show the plan on the run page"]
        self.assertEqual([name for name in steps if name in order], order)

    def test_apply_job_applies_the_saved_plan_from_main_only(self):
        """Structural only: GitHub's environment gating cannot be run locally; this guards the protected apply."""
        apply = self.jobs["apply"]
        self.assertEqual(apply["environment"], "${{ inputs.environment }}")

    def test_ci_grants_no_write_permission_and_no_cloud_token(self):
        """Structural only: GitHub's token permissions cannot be run locally; this guards the least-privilege security rule."""
        ci, _ = load_workflow("ci.yml")
        granted = [ci.get("permissions", {})] + [job.get("permissions", {}) for job in ci["jobs"].values()]
        for permissions in granted:
            self.assertNotIn("write", permissions.values())
            self.assertNotIn("id-token", permissions)

    def test_changed_files_select_the_app_recovery_and_visual_jobs(self):
        ci, _ = load_workflow("ci.yml")
        step = ci["jobs"]["changes"]["steps"][0]
        self.assertEqual(step["with"]["predicate-quantifier"], "some-with-excludes")
        filters = yaml.safe_load(step["with"]["filters"])
        self.assertEqual(set(filters), {"app", "recovery", "visual"})

        def matches(rules, path):
            def regex(rule):
                glob = re.escape(rule.lstrip("!")).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
                return re.fullmatch(glob, path) is not None
            included = any(regex(rule) for rule in rules if not rule.startswith("!"))
            return included and not any(regex(rule) for rule in rules if rule.startswith("!"))

        def selected(group, *paths):
            return any(matches(filters[group], p) for p in paths)

        # Infrastructure, its scripts and its tests, and documentation do not need the app jobs; unknown files do.
        app_table = [
            (["docs/TESTING.md", "README.md"], False), ([], False), (["docs/AWS_SETUP.md"], False),
            (["infra/README.md"], False), (["infra/modules/environment/main.tf"], False),
            (["infra/ansible/tasks/https.yml"], False), (["infra/ansible/templates/environment.j2"], False),
            (["scripts/ci/publish_images.py"], False), (["scripts/ci/acceptance.py"], False),
            (["tests/infra/test_publish_images.py"], False), (["tests/infra/test_new_check.py"], False),
            ([".github/workflows/infra.yml"], False), ([".github/actions/ssh-access/action.yml"], False),
            ([".github/actions/infra-setup/action.yml"], False),
            (["app/models.py"], True), (["tests/unit/test_backup_scripts.py"], True), (["Dockerfile"], True),
            (["scripts/deploy.sh"], True), (["deploy/systemd/bmh-backup@.service"], True), (["versions.env"], True),
            (["requirements/base.txt"], True), ([".dockerignore"], True), (["somewhere/unknown.txt"], True),
            ([".github/workflows/ci.yml"], True), ([".github/actions/bake/action.yml"], True),
            (["app/models.py", "infra/README.md"], True),
        ]
        for paths, app in app_table:
            with self.subTest(group="app", paths=paths):
                self.assertEqual(selected("app", *paths), app)

        # The two long jobs run only for what they exercise: a feature or test change skips Recovery, a script or compose change skips Visual.
        long_jobs = [
            (["app/blueprints/forms/routes.py"], False, True), (["app/templates/base.html"], False, True),
            (["tests/unit/test_something.py"], False, False), (["scripts/deploy.sh"], True, False),
            (["docker-compose.prod.yml"], True, False), (["app/models.py"], True, True),
            (["migrations/versions/x.py"], True, False), (["Dockerfile"], True, True),
            ([".dockerignore"], True, True), (["requirements/base.txt"], True, True),
            (["requirements/prod.txt"], True, True), ([".github/workflows/ci.yml"], True, True),
            (["infra/ansible/tasks/https.yml"], False, False), (["infra/ansible/templates/environment.j2"], False, False),
            (["docs/TESTING.md"], False, False),
        ]
        for paths, recovery, visual in long_jobs:
            with self.subTest(group="recovery and visual", paths=paths):
                self.assertEqual((selected("recovery", *paths), selected("visual", *paths)), (recovery, visual))
        for name in ("recovery", "visual"):
            self.assertIn(f"needs.changes.outputs.{name} == 'true'", ci["jobs"][name]["if"])
            self.assertIn("needs.changes.outputs.app == 'true'", ci["jobs"][name]["if"])
        outputs = ci["jobs"]["changes"]["outputs"]
        self.assertEqual(set(outputs), {"app", "recovery", "visual"})
        for value in outputs.values():
            self.assertIn("github.event_name == 'workflow_dispatch'", value)

    def test_infra_checks_run_on_every_pull_request(self):
        """Structural only: whether GitHub skips a job (needs, if) cannot be run locally."""
        ci, _ = load_workflow("ci.yml")
        infrastructure = ci["jobs"]["infrastructure"]
        self.assertNotIn("needs", infrastructure)
        self.assertNotIn("if", infrastructure)


class TestUpdateScreenshotsWorkflow(unittest.TestCase):
    """update-screenshots.yml is manual only and ends by starting ci.yml on the branch it pushed."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("update-screenshots.yml")
        self.job = self.workflow["jobs"]["screenshots"]

    def test_permissions_are_minimal(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.job["permissions"],
                         {"contents": "write", "pull-requests": "write", "actions": "write"})

    def test_the_push_token_goes_through_git_environment_config_never_the_command_line(self):
        checkout = next(step for step in self.job["steps"] if step.get("uses", "").startswith("actions/checkout"))
        self.assertIs(checkout["with"]["persist-credentials"], False)
        run = next(step for step in self.job["steps"] if step["name"].startswith("Open a PR"))["run"]
        self.assertIn("GIT_CONFIG_VALUE_0=", run)
        self.assertNotRegex(run, r"git -c [^\n]*extraheader")


def needs_of(job):
    return job["needs"] if isinstance(job["needs"], list) else [job["needs"]]


class TestCdWorkflow(unittest.TestCase):
    """cd.yml builds once and calls one release workflow for staging, then prod; these tests check the rules that must always hold, not the wording."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("cd.yml")
        self.jobs = self.workflow["jobs"]
        self.reusable, self.reusable_trigger = load_workflow("release-environment.yml")
        self.rjobs = self.reusable["jobs"]
        self.deploy = self.rjobs["deploy"]
        self.host = self.rjobs["host"]
        self.terraform = self.rjobs["terraform"]
        self.staging, self.prod = self.jobs["release-staging"], self.jobs["release-prod"]

    def test_the_two_releases_are_the_same_workflow_with_the_same_images_and_prod_follows_staging(self):
        """Structural only: GitHub's reusable-workflow calls and job graph cannot be run locally."""
        self.assertEqual(self.staging["uses"], "./.github/workflows/release-environment.yml")
        self.assertEqual(self.staging["uses"], self.prod["uses"])
        self.assertIn("release-staging", self.prod["needs"])
        for job in (self.staging, self.prod):
            self.assertIn("images", job["needs"])
            self.assertEqual(job["permissions"], {"contents": "write", "id-token": "write", "packages": "read"})
        for key in ("image", "nginx_image", "revision"):
            self.assertEqual(self.staging["with"][key], self.prod["with"][key])
            self.assertIn("needs.images.outputs", self.prod["with"][key])
        for key in ("terraform_action", "deploy"):
            self.assertEqual(self.staging["with"][key], self.prod["with"][key])
        # Prod follows only a staging that really deployed: the workflow's own output says so and the deploy job sets it.
        self.assertIn("release-staging", self.prod["if"])
        self.assertEqual(self.reusable_trigger["workflow_call"]["outputs"].keys(), {"deployed"})
        # The old per-environment jobs are gone: one sequence of two calls replaces them.
        self.assertEqual({name for name, job in self.jobs.items() if "uses" in job}, {"release-staging", "release-prod"})

    def test_pull_requests_plan_only_and_never_deploy_or_use_images(self):
        """Structural only for the job conditions (GitHub evaluates them); the selection itself runs in test_select_targets.py."""
        for job in (self.staging, self.prod):
            self.assertEqual(job["with"]["deploy"], "${{ github.event_name != 'pull_request' }}")
        self.assertIn("github.event_name", self.jobs["images"]["if"])
        self.assertEqual(list(self.reusable_trigger), ["workflow_call"])
        # On a pull request the release workflow's deploy side (host and deploy) does not run at all.
        self.assertIn("inputs.deploy", self.host["if"])
        for key in ("image", "nginx_image", "revision"):
            self.assertIs(self.reusable_trigger["workflow_call"]["inputs"][key]["required"], False)
        # The Terraform action (empty for a manual rollback, Plan on a pull request) is decided by select_targets.sh, not by an expression here.
        targets = self.jobs["targets"]
        self.assertEqual(targets["outputs"]["terraform_action"], "${{ steps.select.outputs.terraform_action }}")
        select = next(step for step in targets["steps"] if step.get("id") == "select")
        self.assertEqual(select["env"]["ACTION"], "${{ inputs.action }}")
        self.assertEqual(select["env"]["REF"], "${{ github.ref }}")
        for job in (self.staging, self.prod):
            self.assertEqual(job["with"]["terraform_action"], "${{ needs.targets.outputs.terraform_action }}")
            self.assertNotRegex(job["with"]["terraform_action"], r"&&|\|\|")

    def test_no_job_hard_codes_its_environment(self):
        """Structural only: it reads the YAML text for names, which no script run can show."""
        # Environments come from an input; only the two calls in cd.yml name staging or prod, as the input of the release workflow.
        self.assertEqual(self.deploy["environment"]["name"], "${{ inputs.environment }}")
        for workflow in (self.workflow, self.reusable, load_workflow("infra.yml")[0]):
            for name, job in workflow["jobs"].items():
                self.assertNotIn(job.get("environment"), ("staging", "prod"), name)
        self.assertEqual(self.staging["with"]["environment"], "staging")
        self.assertEqual(self.prod["with"]["environment"], "prod")
        text = (ROOT / ".github/workflows/release-environment.yml").read_text()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        self.assertNotRegex(code, r"\b(staging|prod)\b")

    def test_every_conditional_job_survives_skipped_needs_but_never_a_failed_one(self):
        for name in ("images", "release-staging", "release-prod"):
            job = self.jobs[name]
            self.assertIn("!cancelled()", job["if"], name)
            for need in needs_of(job):
                self.assertIn(f"needs.{need}.result", job["if"], f"{name} does not check {need}")
        self.assertIn("!cancelled()", self.host["if"])
        self.assertIn("needs.terraform.result", self.host["if"])
        self.assertIn('"success","skipped"', self.host["if"])
        self.assertEqual(needs_of(self.host), ["terraform"])
        self.assertEqual(needs_of(self.deploy), ["host"])

    def test_images_are_resolved_once_on_the_build_side(self):
        self.assertEqual(self.jobs["images"]["outputs"].keys(), {"image", "nginx_image", "revision"})
        resolvers = [name for name, job in {**self.jobs, **self.rjobs}.items()
                     if any("publish_images.py resolve" in step.get("run", "") for step in job.get("steps", []))]
        self.assertEqual(resolvers, ["images"])
        self.assertEqual(self.jobs["images"]["permissions"], {"contents": "read", "packages": "read"})

    def test_the_terraform_job_calls_infra_with_the_input_action_and_sets_no_second_lock(self):
        self.assertEqual(self.terraform["uses"], "./.github/workflows/infra.yml")
        self.assertEqual(self.terraform["with"]["action"], "${{ inputs.terraform_action }}")
        self.assertEqual(self.terraform["with"]["environment"], "${{ inputs.environment }}")
        self.assertIs(self.terraform["with"]["only_if_server_exists"], True)
        self.assertEqual(self.terraform["if"], "${{ inputs.terraform_action != '' }}")
        self.assertEqual(self.terraform["permissions"], {"contents": "read", "id-token": "write"})
        self.assertNotIn("concurrency", self.terraform)

    def test_locks_never_deadlock_and_deploys_never_cancel(self):
        # The run lock is cd-<ref>; a called workflow with such a group would wait for the run that called it.
        infra_group = load_workflow("infra.yml")[0]["concurrency"]["group"]
        for group in (infra_group, self.deploy["concurrency"]["group"]):
            self.assertFalse(group.startswith("cd-"), group)
        self.assertTrue(self.workflow["concurrency"]["group"].startswith("cd-${{ github.ref }}"))
        self.assertIs(self.workflow["concurrency"]["cancel-in-progress"], False)
        self.assertIs(self.deploy["concurrency"]["cancel-in-progress"], False)
        self.assertEqual(self.deploy["concurrency"]["group"], "${{ inputs.environment }}-host")
        self.assertIn("-host", infra_group)
        # Terraform (which holds the <environment>-host group) finishes before the deploy job (which takes it) can start.
        self.assertEqual(needs_of(self.host), ["terraform"])
        self.assertEqual(needs_of(self.deploy), ["host"])
        self.assertNotIn("concurrency", self.host)

    def test_permissions_are_least_privilege_per_job(self):
        for workflow in (self.workflow, self.reusable):
            self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["publish"]["permissions"], {"contents": "read", "packages": "write"})
        self.assertEqual(self.host["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(self.deploy["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})
        # Only record-release writes (it moves the deployed tag); a caller must grant at least what its nested jobs ask for, and write only for that job.
        self.assertEqual(self.rjobs["record-release"]["permissions"], {"contents": "write"})
        self.assertEqual([name for name, job in self.rjobs.items() if job["permissions"].get("contents") == "write"], ["record-release"])
        rank = {"read": 1, "write": 2}
        for job in (self.staging, self.prod):
            for nested in (self.terraform, self.host, self.deploy, self.rjobs["record-release"]):
                for scope, level in nested["permissions"].items():
                    self.assertGreaterEqual(rank.get(job["permissions"].get(scope), 0), rank[level], scope)
        # The read-only host job has no GitHub Environment, so it keeps the plan role's OIDC subject.
        self.assertNotIn("environment", self.host)
        self.assertNotIn("environment", self.jobs["publish"])
        self.assertEqual(next(step for step in self.host["steps"] if step.get("uses") == "./.github/actions/infra-setup")["with"], {"role": "plan"})

    def test_the_registry_token_reaches_only_the_steps_that_talk_to_the_registry(self):
        for job in (self.jobs["publish"], self.jobs["images"], self.deploy):
            self.assertNotIn("GHCR_TOKEN", job.get("env", {}))
            for step in job["steps"]:
                if "GHCR_TOKEN" in step.get("env", {}):
                    self.assertEqual(step["env"]["GHCR_USERNAME"], "${{ github.actor }}")
                    self.assertEqual(step["env"]["GHCR_TOKEN"], "${{ github.token }}")
        self.assertNotIn("GHCR_USER:", (ROOT / ".github/workflows/cd.yml").read_text())

    def test_only_the_diagnostics_step_may_fail_without_failing_the_job(self):
        for step in self.deploy["steps"]:
            if step["name"] != "Collect server diagnostics":
                self.assertNotIn("continue-on-error", step, step["name"])
        self.assertNotIn("terraform -chdir", yaml.safe_dump(self.deploy))

    def test_a_missing_server_is_skipped_green_on_a_push_and_fails_a_manual_run(self):
        self.assertEqual(self.reusable_trigger["workflow_call"]["outputs"]["deployed"]["value"], "${{ jobs.deploy.outputs.deployed }}")
        self.assertEqual(self.deploy["outputs"].keys(), {"deployed"})
        last = self.deploy["steps"][-1]
        self.assertEqual(self.deploy["outputs"]["deployed"], f"${{{{ steps.{last['id']}.outputs.deployed }}}}")
        self.assertNotIn("if", last)  # runs only when every step before it succeeded
        self.assertIn("deployed=true", last["run"])
        self.assertIn("needs.host.outputs.active", self.deploy["if"])
        for output in ("active", "instance", "region", "address", "dns_managed", "configuration"):
            self.assertIn(output, self.host["outputs"])

    def test_inputs_reach_shell_only_through_env(self):
        for jobs in (self.jobs, self.rjobs):
            for job in jobs.values():
                for step in job.get("steps", []):
                    self.assertNotIn("${{", step.get("run", ""), step.get("name"))


class TestPlanPolicy(unittest.TestCase):
    """infra/plan-policy.jq on sample saved-plan JSON, without AWS."""

    def check(self, mode, changes, environment="staging", synthetic=True):
        with tempfile.TemporaryDirectory(prefix="infra-policy-") as temporary:
            plan = Path(temporary) / "plan.json"
            plan.write_text(json.dumps({"resource_changes": changes, "variables": {
                "instance_name": {"value": "bmh-staging"},
                "dns_record": {"value": {"zone_id": "ZTEST", "name": "staging.example.test"}}}}))
            policy = (ROOT / "infra/environments/staging/plan-policy.json").read_text() if mode == "destroy" else '{"disposable":[]}'
            return subprocess.run(
                ["jq", "-e", "--arg", "mode", mode, "--arg", "environment", environment, "--argjson", "synthetic_data", json.dumps(synthetic), "--argjson", "policy", policy,
                 "-f", str(ROOT / "infra/plan-policy.jq"), str(plan)],
                capture_output=True, text=True)

    def test_apply_allows_creates_updates_no_ops_and_reads(self):
        data_read = {"address": "data.aws_caller_identity.current", "type": "aws_caller_identity", "mode": "data",
                     "change": {"actions": ["read"]}}
        self.assertEqual(self.check("apply", [plan_change(["create"]), plan_change(["update"]),
                                              plan_change(["no-op"]), data_read]).returncode, 0)

    def test_apply_rejects_deletes_and_replacements(self):
        self.assertNotEqual(self.check("apply", [plan_change(["delete"])]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"])]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["create", "delete"])]).returncode, 0)

    def test_apply_may_replace_the_firewall_of_this_server_so_a_new_allowed_address_applies(self):
        ports = dict(address="module.environment.aws_lightsail_instance_public_ports.app[0]", type_="aws_lightsail_instance_public_ports")
        mine = {"instance_name": "bmh-staging"}
        self.assertEqual(self.check("apply", [plan_change(["delete", "create"], before=mine, **ports)]).returncode, 0)
        # Only this resource, only for this server, only when the environment holds synthetic data only.
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"], before={"instance_name": "other-server"}, **ports)]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete"], before=mine, **ports)]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"], before=mine, **ports)], environment="prod", synthetic=False).returncode, 0)
        bucket = plan_change(["delete", "create"], address="aws_s3_bucket.backups", type_="aws_s3_bucket", before=mine)
        self.assertNotEqual(self.check("apply", [bucket]).returncode, 0)

    def test_a_prod_setting_another_reader_may_use_keeps_its_value(self):
        def setting(before, after):
            return {"address": 'module.environment.aws_ssm_parameter.app["domain"]', "type": "aws_ssm_parameter", "mode": "managed",
                    "change": {"actions": ["update"], "before": {"name": "/bmh/prod/domain", "value": before}, "after": {"value": after}}}

        self.assertEqual(self.check("apply", [setting("a.example.test", "a.example.test")], environment="prod").returncode, 0)
        self.assertNotEqual(self.check("apply", [setting("a.example.test", "b.example.test")], environment="prod").returncode, 0)
        # Staging values are ours to change.
        staging = setting("a.example.test", "b.example.test")
        staging["change"]["before"]["name"] = "/bmh/staging/domain"
        self.assertEqual(self.check("apply", [staging]).returncode, 0)

    def test_destroy_allows_only_the_listed_expected_resources(self):
        self.assertEqual(self.check("destroy", [plan_change(["delete"])]).returncode, 0)
        other = {"name": "other-server", "tags_all": {"Project": "BMH", "Environment": "staging"}}
        self.assertNotEqual(self.check("destroy", [plan_change(["delete"], before=other)]).returncode, 0)
        unlisted = plan_change(["delete"], address="module.environment.aws_iam_policy.host[0]", type_="aws_iam_policy")
        self.assertNotEqual(self.check("destroy", [unlisted]).returncode, 0)

    def test_destroy_rejects_creates_and_updates(self):
        self.assertNotEqual(self.check("destroy", [plan_change(["create"])]).returncode, 0)
        self.assertNotEqual(self.check("destroy", [plan_change(["update"])]).returncode, 0)

    def test_an_environment_without_synthetic_data_refuses_every_delete_and_the_firewall_replacement(self):
        ports = dict(address="module.environment.aws_lightsail_instance_public_ports.app[0]", type_="aws_lightsail_instance_public_ports")
        mine = {"instance_name": "bmh-staging"}
        for environment in ("prod", "staging"):
            with self.subTest(environment=environment):
                self.assertNotEqual(self.check("destroy", [plan_change(["delete"])], environment=environment, synthetic=False).returncode, 0)
                self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"], before=mine, **ports)],
                                               environment=environment, synthetic=False).returncode, 0)
        # The value decides, not the name.
        self.assertEqual(self.check("apply", [plan_change(["delete", "create"], before=mine, **ports)], environment="prod", synthetic=True).returncode, 0)


class TestTerraformInit(unittest.TestCase):
    """scripts/ci/init_terraform.sh with a fake terraform that records its arguments."""

    def run_init(self, **env):
        with tempfile.TemporaryDirectory(prefix="init-terraform-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            fake = temp / "bin/terraform"
            fake.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" > {temp / "args"}\n')
            fake.chmod(0o755)
            full = {k: v for k, v in os.environ.items() if k not in ("ENVIRONMENT", "TF_ROOT")}
            full.update(PATH=f"{temp / 'bin'}:{os.environ['PATH']}", **env)
            result = subprocess.run(["bash", str(ROOT / "scripts/ci/init_terraform.sh")], env=full, capture_output=True, text=True)
            args = (temp / "args").read_text().split() if (temp / "args").exists() else None
            return result, args

    def test_init_reconfigures_with_the_state_key_of_any_environment(self):
        for environment in ("staging", "prod", "qa-2"):
            with self.subTest(environment=environment):
                result, args = self.run_init(ENVIRONMENT=environment, TF_ROOT="infra/environments")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(args, ["-chdir=infra/environments", "init", "-input=false", "-lockfile=readonly", "-reconfigure",
                                        f"-backend-config=key=bmh/{environment}/terraform.tfstate"])

    def test_init_fails_without_an_environment_and_never_runs_terraform(self):
        for env in ({"ENVIRONMENT": "", "TF_ROOT": "infra/environments"}, {"TF_ROOT": "infra/environments"}, {"ENVIRONMENT": "staging"}):
            with self.subTest(env=env):
                result, args = self.run_init(**env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIsNone(args)


class TestPlanStepVarFile(unittest.TestCase):
    def test_the_plan_passes_the_absolute_var_file_of_its_environment(self):
        workflow, _ = load_workflow("infra.yml")
        self.assertEqual(workflow["env"]["TF_ROOT"], "infra/environments")
        self.assertEqual(workflow["env"]["TF_VALUES"], "infra/environments/${{ inputs.environment }}")

    def plan_call(self, environment, event, action="plan"):
        workflow, _ = load_workflow("infra.yml")
        step = next(s for s in workflow["jobs"]["plan"]["steps"] if s["name"] == "Create the Terraform plan file")
        with tempfile.TemporaryDirectory(prefix="plan-step-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            fake = temp / "bin/terraform"
            fake.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> {temp / "calls"}\n')
            fake.chmod(0o755)
            (temp / "out").touch()
            env = dict(os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(temp / "out"),
                       GITHUB_WORKSPACE="/work/space", TF_ROOT="infra/environments", TF_VALUES=f"infra/environments/{environment}",
                       ENVIRONMENT=environment, ACTION=action, GITHUB_EVENT_NAME=event)
            (temp / "plan").mkdir()
            (temp / "plan/plan.tfplan").write_text("x")
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return next(line for line in (temp / "calls").read_text().splitlines() if "plan" in line.split()[:2])

    def test_the_plan_step_runs_terraform_in_the_root_with_that_var_file(self):
        for environment in ("staging", "prod"):
            with self.subTest(environment=environment):
                call = self.plan_call(environment, "workflow_dispatch")
                self.assertIn("-chdir=infra/environments plan", call)
                self.assertIn(f"-var environment={environment} ", call)
                self.assertIn(f"-var-file=/work/space/infra/environments/{environment}/terraform.tfvars.json", call)

    def test_a_pull_request_plan_neither_reads_the_live_firewall_nor_takes_the_state_lock(self):
        # A deploy in flight opens the firewall for its runner, which a refresh would show as drift; a preview must never block a deploy.
        self.assertIn("-refresh=false -lock=false", self.plan_call("staging", "pull_request"))
        self.assertNotIn("-lock=false", self.plan_call("staging", "workflow_dispatch"))


class TestOffEnvironmentIsLeftAlone(unittest.TestCase):
    """Only_if_server_exists: an environment without a server plans, applies and deploys nothing; with a server, or on a pull request, it behaves as Apply."""

    def setUp(self):
        workflow, _ = load_workflow("infra.yml")
        self.jobs = workflow["jobs"]
        self.steps = {s["name"]: s for s in self.jobs["plan"]["steps"]}
        self.later = [self.steps[n] for n in ("Create the Terraform plan file", "Check the plan against the plan policy",
                                              "Show the plan on the run page", "Save the plan file for the apply job")]

    def run_check(self, outputs, event="push", environment="prod"):
        step = self.steps["Check whether the server exists"]
        with tempfile.TemporaryDirectory(prefix="exists-step-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            fake = temp / "bin/terraform"
            fake.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> {temp / "calls"}\ncat {temp / "outputs.json"}\n')
            fake.chmod(0o755)
            (temp / "outputs.json").write_text(json.dumps(outputs))
            env = dict(os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", TF_ROOT="infra/environments", ENVIRONMENT=environment,
                       GITHUB_OUTPUT=str(temp / "out"), GITHUB_STEP_SUMMARY=str(temp / "summary"))
            (temp / "out").touch()
            (temp / "summary").touch()
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = dict(line.split("=", 1) for line in (temp / "out").read_text().splitlines())
            return output.get("server_exists"), (temp / "summary").read_text()

    def runs(self, step, server_exists, event="push", only_if_server_exists=True):
        return evaluate_if(step.get("if", "${{ true }}"), event, only_if_server_exists, server_exists)

    def test_without_a_server_the_check_says_off_and_every_later_step_is_skipped(self):
        for outputs in ({}, {"instance_enabled": {"value": False}}):
            with self.subTest(outputs=outputs):
                server_exists, summary = self.run_check(outputs)
                self.assertEqual(server_exists, "false")
                self.assertEqual(summary.strip(), "prod is off: nothing planned, applied or deployed. Run Infra - Terraform with the action Apply to create it.")
                for step in self.later:
                    self.assertFalse(self.runs(step, server_exists), step["name"])

    def test_the_apply_job_runs_only_for_a_plan_with_changes_on_main_and_a_missing_plan_is_no_error(self):
        self.assertEqual(self.jobs["plan"]["outputs"]["changes"], "${{ steps.plan.outputs.changes }}")
        apply_if = self.jobs["apply"]["if"]
        for changes, event, plan_result, ref, action, expected in [
                ("true", "push", "success", "refs/heads/main", "Apply", True),
                ("true", "workflow_dispatch", "success", "refs/heads/main", "Destroy", True),
                ("true", "workflow_dispatch", "success", "refs/heads/main", "Plan", False),
                ("true", "workflow_dispatch", "success", "refs/heads/other", "Apply", False),
                ("false", "push", "success", "refs/heads/main", "Apply", False),
                ("", "push", "success", "refs/heads/main", "Apply", False),
                ("", "pull_request", "skipped", "refs/heads/main", "Apply", False),
                ("true", "pull_request", "success", "refs/pull/1/merge", "Apply", False),
                ("true", "push", "skipped", "refs/heads/main", "Apply", False),
                ("true", "push", "failure", "refs/heads/main", "Apply", False)]:
            context = {"github": {"event_name": event, "ref": ref}, "inputs": {"action": action},
                       "needs": {"plan": {"result": plan_result, "outputs": {"changes": changes}}}}
            with self.subTest(changes=changes, event=event, plan=plan_result, ref=ref, action=action):
                self.assertEqual(job_runs(apply_if, context), expected)

    def test_with_a_server_the_check_is_silent_and_the_plan_steps_run(self):
        server_exists, summary = self.run_check({"instance_enabled": {"value": True}})
        self.assertEqual((server_exists, summary), ("true", ""))
        for step in self.later[:2]:
            self.assertTrue(self.runs(step, server_exists), step["name"])

    def test_the_check_runs_only_for_a_call_that_asks_for_it_and_never_on_a_pull_request(self):
        step = self.steps["Check whether the server exists"]
        self.assertTrue(self.runs(step, None, "push", True))
        self.assertFalse(self.runs(step, None, "pull_request", True))
        self.assertFalse(self.runs(step, None, "workflow_dispatch", False))

    def test_a_pull_request_plans_an_environment_without_a_server(self):
        # The check is skipped, so server_exists is empty and the plan is not.
        self.assertTrue(self.runs(self.steps["Create the Terraform plan file"], "", "pull_request"))
        call = TestPlanStepVarFile().plan_call("prod", "pull_request")
        self.assertNotIn("instance_enabled", call)

    def test_only_a_destroy_switches_the_server_off_in_the_plan(self):
        helper = TestPlanStepVarFile()
        self.assertNotIn("instance_enabled", helper.plan_call("staging", "push"))
        self.assertIn("-var instance_enabled=false", helper.plan_call("staging", "workflow_dispatch", action="destroy"))


class TestReleaseEnvironmentDeployJob(unittest.TestCase):
    def setUp(self):
        workflow, _ = load_workflow("release-environment.yml")
        self.job = workflow["jobs"]["deploy"]
        self.names = [step["name"] for step in self.job["steps"]]

    def test_the_deploy_environment_links_to_the_domain_only_when_the_environment_owns_it(self):
        environment = self.job["environment"]
        self.assertEqual(environment["name"], "${{ inputs.environment }}")
        configuration = json.dumps({"bmh_domain": "forms.example.org"})
        for dns_managed, address, expected in [("true", "203.0.113.7", "https://forms.example.org"), ("false", "203.0.113.7", "https://203.0.113.7"),
                                               ("", "203.0.113.7", "https://203.0.113.7")]:
            context = {"needs": {"host": {"outputs": {"dns_managed": dns_managed, "address": address, "configuration": configuration}}}}
            with self.subTest(dns_managed=dns_managed):
                self.assertEqual(interpolate(environment["url"], context), expected)

    def test_the_last_step_records_the_release_without_expanding_expressions_in_the_script(self):
        step = self.job["steps"][-1]
        self.assertEqual(step["id"], "deployed")
        self.assertNotIn("${{", step["run"])
        with tempfile.TemporaryDirectory(prefix="deployed-step-") as directory:
            temp = Path(directory)
            env = dict(os.environ, REVISION="a" * 40, ENVIRONMENT="staging", GITHUB_OUTPUT=str(temp / "out"), GITHUB_STEP_SUMMARY=str(temp / "summary"))
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((temp / "out").read_text(), "deployed=true\n")
            self.assertEqual((temp / "summary").read_text(), f"Released {'a' * 40} to staging\n")

    def test_the_job_timeout_covers_every_step_timeout(self):
        total = sum(step.get("timeout-minutes", 0) for step in self.job["steps"])
        self.assertGreaterEqual(self.job["timeout-minutes"], total)

    def test_diagnostics_are_collected_before_the_rollback_and_access_closes_last(self):
        self.assertLess(self.names.index("Collect server diagnostics"), self.names.index("Roll back to the previous release"))
        self.assertLess(self.names.index("Roll back to the previous release"), self.names.index("Close temporary SSH and HTTPS access"))


class TestInfrastructureScripts(unittest.TestCase):
    """The CD host job's script without AWS; Terraform is a stub."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="infra-scripts-")
        self.addCleanup(self.directory.cleanup)
        self.temp = Path(self.directory.name)
        self.tf_dir = self.temp / "values"
        self.tf_dir.mkdir()
        shutil.copy(ROOT / "infra/environments/staging/terraform.tfvars.json", self.tf_dir)
        (self.temp / "bin").mkdir()
        stub = self.temp / "bin/terraform"
        stub.write_text('#!/usr/bin/env bash\n[ "$2" = output ] && cat "$FAKE_OUTPUTS" || echo "{}"\n')
        stub.chmod(0o755)
        self.env = dict(
            os.environ, ENVIRONMENT="staging", INFRA_ACTION="apply",
            TF_ROOT="infra/environments", TF_VALUES=str(self.tf_dir), RUNNER_TEMP=str(self.temp), PLAN_DIR=str(self.temp / "plan"),
            GITHUB_ENV=str(self.temp / "env.out"), GITHUB_OUTPUT=str(self.temp / "output.out"),
            GITHUB_STEP_SUMMARY=str(self.temp / "summary.out"), AWS_ACCOUNT_ID="123456789012", AWS_REGION="us-east-1",
            GITHUB_SHA="0123456789abcdef", GITHUB_RUN_ID="1",
            PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}")
        for name in ("env.out", "output.out", "summary.out"):
            (self.temp / name).touch()

    def read_settings(self):
        return subprocess.run(["bash", str(ROOT / "scripts/ci/read_environment_settings.sh")], env=self.env,
                              capture_output=True, text=True, cwd=ROOT)

    def test_environment_settings_come_from_tfvars_and_are_checked(self):
        settings = json.loads((self.tf_dir / "terraform.tfvars.json").read_text())
        self.assertEqual(self.read_settings().returncode, 0)
        written = (self.temp / "env.out").read_text()
        self.assertIn("AWS_ACCOUNT_ID=" + settings["aws_account_id"], written)
        self.assertIn("SSM_REGION=" + settings["ssm_region"], written)
        for key, bad in (("aws_account_id", "123"), ("aws_region", "nowhere"), ("ssm_region", "")):
            with self.subTest(key=key):
                (self.temp / "env.out").write_text("")
                (self.tf_dir / "terraform.tfvars.json").write_text(json.dumps(dict(settings, **{key: bad})))
                result = self.read_settings()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(key, result.stdout)
                self.assertEqual((self.temp / "env.out").read_text(), "")

    def host_info(self, outputs):
        (self.temp / "outputs.json").write_text(json.dumps(outputs))
        return subprocess.run(["bash", str(ROOT / "scripts/ci/read_host_outputs.sh")], cwd=ROOT,
                              env=dict(self.env, FAKE_OUTPUTS=str(self.temp / "outputs.json")), capture_output=True, text=True)

    def test_host_info_treats_an_unapplied_environment_as_having_no_host(self):
        for outputs in ({}, {"instance_enabled": {"value": False}}):
            (self.temp / "output.out").write_text("")
            self.assertEqual(self.host_info(outputs).returncode, 0)
            written = (self.temp / "output.out").read_text()
            self.assertIn("active=false", written)
            self.assertIn("address=\n", written)
            self.assertIn("dns_managed=false", written)

    def test_host_info_fails_before_any_deploy_when_an_active_server_has_no_address(self):
        outputs = {"instance_enabled": {"value": True}, "instance_name": {"value": "bmh-staging"}, "domain": {"value": "staging.example.test."},
                   "host_configuration": {"value": {"bmh_environment": "staging", "bmh_account_id": "123456789012", "bmh_region": "us-east-1",
                                                    "bmh_address": "", "bmh_dns_managed": False}}}
        (self.temp / "output.out").write_text("")
        result = self.host_info(outputs)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error::", result.stdout)
        self.assertEqual((self.temp / "output.out").read_text(), "")

    def test_host_info_rejects_a_host_that_is_not_this_environment(self):
        outputs = {"instance_enabled": {"value": True}, "instance_name": {"value": "bmh-staging"},
                   "domain": {"value": "staging.example.test."},
                   "host_configuration": {"value": {"bmh_environment": "prod", "bmh_account_id": "123456789012", "bmh_region": "us-east-1",
                                                    "bmh_address": "203.0.113.20", "bmh_dns_managed": False}}}
        self.assertNotEqual(self.host_info(outputs).returncode, 0)
        outputs["host_configuration"]["value"]["bmh_account_id"] = "999999999999"   # another account's state
        outputs["host_configuration"]["value"]["bmh_environment"] = "staging"
        self.assertNotEqual(self.host_info(outputs).returncode, 0)
        outputs["host_configuration"]["value"]["bmh_account_id"] = "123456789012"
        (self.temp / "output.out").write_text("")
        self.assertEqual(self.host_info(outputs).returncode, 0)
        written = (self.temp / "output.out").read_text()
        self.assertIn("instance=bmh-staging", written)
        self.assertIn("address=203.0.113.20", written)
        self.assertIn("dns_managed=false", written)
        configuration = json.loads((self.temp / "configuration.json").read_text())
        self.assertFalse(configuration["bmh_domain"].endswith("."))
        self.assertNotEqual(self.host_info({"instance_enabled": {"value": "yes"}}).returncode, 0)
        outputs["host_configuration"]["value"]["bmh_dns_managed"] = "yes"
        self.assertNotEqual(self.host_info(outputs).returncode, 0)


def action_steps(name):
    return yaml.safe_load((ROOT / ".github/actions" / name / "action.yml").read_text())["runs"]["steps"]


class TestTemporarySshAccess(unittest.TestCase):
    """The ssh-access and ssh-close actions are plain steps; they keep the same security rules as the old script."""

    def setUp(self):
        self.access = action_steps("ssh-access")
        self.close = action_steps("ssh-close")
        self.text = (ROOT / ".github/actions/ssh-access/action.yml").read_text()

    def script(self, name):
        return next(step["run"] for step in self.access if step["name"] == name)

    def test_the_server_tags_are_checked_before_any_credential_is_fetched(self):
        names = [step["name"] for step in self.access]
        self.assertLess(names.index("Check the server belongs to this environment"), names.index("Get the temporary certificate and host keys"))
        check = self.script("Check the server belongs to this environment")
        self.assertIn("aws lightsail get-instance ", check)
        self.assertIn('.Project == "BMH" and .Environment == $environment', check)

    def test_known_hosts_come_from_the_api_and_ssh_checks_them_strictly(self):
        script = self.script("Get the temporary certificate and host keys")
        self.assertIn("get-instance-access-details", script)
        self.assertIn('> "$dir/known_hosts"', script)
        self.assertIn("StrictHostKeyChecking yes", script)
        self.assertIn("UserKnownHostsFile $dir/known_hosts", script)
        self.assertNotIn("ssh-keyscan", self.text)
        self.assertNotIn("accept-new", self.text)
        self.assertIn("umask 077", script)

    def test_the_key_and_certificate_are_never_printed_only_the_expiry_is_logged(self):
        script = self.script("Get the temporary certificate and host keys")
        for line in script.splitlines():
            if ("privateKey" in line or "certKey" in line) and "jq -e" not in line and not line.strip().startswith("missing=$(jq -r"):
                self.assertRegex(line, r"> \"\$dir/identity(-cert\.pub)?\"$")
        self.assertNotRegex(self.text, r"\becho\b[^\n]*(privateKey|certKey|identity)")
        self.assertNotIn("set -x", self.text)

    def test_the_firewall_is_opened_only_for_the_runner_address(self):
        script = (ROOT / "scripts/ci/open_ssh_ports.sh").read_text()
        self.assertIn("https://checkip.amazonaws.com", script)
        self.assertIn("cidrs=$ip/32", script)
        self.assertNotIn("cidrs=0.0.0.0", script)
        self.assertLess(script.index("BMH_SSH_RUNNER_CIDR"), script.index("open-instance-public-ports"))

    def test_close_removes_the_connection_then_the_ports_then_the_files(self):
        ports = next(step["run"] for step in self.close if step["name"] == "Close the ports for this runner")
        self.assertIn("close-instance-public-ports", ports)
        self.assertIn("cidrs=$BMH_SSH_RUNNER_CIDR", ports)
        self.assertIn('rm -rf "$RUNNER_TEMP/ssh"', ports)

    def test_ansible_checks_the_host_key(self):
        self.assertIn("host_key_checking = True", (ROOT / "infra/ansible/ansible.cfg").read_text())


class TestApplyOnlyAppliesTheCheckedPlan(unittest.TestCase):
    """The apply job runs its verify and apply steps in order, as Actions does, with a fake terraform that records its arguments."""

    def run_apply_steps(self, tamper):
        workflow, _ = load_workflow("infra.yml")
        steps = {step["name"]: step for step in workflow["jobs"]["apply"]["steps"]}
        verify = steps["Check this is the plan that was reviewed"]
        apply = steps["Apply the plan file"]
        names = [step["name"] for step in workflow["jobs"]["apply"]["steps"]]
        self.assertLess(names.index(verify["name"]), names.index(apply["name"]))
        with tempfile.TemporaryDirectory(prefix="apply-steps-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            (temp / "plan").mkdir()
            fake = temp / "bin/terraform"
            fake.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> {temp / "calls"}\n')
            fake.chmod(0o755)
            plan = temp / "plan/plan.tfplan"
            plan.write_bytes(b"reviewed plan")
            checksum = subprocess.run(["sha256sum", str(plan)], capture_output=True, text=True, check=True).stdout.split()[0]
            if tamper:
                plan.write_bytes(b"reviewed plaN")
            env = dict(os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(temp), TF_ROOT="infra/environments",
                       PLAN_SHA256=checksum)
            results = []
            for step in (verify, apply):
                result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
                results.append(result.returncode)
                if result.returncode != 0:
                    break
            calls = (temp / "calls").read_text().splitlines() if (temp / "calls").exists() else []
            return results, calls, str(plan)

    def test_an_unchanged_plan_is_applied_once_by_its_saved_file(self):
        results, calls, plan = self.run_apply_steps(tamper=False)
        self.assertEqual(results, [0, 0])
        self.assertEqual(calls, [f"-chdir=infra/environments apply {plan}"])

    def test_a_tampered_plan_fails_the_check_and_terraform_is_never_called(self):
        results, calls, _ = self.run_apply_steps(tamper=True)
        self.assertEqual(len(results), 1)
        self.assertNotEqual(results[0], 0)
        self.assertEqual(calls, [])


class TestTerraformJobsSetUpFirst(unittest.TestCase):
    def test_the_init_step_runs_the_init_script(self):
        init = next(step for step in action_steps("infra-setup") if step["name"] == "Initialize Terraform state")
        self.assertEqual(init["run"].strip(), "bash scripts/ci/init_terraform.sh")

    def test_every_job_that_calls_terraform_sets_up_with_the_action_first(self):
        found = []
        for name, jobs in (("infra.yml", ("plan", "apply")), ("release-environment.yml", ("host",))):
            workflow, _ = load_workflow(name)
            for job_name in jobs:
                steps = workflow["jobs"][job_name]["steps"]
                setup = [i for i, s in enumerate(steps) if s.get("uses") == "./.github/actions/infra-setup"]
                self.assertEqual(len(setup), 1, f"{name}:{job_name}")
                uses_terraform = [i for i, s in enumerate(steps) if re.search(r"(^|\s)terraform\s+-chdir|_outputs\.sh", s.get("run", ""))]
                self.assertTrue(uses_terraform, f"{name}:{job_name}")
                self.assertTrue(all(i > setup[0] for i in uses_terraform), f"{name}:{job_name}")
                found.append(job_name)
        self.assertEqual(found, ["plan", "apply", "host"])
