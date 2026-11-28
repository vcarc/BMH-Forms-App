"""Guard the Infra - Terraform workflow contract and the production plan check without AWS.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

from tests.infra.gh_expressions import evaluate_if, interpolate, job_runs, runs

ROOT = Path(__file__).resolve().parents[2]


def plan_change(actions, address="module.environment.aws_lightsail_instance.app", type_="aws_lightsail_instance"):
    return {"address": address, "type": type_, "mode": "managed", "change": {"actions": actions}}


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

    def test_the_production_check_comes_before_the_plan_is_shown_or_saved(self):
        """Structural only: GitHub runs steps in file order, and the check itself is run in TestProductionPlanCheck."""
        names = [step["name"] for step in self.jobs["plan"]["steps"]]
        order = ["Create the Terraform plan file", "Refuse a production plan that deletes or replaces a resource", "Show the plan on the run page", "Save the plan file for the apply job"]
        self.assertEqual([name for name in names if name in order], order)

    def test_a_production_destroy_is_refused_before_anything_signs_in_to_aws(self):
        steps = {step["name"]: step for step in self.jobs["plan"]["steps"]}
        names = list(steps)
        refuse = steps["Refuse to destroy production"]
        self.assertLess(names.index("Refuse to destroy production"), names.index("Set up Terraform with the plan role"))
        for environment, action, expected in [("prod", "Destroy", True), ("prod", "Apply", False), ("prod", "Plan", False),
                                              ("staging", "Destroy", False), ("staging", "Apply", False)]:
            with self.subTest(environment=environment, action=action):
                self.assertEqual(runs(refuse["if"], {"inputs": {"environment": environment, "action": action}}), expected)
        result = subprocess.run(["bash", "-eo", "pipefail", "-c", refuse["run"]], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error::", result.stdout)

    def test_the_workflow_reads_no_policy_file_and_no_values_file(self):
        code = (ROOT / ".github/workflows/infra.yml").read_text()
        for gone in ("plan-policy", "tfvars", "TF_VALUES", "instance_enabled", "synthetic_data"):
            self.assertNotIn(gone, code)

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
    """cd.yml builds once and calls one release workflow per environment; these tests check the rules that must always hold, not the wording."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("cd.yml")
        self.jobs = self.workflow["jobs"]
        self.reusable, self.reusable_trigger = load_workflow("release-environment.yml")
        self.rjobs = self.reusable["jobs"]
        self.deploy = self.rjobs["deploy"]
        self.host = self.rjobs["host"]
        self.terraform = self.rjobs["terraform"]
        self.staging, self.prod = self.jobs["release-staging"], self.jobs["release-prod"]

    def test_the_two_releases_are_the_same_workflow_with_the_same_images_and_prod_does_not_wait_for_staging(self):
        """Structural only: GitHub's reusable-workflow calls and job graph cannot be run locally."""
        self.assertEqual(self.staging["uses"], "./.github/workflows/release-environment.yml")
        self.assertEqual(self.staging["uses"], self.prod["uses"])
        self.assertEqual(needs_of(self.staging), ["images"])
        self.assertEqual(needs_of(self.prod), ["images"])
        for job in (self.staging, self.prod):
            self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})
        for key in ("image", "nginx_image", "revision"):
            self.assertEqual(self.staging["with"][key], self.prod["with"][key])
            self.assertIn("needs.images.outputs", self.prod["with"][key])
        self.assertNotIn("outputs", self.reusable_trigger["workflow_call"])
        self.assertEqual({name for name, job in self.jobs.items() if "uses" in job}, {"release-staging", "release-prod"})

    def test_prod_runs_no_terraform_from_cd_and_always_deploys(self):
        """Structural only: prod's infrastructure is changed by hand with Infra - Terraform; CD only deploys to its server."""
        self.assertNotIn("terraform_action", self.prod["with"])
        self.assertEqual(self.reusable_trigger["workflow_call"]["inputs"]["terraform_action"]["default"], "None")
        self.assertIs(self.prod["with"]["deploy"], True)

    def test_pull_requests_plan_only_and_never_deploy_or_use_images(self):
        """Structural only for the job conditions (GitHub evaluates them); the terraform_action expression is evaluated here."""
        self.assertEqual(self.staging["with"]["deploy"], "${{ github.event_name != 'pull_request' }}")
        self.assertIn("github.event_name", self.jobs["images"]["if"])
        self.assertEqual(list(self.reusable_trigger), ["workflow_call"])
        # On a pull request the release workflow's deploy side (host and deploy) does not run at all.
        self.assertIn("inputs.deploy", self.host["if"])
        for key in ("image", "nginx_image", "revision"):
            self.assertIs(self.reusable_trigger["workflow_call"]["inputs"][key]["required"], False)
        for event, action, expected in [("pull_request", "", "Plan"), ("push", "", "Apply"), ("workflow_dispatch", "Build & Deploy", "Apply"),
                                        ("workflow_dispatch", "Deploy Existing Image", "None")]:
            with self.subTest(event=event, action=action):
                context = {"github": {"event_name": event}, "inputs": {"action": action}}
                self.assertEqual(interpolate(self.staging["with"]["terraform_action"], context), expected)

    def test_only_main_may_release_and_prod_takes_only_an_image_that_exists(self):
        step = next(step for step in self.jobs["images"]["steps"] if step["name"] == "Check that this run may release")

        def run(ref, environment, action):
            env = dict(os.environ, GITHUB_REF=ref, ENVIRONMENT=environment, ACTION=action)
            return subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)

        for ref, environment, action, passes in [("refs/heads/main", "", "", True), ("refs/heads/main", "staging", "Build & Deploy", True),
                                                 ("refs/heads/main", "staging", "Deploy Existing Image", True), ("refs/heads/main", "prod", "Deploy Existing Image", True),
                                                 ("refs/heads/main", "prod", "Build & Deploy", False), ("refs/heads/other", "staging", "Build & Deploy", False),
                                                 ("refs/heads/other", "", "", False)]:
            with self.subTest(ref=ref, environment=environment, action=action):
                result = run(ref, environment, action)
                self.assertEqual(result.returncode == 0, passes)
                if not passes:
                    self.assertIn("::error::", result.stdout)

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
        self.assertEqual(self.terraform["if"], "${{ contains(fromJSON('[\"Plan\",\"Apply\"]'), inputs.terraform_action) }}")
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

    def test_permissions_are_least_privilege_per_job_and_nothing_writes_to_the_repository(self):
        for workflow in (self.workflow, self.reusable):
            self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["publish"]["permissions"], {"contents": "read", "packages": "write"})
        self.assertEqual(self.host["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(self.deploy["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})
        for jobs in (self.jobs, self.rjobs):
            for name, job in jobs.items():
                self.assertNotEqual(job.get("permissions", {}).get("contents"), "write", name)
        # A caller must grant at least what its nested jobs ask for.
        rank = {"read": 1, "write": 2}
        for job in (self.staging, self.prod):
            for nested in (self.terraform, self.host, self.deploy):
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
        self.assertNotIn("outputs", self.deploy)
        self.assertNotIn("if", self.deploy["steps"][-1])  # runs only when every step before it succeeded
        self.assertIn("needs.host.outputs.active", self.deploy["if"])
        for output in ("active", "instance", "region", "address", "dns_managed", "configuration"):
            self.assertIn(output, self.host["outputs"])

    def test_inputs_reach_shell_only_through_env(self):
        for jobs in (self.jobs, self.rjobs, load_workflow("infra.yml")[0]["jobs"]):
            for job in jobs.values():
                for step in job.get("steps", []):
                    self.assertNotIn("${{", step.get("run", ""), step.get("name"))


class TestProductionPlanCheck(unittest.TestCase):
    """The inline step of infra.yml that refuses a production plan which deletes or replaces anything, run on sample saved-plan JSON without AWS."""

    def step(self):
        workflow, _ = load_workflow("infra.yml")
        return next(s for s in workflow["jobs"]["plan"]["steps"] if s["name"] == "Refuse a production plan that deletes or replaces a resource")

    def check(self, changes):
        with tempfile.TemporaryDirectory(prefix="prod-check-") as directory:
            temp = Path(directory)
            (temp / "plan.json").write_text(json.dumps({"resource_changes": changes}))
            return subprocess.run(["bash", "-eo", "pipefail", "-c", self.step()["run"]], env=dict(os.environ, RUNNER_TEMP=str(temp)),
                                  capture_output=True, text=True)

    def test_creates_updates_no_ops_and_reads_pass(self):
        data_read = {"address": "data.aws_caller_identity.current", "type": "aws_caller_identity", "mode": "data", "change": {"actions": ["read"]}}
        self.assertEqual(self.check([plan_change(["create"]), plan_change(["update"]), plan_change(["no-op"]), data_read]).returncode, 0)

    def test_a_plan_with_no_resource_changes_passes(self):
        self.assertEqual(self.check([]).returncode, 0)

    def test_deletes_and_replacements_are_refused_with_an_error(self):
        for actions in (["delete"], ["delete", "create"], ["create", "delete"]):
            with self.subTest(actions=actions):
                result = self.check([plan_change(["create"]), plan_change(actions, address="aws_s3_bucket.backups", type_="aws_s3_bucket")])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("::error::", result.stdout)

    def test_the_step_runs_only_for_prod_and_only_when_there_is_a_plan(self):
        step = self.step()
        for environment, server_exists, expected in [("prod", "", True), ("prod", "true", True), ("prod", "false", False),
                                                     ("staging", "", False), ("staging", "true", False)]:
            context = {"inputs": {"environment": environment}, "steps": {"exists": {"outputs": {"server_exists": server_exists}}}}
            with self.subTest(environment=environment, server_exists=server_exists):
                self.assertEqual(runs(step["if"], context), expected)


class TestPlanStep(unittest.TestCase):
    """The plan step of infra.yml runs Terraform in the environment's own root, with no variables and no values file."""

    def plan_call(self, environment, event, action="Plan"):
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
                       TF_ROOT=f"infra/environments/{environment}", ENVIRONMENT=environment, ACTION=action, GITHUB_EVENT_NAME=event)
            (temp / "plan").mkdir()
            (temp / "plan/plan.tfplan").write_text("x")
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return next(line for line in (temp / "calls").read_text().splitlines() if "plan" in line.split()[:2])

    def test_each_environment_is_planned_in_its_own_root(self):
        workflow, _ = load_workflow("infra.yml")
        self.assertEqual(workflow["env"]["TF_ROOT"], "infra/environments/${{ inputs.environment }}")
        for environment in ("staging", "prod"):
            with self.subTest(environment=environment):
                call = self.plan_call(environment, "workflow_dispatch")
                self.assertIn(f"-chdir=infra/environments/{environment} plan", call)
                self.assertNotIn("-var", call)
                self.assertNotIn("-destroy", call)

    def test_only_the_destroy_action_plans_the_removal(self):
        self.assertIn(" -destroy ", self.plan_call("staging", "workflow_dispatch", action="Destroy"))
        for action in ("Plan", "Apply"):
            self.assertNotIn("-destroy", self.plan_call("staging", "workflow_dispatch", action=action))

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
        self.later = [self.steps[n] for n in ("Create the Terraform plan file", "Show the plan on the run page", "Save the plan file for the apply job")]

    def run_check(self, outputs, environment="staging"):
        step = self.steps["Check whether the server exists"]
        with tempfile.TemporaryDirectory(prefix="exists-step-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            fake = temp / "bin/terraform"
            fake.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> {temp / "calls"}\ncat {temp / "fixture.json"}\n')
            fake.chmod(0o755)
            (temp / "fixture.json").write_text(json.dumps(outputs))
            env = dict(os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", TF_ROOT=f"infra/environments/{environment}", ENVIRONMENT=environment,
                       RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(temp / "out"), GITHUB_STEP_SUMMARY=str(temp / "summary"))
            (temp / "out").touch()
            (temp / "summary").touch()
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = dict(line.split("=", 1) for line in (temp / "out").read_text().splitlines())
            return output.get("server_exists"), (temp / "summary").read_text()

    def runs(self, step, server_exists, event="push", only_if_server_exists=True):
        return evaluate_if(step.get("if", "${{ true }}"), event, only_if_server_exists, server_exists)

    def test_without_a_server_the_check_says_off_and_every_later_step_is_skipped(self):
        # No outputs at all (never applied, or destroyed), a state from before instance_name existed, and an instance_name that is null.
        for outputs in ({}, {"instance_enabled": {"value": False}}, {"instance_name": {"value": None}}):
            with self.subTest(outputs=outputs):
                server_exists, summary = self.run_check(outputs)
                self.assertEqual(server_exists, "false")
                self.assertEqual(summary.strip(), "staging is off: nothing planned, applied or deployed. Run Infra - Terraform with the action Apply to create it.")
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

    def test_with_a_server_the_check_is_silent_and_the_plan_step_runs(self):
        server_exists, summary = self.run_check({"instance_name": {"value": "bmh-staging"}})
        self.assertEqual((server_exists, summary), ("true", ""))
        self.assertTrue(self.runs(self.later[0], server_exists), self.later[0]["name"])

    def test_the_check_runs_only_for_a_call_that_asks_for_it_and_never_on_a_pull_request(self):
        step = self.steps["Check whether the server exists"]
        self.assertTrue(self.runs(step, None, "push", True))
        self.assertFalse(self.runs(step, None, "pull_request", True))
        self.assertFalse(self.runs(step, None, "workflow_dispatch", False))

    def test_a_pull_request_plans_an_environment_without_a_server(self):
        # The check is skipped, so server_exists is empty and the plan is not.
        self.assertTrue(self.runs(self.steps["Create the Terraform plan file"], "", "pull_request"))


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

    def test_the_last_step_says_what_was_released_without_expanding_expressions_in_the_script(self):
        step = self.job["steps"][-1]
        self.assertEqual(step["name"], "Say what was released")
        self.assertNotIn("${{", step["run"])
        self.assertNotIn("if", step)  # runs only when every step before it succeeded
        with tempfile.TemporaryDirectory(prefix="released-step-") as directory:
            temp = Path(directory)
            env = dict(os.environ, REVISION="a" * 40, ENVIRONMENT="staging", GITHUB_STEP_SUMMARY=str(temp / "summary"))
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((temp / "summary").read_text(), f"Released {'a' * 40} to staging\n")

    def test_the_job_timeout_covers_every_step_timeout(self):
        total = sum(step.get("timeout-minutes", 0) for step in self.job["steps"])
        self.assertGreaterEqual(self.job["timeout-minutes"], total)

    def test_diagnostics_are_collected_before_the_rollback_and_access_closes_last(self):
        self.assertLess(self.names.index("Collect server diagnostics"), self.names.index("Roll back to the previous release"))
        self.assertLess(self.names.index("Roll back to the previous release"), self.names.index("Close temporary SSH and HTTPS access"))


class TestHostStep(unittest.TestCase):
    """The host job's step that reads the server from the Terraform state, without AWS; Terraform is a stub that prints the outputs."""

    def run_step(self, outputs):
        workflow, _ = load_workflow("release-environment.yml")
        step = next(s for s in workflow["jobs"]["host"]["steps"] if s["name"] == "Read the server and settings from remote state")
        with tempfile.TemporaryDirectory(prefix="host-step-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            (temp / "fixture.json").write_text(json.dumps(outputs))
            stub = temp / "bin/terraform"
            stub.write_text(f"#!/usr/bin/env bash\ncat {temp / 'fixture.json'}\n")
            stub.chmod(0o755)
            (temp / "out").touch()
            env = dict(os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", TF_ROOT="infra/environments/staging", ENVIRONMENT="staging",
                       RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(temp / "out"))
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, capture_output=True, text=True)
            written = dict(line.split("=", 1) for line in (temp / "out").read_text().splitlines())
            return result, written

    def host(self, address="203.0.113.20", dns_managed=True):
        return {"instance_name": {"value": "bmh-staging"}, "domain": {"value": "staging.example.test."},
                "host_configuration": {"value": {"bmh_environment": "staging", "bmh_account_id": "123456789012", "bmh_region": "us-east-1",
                                                 "bmh_address": address, "bmh_dns_managed": dns_managed}}}

    def test_an_environment_without_outputs_has_no_host(self):
        for outputs in ({}, {"instance_enabled": {"value": False}}, {"instance_name": {"value": None}}):
            with self.subTest(outputs=outputs):
                result, written = self.run_step(outputs)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(written, {"active": "false"})

    def test_an_active_server_reports_its_address_and_a_configuration_without_the_account_id(self):
        result, written = self.run_step(self.host())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({key: written[key] for key in ("active", "instance", "region", "address", "dns_managed")},
                         {"active": "true", "instance": "bmh-staging", "region": "us-east-1", "address": "203.0.113.20", "dns_managed": "true"})
        # GitHub drops an output that contains the account ID, so the configuration must not hold it.
        self.assertNotRegex(written["configuration"], r"\d{12}")
        configuration = json.loads(written["configuration"])
        self.assertEqual(configuration["bmh_domain"], "staging.example.test")
        self.assertNotIn("bmh_account_id", configuration)

    def test_an_active_server_without_an_address_fails_before_any_deploy(self):
        for address in ("", None):
            with self.subTest(address=address):
                result, written = self.run_step(self.host(address=address))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("::error::", result.stdout)
                self.assertEqual(written, {})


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
    def test_the_init_step_initializes_the_environments_own_root(self):
        init = next(step for step in action_steps("infra-setup") if step["name"] == "Initialize Terraform state")
        self.assertEqual(init["run"].strip(), 'terraform -chdir="$TF_ROOT" init -input=false -lockfile=readonly')

    def test_every_job_that_calls_terraform_sets_up_with_the_action_first(self):
        found = []
        for name, jobs in (("infra.yml", ("plan", "apply")), ("release-environment.yml", ("host",))):
            workflow, _ = load_workflow(name)
            for job_name in jobs:
                steps = workflow["jobs"][job_name]["steps"]
                setup = [i for i, s in enumerate(steps) if s.get("uses") == "./.github/actions/infra-setup"]
                self.assertEqual(len(setup), 1, f"{name}:{job_name}")
                uses_terraform = [i for i, s in enumerate(steps) if re.search(r"(^|\s)terraform\s+-chdir", s.get("run", ""))]
                self.assertTrue(uses_terraform, f"{name}:{job_name}")
                self.assertTrue(all(i > setup[0] for i in uses_terraform), f"{name}:{job_name}")
                found.append(job_name)
        self.assertEqual(found, ["plan", "apply", "host"])
