"""Guard the Infra - Terraform & Ansible workflow contract and destroy allowlist without AWS."""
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
    """infra.yml only decides what runs and when; reusable-terraform.yml and reusable-ansible.yml do the work."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("infra.yml")
        self.jobs = self.workflow["jobs"]
        self.terraform, self.terraform_trigger = load_workflow("reusable-terraform.yml")
        self.terraform_jobs = self.terraform["jobs"]
        self.ansible, self.ansible_trigger = load_workflow("reusable-ansible.yml")

    def test_entry_point_is_pure_glue(self):
        self.assertEqual(list(self.jobs), ["terraform", "configure"])
        self.assertEqual([self.jobs[key]["name"] for key in self.jobs], ["Terraform", "Ansible"])
        self.assertEqual(self.jobs["terraform"]["uses"], "./.github/workflows/reusable-terraform.yml")
        self.assertEqual(self.jobs["configure"]["uses"], "./.github/workflows/reusable-ansible.yml")
        for job in self.jobs.values():
            self.assertNotIn("steps", job)
        self.assertNotIn("needs", self.jobs["terraform"])
        self.assertEqual(self.jobs["configure"]["needs"], "terraform")

    def test_dispatch_does_not_repeat_the_pull_request_checks(self):
        # ci.yml gates infrastructure pull requests (job Infra Lint & Test); plan and apply carry their own guards.
        self.assertNotIn("Lint & Test", json.dumps(self.workflow))
        ci, trigger = load_workflow("ci.yml")
        self.assertEqual(sorted(trigger), ["pull_request", "workflow_dispatch"])
        self.assertEqual(ci["jobs"]["infrastructure"]["name"], "Infra Lint & Test")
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
        for name in ("infra.yml", "reusable-terraform.yml", "reusable-ansible.yml"):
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

    def test_ci_workflow_lists_every_check_and_compares_the_screenshot_css(self):
        ci, trigger = load_workflow("ci.yml")
        self.assertEqual([job["name"] for job in ci["jobs"].values()], [
            "Detect Changed Files", "Infra Lint & Test", "Unit Tests", "Integration & Browser Tests",
            "Deployment & Recovery Tests", "Visual Tests", "Compare Screenshot CSS"])
        self.assertEqual(set(ci["jobs"]["css"]["needs"]), {"changes", "integration", "visual"})
        for name in ("unit", "integration", "recovery", "visual"):
            self.assertEqual(ci["jobs"][name]["if"], "${{ needs.changes.outputs.app == 'true' }}")
        self.assertEqual(ci["jobs"]["infrastructure"]["if"], "${{ needs.changes.outputs.infra == 'true' }}")
        self.assertEqual(ci["jobs"]["changes"]["permissions"], {"contents": "read", "pull-requests": "read"})
        self.assertTrue(ci["concurrency"]["cancel-in-progress"])
        granted = [ci.get("permissions", {})] + [job.get("permissions", {}) for job in ci["jobs"].values()]
        for permissions in granted:
            self.assertNotIn("write", permissions.values())
            self.assertNotIn("id-token", permissions)

    def test_changed_files_select_the_same_check_groups_as_before(self):
        ci, trigger = load_workflow("ci.yml")
        step = ci["jobs"]["changes"]["steps"][0]
        self.assertEqual(step["with"]["predicate-quantifier"], "some-with-excludes")
        filters = yaml.safe_load(step["with"]["filters"])

        def matches(rules, path):
            def regex(rule):
                glob = re.escape(rule.lstrip("!")).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
                return re.fullmatch(glob, path) is not None
            included = any(regex(rule) for rule in rules if not rule.startswith("!"))
            return included and not any(regex(rule) for rule in rules if rule.startswith("!"))

        def classify(*paths):
            app = any(matches(filters["app"], p) or matches(filters["app_shared"], p) for p in paths)
            return app, any(matches(filters["infra"], p) for p in paths)

        table = [
            (["docs/TESTING.md", "README.md"], False, False), ([], False, False),
            (["app/models.py"], True, False), (["tests/unit/test_backup_health.py"], True, False),
            (["Dockerfile"], True, False), (["infra/modules/environment/main.tf"], False, True),
            (["scripts/ci/host.sh"], False, True), (["versions.env"], False, True),
            (["tests/unit/test_publish_images.py"], False, True), (["tests/unit/test_deploy_scripts.py"], False, True),
            (["tests/unit/test_check_syntax.py"], False, True), (["tests/unit/test_update_references.py"], False, True),
            (["scripts/ci/check_syntax.py"], False, True), (["scripts/setup_credentials.py"], True, True),
            (["scripts/runner_access.py"], True, True), (["tests/staging/acceptance.py"], True, True),
            (["requirements/base.txt"], False, True), (["infra/README.md"], True, True),
            (["docs/AWS_SETUP.md"], False, False), (["infra/environments/staging/README.md"], False, True),
            ([".github/workflows/ci.yml"], True, True), ([".github/workflows/infra.yml"], False, True),
            ([".github/workflows/reusable-ansible.yml"], False, True),
            ([".github/actions/build-images/action.yml"], True, True),
            ([".github/actions/infra-setup/action.yml"], False, True),
            (["app/models.py", "infra/README.md"], True, True),
        ]
        for paths, app, infra in table:
            with self.subTest(paths=paths):
                self.assertEqual(classify(*paths), (app, infra))
        outputs = ci["jobs"]["changes"]["outputs"]
        for value in outputs.values():
            self.assertIn("github.event_name == 'workflow_dispatch'", value)

    def test_infrastructure_checks_are_aws_free(self):
        job = load_workflow("ci.yml")[0]["jobs"]["infrastructure"]
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertNotIn("id-token", json.dumps(job))
        self.assertNotIn("aws-actions", json.dumps(job))


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestUpdateScreenshotsWorkflow(unittest.TestCase):
    """update-screenshots.yml is manual only and ends by starting ci.yml on the branch it pushed."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("update-screenshots.yml")
        self.job = self.workflow["jobs"]["screenshots"]

    def test_manual_trigger_name_and_run_title(self):
        self.assertEqual(list(self.trigger), ["workflow_dispatch"])
        self.assertEqual(self.workflow["name"], "Update Screenshots")
        self.assertEqual(self.workflow["run-name"], "${{ github.ref_name }}: Update Screenshots")
        self.assertEqual(list(self.workflow["jobs"]), ["screenshots"])
        self.assertFalse(self.workflow["concurrency"]["cancel-in-progress"])

    def test_permissions_are_minimal(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.job["permissions"],
                         {"contents": "write", "pull-requests": "write", "actions": "write"})

    def test_last_step_starts_ci_on_the_new_branch(self):
        self.assertEqual(self.job["steps"][-1]["run"].splitlines()[-1], 'gh workflow run ci.yml --ref "$branch"')


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestCdWorkflow(unittest.TestCase):
    """cd.yml publishes the images after a merge to main and deploys them to staging; the work is in scripts/ci."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("cd.yml")
        self.jobs = self.workflow["jobs"]
        self.deploy = self.jobs["deploy"]
        self.text = (ROOT / ".github/workflows/cd.yml").read_text()

    def test_name_triggers_and_dispatch_inputs(self):
        self.assertEqual(self.workflow["name"], "CD")
        self.assertEqual(sorted(self.trigger), ["push", "workflow_dispatch"])
        self.assertEqual(self.trigger["push"]["branches"], ["main"])
        ignored = self.trigger["push"]["paths-ignore"]
        for pattern in ("docs/**", "**.md", "infra/bootstrap/**", "infra/environments/**", "infra/modules/**"):
            self.assertIn(pattern, ignored)
        for pattern in ("infra/ansible/**", "scripts/**", ".github/workflows/cd.yml"):
            self.assertNotIn(pattern, ignored)
        inputs = self.trigger["workflow_dispatch"]["inputs"]
        self.assertEqual(list(inputs), ["environment", "action", "revision", "migration_mode"])
        self.assertEqual(inputs["environment"]["options"], ["staging"])
        self.assertEqual(inputs["action"]["options"], ["Build & Deploy", "Deploy Existing Image"])
        self.assertEqual(inputs["action"]["default"], "Build & Deploy")
        self.assertEqual(inputs["revision"]["type"], "string")
        self.assertEqual(inputs["migration_mode"]["options"], ["compatible-migrations", "maintenance"])
        self.assertEqual(inputs["migration_mode"]["default"], "compatible-migrations")

    def test_run_title_is_environment_and_action(self):
        self.assertEqual(
            self.workflow["run-name"],
            "${{ inputs.environment || 'staging' }}: ${{ inputs.action || 'Build & Deploy' }}")

    def test_job_names_and_order(self):
        self.assertEqual(list(self.jobs), ["publish", "host", "deploy"])
        self.assertEqual([job["name"] for job in self.jobs.values()], ["Docker Build, Test & Push Images To GHCR", "Terraform Reads Remote State In S3", "Ansible Deploy"])
        self.assertNotIn("needs", self.jobs["publish"])
        self.assertNotIn("needs", self.jobs["host"])
        self.assertEqual(self.deploy["needs"], ["publish", "host"])

    def test_permissions_are_least_privilege_per_job(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["publish"]["permissions"], {"contents": "read", "packages": "write"})
        self.assertEqual(self.jobs["host"]["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(self.deploy["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})

    def test_concurrency_queues_runs_and_the_deploy_shares_the_hosts_lock_with_infra(self):
        infra = load_workflow("infra.yml")[0]["concurrency"]
        group = self.workflow["concurrency"]["group"]
        self.assertEqual(
            group,
            "${{ github.ref == 'refs/heads/main' && format('{0}-deploy', inputs.environment || 'staging') || format('other-deploy-{0}', github.run_id) }}")
        # Main pushes and main dispatches share staging-deploy; a dispatch from another ref gets a unique group.
        match = re.fullmatch(r"\$\{\{ github\.ref == '(refs/heads/main)' && format\('(\{0\}-deploy)', inputs\.environment \|\| 'staging'\) \|\| format\('(other-deploy-\{0\})', github\.run_id\) \}\}", group)
        self.assertIsNotNone(match, group)

        def resolve(ref, run_id, environment=None):
            main, shared, other = match.groups()
            return shared.format(environment or "staging") if ref == main else other.format(run_id)

        self.assertEqual(resolve("refs/heads/main", 1), "staging-deploy")
        self.assertEqual(resolve("refs/heads/main", 2, "staging"), "staging-deploy")
        self.assertNotEqual(resolve("refs/heads/feature", 3), resolve("refs/heads/main", 3))
        self.assertNotEqual(resolve("refs/heads/feature", 3), resolve("refs/heads/feature", 4))
        self.assertFalse(self.workflow["concurrency"]["cancel-in-progress"])
        self.assertEqual(self.deploy["concurrency"]["group"], infra["group"].replace("inputs.environment", "inputs.environment || 'staging'"))
        self.assertFalse(self.deploy["concurrency"]["cancel-in-progress"])
        for name in ("publish", "host"):
            self.assertNotIn("concurrency", self.jobs[name])

    def test_deploy_job_uses_the_staging_environment_and_the_documented_settings(self):
        self.assertEqual(self.deploy["environment"], "staging")
        self.assertEqual(self.deploy["timeout-minutes"], 50)
        env = self.deploy["env"]
        self.assertEqual(env["ALLOWED_CIDRS"], "${{ vars.STAGING_ALLOWED_CIDRS }}")
        self.assertEqual(env["TF_IN_AUTOMATION"], "true")
        self.assertEqual(env["TF_INPUT"], "false")
        self.assertEqual(env["MIGRATION_MODE"], "${{ inputs.migration_mode || 'compatible-migrations' }}")
        # The registry token is visible only to the steps that talk to the registry.
        self.assertNotIn("GHCR_TOKEN", env)
        self.assertNotIn("GHCR_USERNAME", env)
        self.assertNotIn("GHCR_TOKEN", self.jobs["publish"]["env"])
        self.assertNotIn("GHCR_USER", self.jobs["publish"]["env"])
        for job, user, commands in (
                ("deploy", "GHCR_USERNAME", ("prepare_release", "deploy_release")),
                ("publish", "GHCR_USER", ("publish_images.py status", "publish_images.py publish"))):
            with_token = [step for step in self.jobs[job]["steps"] if "GHCR_TOKEN" in step.get("env", {})]
            self.assertEqual(len(with_token), 2, job)
            for step, command in zip(with_token, commands):
                self.assertIn(command, step["run"])
                self.assertEqual(step["env"][user], "${{ github.actor }}")
                self.assertEqual(step["env"]["GHCR_TOKEN"], "${{ github.token }}")
        self.assertIn("inputs.revision", env["REVISION"])
        self.assertIn("github.sha", env["REVISION"])
        # The read-only host job must stay free of an environment, so it keeps the plan role's OIDC subject.
        self.assertNotIn("environment", self.jobs["host"])
        self.assertNotIn("environment", self.jobs["publish"])

    def test_host_job_reads_state_with_the_plan_role_and_reports_active(self):
        steps = self.jobs["host"]["steps"]
        setup = next(step for step in steps if step.get("uses") == "./.github/actions/infra-setup")
        self.assertEqual(setup["with"], {"role": "plan"})
        self.assertEqual(self.jobs["host"]["outputs"], {"active": "${{ steps.host.outputs.active }}"})
        self.assertNotIn("if", self.jobs["host"])
        guard = steps[0]
        self.assertEqual(guard["name"], "Require main")
        self.assertEqual(guard["if"], "${{ github.ref != 'refs/heads/main' }}")
        self.assertIn("::error::CD only publishes and deploys from main.", guard["run"])
        self.assertIn("exit 1", guard["run"])
        manual = next(step for step in steps if step.get("run") == "bash scripts/ci/host.sh require_active")
        self.assertEqual(manual["if"], "${{ github.event_name == 'workflow_dispatch' }}")
        note = next(step for step in steps if "GITHUB_STEP_SUMMARY" in step.get("run", ""))
        self.assertIn("github.event_name == 'push'", note["if"])
        self.assertEqual(steps[-1]["run"], "bash scripts/ci/terraform.sh cleanup")
        self.assertEqual(steps[-1]["if"], "${{ always() && github.ref == 'refs/heads/main' }}")

    def test_deploy_job_steps_run_in_the_safe_order(self):
        steps = self.deploy["steps"]
        order = [step.get("run", step.get("uses")) for step in steps]
        self.assertEqual(order, [
            "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
            "./.github/actions/infra-setup",
            "bash scripts/ci/host.sh host_info",
            "bash scripts/ci/host.sh require_active",
            "bash scripts/ci/host.sh require_main_revision",
            "bash scripts/ci/host.sh install_tools browser",
            'git checkout --detach "$REVISION"',
            "bash scripts/ci/host.sh check_playbook",
            "bash scripts/ci/host.sh check_secrets",
            "bash scripts/ci/host.sh prepare_release",
            "bash scripts/ci/host.sh deploy_release",
            "bash scripts/ci/host.sh check_release",
            "bash scripts/ci/host.sh diagnose_host",
            "bash scripts/ci/terraform.sh cleanup\nrm -f \"$RUNNER_TEMP/release.json\"\n",
            "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",
        ])
        self.assertEqual(steps[0]["with"], {"persist-credentials": False, "fetch-depth": 0})
        self.assertEqual(steps[1]["with"], {"role": "apply"})
        for step in steps[-2:]:
            self.assertEqual(step["if"], "${{ always() }}")
        self.assertEqual(steps[-1]["with"]["path"], "test-artifacts/staging/")

    def test_a_failed_deploy_prints_server_diagnostics_without_the_registry_token(self):
        steps = self.deploy["steps"]
        names = [step.get("name") for step in steps]
        step = steps[names.index("Collect server diagnostics")]
        self.assertEqual(names.index("Check staging HTTPS, assets and deployed version") + 1, names.index("Collect server diagnostics"))
        self.assertEqual(names.index("Collect server diagnostics") + 1, names.index("Remove temporary files"))
        self.assertEqual(step["if"], "${{ failure() }}")
        self.assertIs(step["continue-on-error"], True)
        self.assertEqual(step["run"], "bash scripts/ci/host.sh diagnose_host")
        self.assertNotIn("env", step)
        self.assertNotIn("GHCR_TOKEN", yaml.safe_dump(step))
        self.assertEqual(self.deploy["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})

    def test_deploys_only_from_main_and_only_after_the_other_jobs(self):
        # publish and deploy gate on main as a whole condition; host has none and fails loudly in its first step.
        self.assertTrue(self.jobs["publish"]["if"].startswith("${{ github.ref == 'refs/heads/main' && ("))
        self.assertRegex(self.deploy["if"], r"^!cancelled\(\) && github\.ref == 'refs/heads/main' &&")
        self.assertNotIn("if", self.jobs["host"])
        self.assertIn("inputs.action == 'Build & Deploy'", self.jobs["publish"]["if"])
        self.assertIn("github.event_name == 'push'", self.jobs["publish"]["if"])
        condition = self.deploy["if"]
        self.assertIn("needs.host.outputs.active == 'true'", condition)
        self.assertIn("needs.host.result == 'success'", condition)
        self.assertIn('["success","skipped"]', condition)
        self.assertIn("needs.publish.result", condition)

    def test_publish_skips_everything_when_the_images_exist(self):
        steps = self.jobs["publish"]["steps"]
        status = next(step for step in steps if step.get("id") == "status")
        self.assertEqual(status["run"], 'python3 scripts/ci/publish_images.py status >> "$GITHUB_OUTPUT"')
        skipped = "${{ steps.status.outputs.exists != 'true' }}"
        by_name = {step["name"]: step for step in steps}
        for name in ("Build the application, Nginx and test tools", "Start disposable application, MySQL, Redis and SMTP",
                     "Check fresh database startup", "Smoke-test login, PDF/email sharing and CSRF/AJAX",
                     "Push the tested images to GHCR"):
            self.assertEqual(by_name[name]["if"], skipped, name)
        self.assertEqual(by_name["Push the tested images to GHCR"]["run"],
                         'python3 scripts/ci/publish_images.py publish >> "$GITHUB_OUTPUT"')
        self.assertEqual(self.jobs["publish"]["env"]["REVISION"], "${{ github.sha }}")

    def test_inputs_reach_shell_only_through_env(self):
        for job in self.jobs.values():
            for step in job["steps"]:
                self.assertNotIn("${{", step.get("run", ""), step.get("name"))


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestWorkflowNamingConvention(unittest.TestCase):
    """Workflows, jobs, actions and run titles are named like the infra pipeline so they cannot drift."""

    ENTRY = ["cd.yml", "ci.yml", "infra.yml", "update-screenshots.yml"]
    REUSABLE = ["reusable-ansible.yml", "reusable-terraform.yml"]
    VAGUE = {"Application", "Infrastructure", "Checks", "Release", "Staging"}

    def setUp(self):
        self.workflows = {name: load_workflow(name) for name in self.ENTRY + self.REUSABLE}

    def test_only_the_expected_workflow_files_exist(self):
        found = sorted(path.name for path in (ROOT / ".github/workflows").glob("*.yml"))
        self.assertEqual(found, sorted(self.ENTRY + self.REUSABLE),
                         "Name new workflows like the infra pipeline (reusable-<tool>.yml for workflow_call "
                         "files), then update ENTRY/REUSABLE in this test")

    def test_reusable_workflows_are_call_only_and_have_no_run_title(self):
        for name in self.REUSABLE:
            workflow, trigger = self.workflows[name]
            self.assertEqual(list(trigger), ["workflow_call"], name)
            self.assertNotIn("run-name", workflow, name)

    def test_entry_workflows_have_a_real_trigger_and_a_run_title(self):
        for name in self.ENTRY:
            workflow, trigger = self.workflows[name]
            self.assertTrue(set(trigger) & {"push", "pull_request", "workflow_dispatch"}, name)
            self.assertNotIn("workflow_call", trigger, name)
            self.assertIn(": ", workflow.get("run-name", ""), name)

    def test_names_are_present_and_never_a_vague_noun(self):
        for name, (workflow, _) in self.workflows.items():
            names = [workflow.get("name")] + [job.get("name") for job in workflow["jobs"].values()]
            for value in names:
                self.assertTrue(value, f"{name} needs a workflow name and a name on every job")
                self.assertNotIn(value, self.VAGUE, f"{name}: '{value}' tells nothing; name the tool and verb")

    def test_run_titles_are_environment_or_ref_then_action(self):
        titles = {name: self.workflows[name][0]["run-name"] for name in self.ENTRY}
        self.assertEqual(titles, {
            "ci.yml": "${{ github.event_name == 'pull_request' && format('PR #{0}', "
                      "github.event.pull_request.number) || github.ref_name }}: Lint & Test",
            "cd.yml": "${{ inputs.environment || 'staging' }}: ${{ inputs.action || 'Build & Deploy' }}",
            "infra.yml": "${{ inputs.environment }}: ${{ inputs.action }}",
            "update-screenshots.yml": "${{ github.ref_name }}: Update Screenshots"})

    def test_dispatch_actions_are_pinned_so_a_rename_updates_test_and_docs(self):
        options = {name: self.workflows[name][1]["workflow_dispatch"]["inputs"]["action"]["options"]
                   for name in ("cd.yml", "infra.yml")}
        self.assertEqual(options, {
            "cd.yml": ["Build & Deploy", "Deploy Existing Image"],
            "infra.yml": ["Terraform Plan", "Terraform Apply & Ansible Configure", "Terraform Destroy",
                          "Ansible Configure"]})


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
