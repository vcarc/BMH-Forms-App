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
        self.assertEqual(self.jobs["apply"]["needs"], "plan")

    def test_the_oidc_token_is_granted_per_job_only(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        for job in self.jobs.values():
            self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write"})

    def test_plan_has_no_environment_and_changes_nothing(self):
        # A job with an environment gets an environment OIDC subject, which the read-only plan role does not trust.
        plan = self.jobs["plan"]
        self.assertNotIn("environment", plan)
        self.assertNotIn('terraform -chdir="$TF_DIR" apply', json.dumps(plan))

    def test_the_plan_policy_checks_the_plan_file_before_anything_else_uses_it(self):
        steps = {step["name"]: step for step in self.jobs["plan"]["steps"]}
        order = ["Create the Terraform plan file", "Check the plan against the plan policy", "Show the plan on the run page"]
        self.assertEqual([name for name in steps if name in order], order)
        self.assertIn("infra/plan-policy.jq", steps["Check the plan against the plan policy"]["run"])
        # A pull request plan must not read the live firewall (a deploy in flight opens it for its runner and that looks like drift),
        # and takes no state lock, so a preview can never make a deploy fail on it.
        self.assertIn('if [ "$GITHUB_EVENT_NAME" = pull_request ]; then args+=(-refresh=false -lock=false); fi', steps["Create the Terraform plan file"]["run"])

    def test_apply_job_applies_the_saved_plan_from_main_only(self):
        apply = self.jobs["apply"]
        self.assertEqual(apply["environment"], "${{ inputs.environment }}")
        self.assertEqual(apply["if"], "${{ needs.plan.outputs.changes == 'true' && github.ref == 'refs/heads/main' && inputs.action != 'Plan' }}")
        runs = [step.get("run", "") for step in apply["steps"]]
        self.assertTrue(any("sha256sum --check" in run for run in runs))
        # The plan job checks the policy on this very file; the checksum above proves the apply job got that file.
        self.assertTrue(any("infra/plan-policy.jq" in step.get("run", "") for step in self.jobs["plan"]["steps"]))
        self.assertIn('terraform -chdir="$TF_DIR" apply "$RUNNER_TEMP/plan/plan.tfplan"', runs)

    def test_ci_grants_no_write_permission_and_no_cloud_token(self):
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


def uses_cancelled_guard(job):
    return "!cancelled()" in job["if"]


class TestCdWorkflow(unittest.TestCase):
    """cd.yml builds once and calls the shared deploy workflow for staging, then prod; these tests check the rules that must always hold, not the wording."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("cd.yml")
        self.jobs = self.workflow["jobs"]
        self.reusable, self.reusable_trigger = load_workflow("deploy-environment.yml")
        self.deploy = self.reusable["jobs"]["deploy"]
        self.host = self.reusable["jobs"]["host"]
        self.callers = {name: job for name, job in self.jobs.items() if "uses" in job}

    def test_no_called_workflow_uses_the_run_lock_group_and_deploys_never_cancel(self):
        # A called workflow with a group starting "cd-" would wait for the run that called it and deadlock.
        groups = [load_workflow("infra.yml")[0]["concurrency"]["group"], self.deploy["concurrency"]["group"]]
        for group in groups:
            self.assertFalse(group.startswith("cd-"), group)
        self.assertIs(self.workflow["concurrency"]["cancel-in-progress"], False)
        self.assertIs(self.deploy["concurrency"]["cancel-in-progress"], False)

    def test_no_deploy_path_runs_on_a_pull_request(self):
        for name in ("deploy-staging", "deploy-prod", "images"):
            self.assertIn("github.event_name != 'pull_request'", self.jobs[name]["if"], name)
        self.assertIn("workflow_call", self.reusable_trigger)
        self.assertEqual(list(self.reusable_trigger), ["workflow_call"])
        for name in ("terraform-staging", "terraform-prod"):
            # A pull request plans only: the action is Apply on main and Plan everywhere else.
            self.assertEqual(self.jobs[name]["with"]["action"], "${{ github.ref == 'refs/heads/main' && 'Apply' || 'Plan' }}")
        self.assertIn("github.ref != 'refs/heads/main'", next(step for step in self.jobs["targets"]["steps"] if step["name"] == "Require main")["if"])

    def test_no_job_hard_codes_its_environment(self):
        # Deploy jobs take the environment from an input; only the calls in cd.yml name staging or prod, as inputs of the called workflows.
        self.assertEqual(self.deploy["environment"], "${{ inputs.environment }}")
        for workflow in (self.workflow, self.reusable, load_workflow("infra.yml")[0]):
            for name, job in workflow["jobs"].items():
                self.assertNotIn(job.get("environment"), ("staging", "prod"), name)
        self.assertEqual(self.jobs["deploy-staging"]["with"]["environment"], "staging")
        self.assertEqual(self.jobs["deploy-prod"]["with"]["environment"], "prod")
        # The deploy workflow is the same for both: it names neither environment anywhere.
        text = (ROOT / ".github/workflows/deploy-environment.yml").read_text()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        self.assertNotRegex(code, r"\b(staging|prod)\b")

    def test_prod_deploys_after_staging_with_the_same_images_and_only_when_staging_deployed(self):
        staging, prod = self.jobs["deploy-staging"], self.jobs["deploy-prod"]
        self.assertIn("deploy-staging", prod["needs"])
        self.assertIn("images", staging["needs"])
        self.assertIn("images", prod["needs"])
        for key in ("image", "nginx_image", "revision"):
            self.assertEqual(staging["with"][key], prod["with"][key])
            self.assertIn("needs.images.outputs", prod["with"][key])
        self.assertIn("needs.deploy-staging.result", prod["if"])
        self.assertIn("needs.deploy-staging.outputs.deployed", prod["if"])
        self.assertIn("terraform-staging", prod["needs"])
        self.assertIn("terraform-staging", self.jobs["terraform-prod"]["needs"])
        self.assertEqual(staging["uses"], prod["uses"])

    def test_every_conditional_deploy_and_terraform_job_survives_skipped_needs_but_never_a_failed_one(self):
        for name in ("terraform-staging", "terraform-prod", "images", "deploy-staging", "deploy-prod"):
            job = self.jobs[name]
            self.assertTrue(uses_cancelled_guard(job), name)
            # Every dependency is checked explicitly: a failed or cancelled need must not let the job start.
            for need in job["needs"] if isinstance(job["needs"], list) else [job["needs"]]:
                self.assertIn(f"needs.{need}.result", job["if"], f"{name} does not check {need}")
        self.assertNotIn("terraform", self.jobs["images"]["needs"])

    def test_images_are_resolved_once_on_the_build_side(self):
        self.assertEqual(self.jobs["images"]["outputs"].keys(), {"image", "nginx_image", "revision"})
        resolvers = [name for name, job in {**self.jobs, **self.reusable["jobs"]}.items()
                     if any("publish_images.py resolve" in step.get("run", "") for step in job.get("steps", []))]
        self.assertEqual(resolvers, ["images"])
        self.assertEqual(self.jobs["images"]["permissions"], {"contents": "read", "packages": "read"})

    def test_the_terraform_jobs_call_infra_and_never_set_a_second_lock(self):
        for name in ("terraform-staging", "terraform-prod"):
            job = self.jobs[name]
            self.assertEqual(job["uses"], "./.github/workflows/infra.yml")
            self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write"})
            self.assertIs(job["with"]["keep_server_as_is"], True)
            self.assertNotIn("concurrency", job)
        self.assertEqual(self.jobs["terraform-staging"]["with"]["environment"], "staging")
        self.assertEqual(self.jobs["terraform-prod"]["with"]["environment"], "prod")

    def test_permissions_are_least_privilege_per_job(self):
        for workflow in (self.workflow, self.reusable):
            self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["publish"]["permissions"], {"contents": "read", "packages": "write"})
        self.assertEqual(self.host["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(self.deploy["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})
        for name in ("deploy-staging", "deploy-prod"):
            self.assertEqual(self.jobs[name]["permissions"], self.deploy["permissions"])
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

    def test_the_shared_deploy_uses_the_ssh_actions_the_scripts_and_no_inventory_flag(self):
        steps = self.deploy["steps"]
        names = [step["name"] for step in steps]
        text = yaml.safe_dump(self.deploy)
        self.assertNotRegex(text, r"ansible-playbook[^\n]* -i ")
        self.assertIn("scripts/ci/roll_back.sh", text)
        self.assertIn("--address", text)
        self.assertIn("scripts/ci/acceptance.py", text)
        self.assertNotIn("terraform -chdir", text)
        by_name = dict(zip(names, steps))
        self.assertIn("-deploy", by_name["Sign in to AWS with the deploy role"]["with"]["role-to-assume"])
        closed = names.index("Close temporary SSH and HTTPS access")
        self.assertEqual(steps[closed]["uses"], "./.github/actions/ssh-close")
        for step in steps:
            if step["name"] != "Collect server diagnostics":
                self.assertNotIn("continue-on-error", step, step["name"])

    def test_a_missing_server_is_skipped_green_on_a_push_and_fails_a_manual_run(self):
        self.assertEqual(self.reusable_trigger["workflow_call"]["outputs"].keys(), {"deployed"})
        self.assertIn("needs.host.outputs.active", self.deploy["if"])
        summary = [step for step in self.host["steps"] if "GITHUB_STEP_SUMMARY" in step.get("run", "")]
        self.assertEqual(len(summary), 1)
        self.assertIn("active != 'true'", summary[0]["if"])
        self.assertNotIn("workflow_dispatch", summary[0]["if"])
        manual = [step for step in self.host["steps"] if "workflow_dispatch" in step.get("if", "")]
        self.assertEqual(len(manual), 1)
        self.assertIn("active != 'true'", manual[0]["if"])
        self.assertIn("exit 1", manual[0]["run"])
        for output in ("active", "instance", "region", "address", "dns_managed", "configuration"):
            self.assertIn(output, self.host["outputs"])

    def test_inputs_reach_shell_only_through_env(self):
        for jobs in (self.jobs, self.reusable["jobs"]):
            for job in jobs.values():
                for step in job.get("steps", []):
                    self.assertNotIn("${{", step.get("run", ""), step.get("name"))


class TestPlanPolicy(unittest.TestCase):
    """infra/plan-policy.jq on sample saved-plan JSON, without AWS."""

    def check(self, mode, changes, environment="staging"):
        with tempfile.TemporaryDirectory(prefix="infra-policy-") as temporary:
            plan = Path(temporary) / "plan.json"
            plan.write_text(json.dumps({"resource_changes": changes, "variables": {
                "instance_name": {"value": "bmh-staging"},
                "dns_record": {"value": {"zone_id": "ZTEST", "name": "staging.example.test"}}}}))
            policy = (ROOT / "infra/environments/staging/plan-policy.json").read_text() if mode == "destroy" else '{"disposable":[]}'
            return subprocess.run(
                ["jq", "-e", "--arg", "mode", mode, "--arg", "environment", environment, "--argjson", "policy", policy,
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
        # Only this resource, only for this server, only outside production.
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"], before={"instance_name": "other-server"}, **ports)]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete"], before=mine, **ports)]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"], before=mine, **ports)], environment="prod").returncode, 0)
        bucket = plan_change(["delete", "create"], address="aws_s3_bucket.backups", type_="aws_s3_bucket", before=mine)
        self.assertNotEqual(self.check("apply", [bucket]).returncode, 0)

    def test_a_production_setting_the_old_server_reads_keeps_its_value(self):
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

    def test_production_cannot_be_destroyed(self):
        self.assertNotEqual(self.check("destroy", [plan_change(["delete"])], environment="prod").returncode, 0)


class TestInfrastructureScripts(unittest.TestCase):
    """The CD host job's script without AWS; Terraform is a stub."""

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
        self.assertEqual(self.script("Open the ports for this runner only"), 'bash "$GITHUB_WORKSPACE/scripts/ci/open_ssh_ports.sh"')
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
