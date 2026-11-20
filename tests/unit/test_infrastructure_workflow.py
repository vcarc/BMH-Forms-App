"""Guard the Infra - Terraform workflow contract and destroy allowlist without AWS."""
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
    """infra.yml is the only Terraform workflow: run by hand or called by CD. CD does the Ansible work."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("infra.yml")
        self.jobs = self.workflow["jobs"]

    def test_one_workflow_with_a_plan_and_an_apply_job_and_no_configure_action(self):
        self.assertEqual([job["name"] for job in self.jobs.values()], ["Terraform Plan Infrastructure", "Terraform Apply Infrastructure"])
        self.assertEqual(self.jobs["apply"]["needs"], "plan")
        self.assertNotIn("Configure", (ROOT / ".github/workflows/infra.yml").read_text())
        self.assertFalse((ROOT / ".github/workflows/reusable-terraform.yml").exists())

    def test_dropdown_and_run_title(self):
        action = self.trigger["workflow_dispatch"]["inputs"]["action"]
        self.assertEqual(action["options"], ["Plan", "Apply", "Destroy"])
        self.assertEqual(action["default"], "Plan")
        self.assertEqual(self.workflow["run-name"], "${{ inputs.environment }}: ${{ inputs.action }}")

    def test_actions_are_compared_exactly_never_parsed_from_text(self):
        text = (ROOT / ".github/workflows/infra.yml").read_text()
        self.assertNotIn("startsWith", text)
        env = self.workflow["env"]
        self.assertEqual(env["ACTION"], "${{ inputs.action == 'Apply' && 'apply' || inputs.action == 'Destroy' && 'destroy' || 'plan' }}")
        self.assertEqual(env["MODE"], "${{ inputs.action == 'Destroy' && 'destroy' || 'apply' }}")
        self.assertIn("inputs.action != 'Plan'", self.jobs["apply"]["if"])

    def test_run_by_hand_or_called_with_the_same_inputs(self):
        self.assertEqual(set(self.trigger), {"workflow_dispatch", "workflow_call"})
        call = self.trigger["workflow_call"]
        self.assertEqual(list(call["inputs"]), ["environment", "action", "keep_server_as_is"])
        self.assertEqual(list(self.trigger["workflow_dispatch"]["inputs"]), ["environment", "action"])
        self.assertEqual(call["outputs"]["server_exists"]["value"], "${{ jobs.plan.outputs.server_exists }}")

    def test_one_lock_per_environment_shared_with_the_deploy_and_none_for_pull_request_plans(self):
        # Defined once here, so CD's calling job must not set the same group (a caller and callee with one group deadlock).
        group = self.workflow["concurrency"]["group"]
        self.assertIn("pull_request", group)
        self.assertIn("format('{0}-host', inputs.environment)", group)
        self.assertFalse(self.workflow["concurrency"]["cancel-in-progress"])

    def test_the_oidc_token_is_granted_per_job_only(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        for job in self.jobs.values():
            self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write"})

    def test_plan_has_no_environment_and_changes_nothing(self):
        # A job with an environment gets an environment OIDC subject, which the read-only plan role does not trust.
        plan = self.jobs["plan"]
        self.assertNotIn("environment", plan)
        self.assertNotIn('terraform -chdir="$TF_DIR" apply', json.dumps(plan))
        self.assertEqual(self.workflow["env"]["ALLOWED_CIDRS"], "${{ vars.STAGING_ALLOWED_CIDRS }}")

    def test_plan_steps_run_in_order_and_only_a_destroy_switches_the_instance_off(self):
        steps = {step["name"]: step for step in self.jobs["plan"]["steps"]}
        names = list(steps)
        self.assertEqual(names[:2], ["Check out source", "Set up Terraform with the plan role"])
        order = ["Create the Terraform plan file", "Check the plan against the plan policy", "Show the plan on the run page"]
        self.assertEqual([name for name in names if name in order], order)
        text = steps["Create the Terraform plan file"]["run"]
        self.assertEqual(text.count("-var"), 2)
        # A pull request plan must not read the live firewall (a deploy in flight opens it for its runner and that looks like drift),
        # and takes no state lock, so a preview can never make a deploy fail on it.
        self.assertIn('if [ "$GITHUB_EVENT_NAME" = pull_request ]; then args+=(-refresh=false -lock=false); fi', text)
        self.assertIn('[ "$ACTION" = destroy ]', text)
        self.assertIn('[ "$KEEP_SERVER" = true ] && [ "$SERVER_EXISTS" != true ]', text)
        self.assertIn("infra/plan-policy.jq", steps["Check the plan against the plan policy"]["run"])

    def test_server_existence_is_read_from_state_before_planning_when_asked(self):
        names = [step["name"] for step in self.jobs["plan"]["steps"]]
        self.assertLess(names.index("Check whether staging server exists"), names.index("Create the Terraform plan file"))
        step = self.jobs["plan"]["steps"][names.index("Check whether staging server exists")]
        self.assertEqual(step["if"], "${{ inputs.keep_server_as_is }}")
        self.assertIn("output -json", step["run"])
        self.assertIn("instance_enabled", step["run"])
        self.assertIn("Staging is off.", step["run"])
        self.assertEqual(self.trigger["workflow_call"]["outputs"]["server_exists"]["value"],
                         "${{ jobs.plan.outputs.server_exists }}")

    def test_apply_job_applies_the_saved_plan_from_main_only(self):
        apply = self.jobs["apply"]
        self.assertEqual(apply["environment"], "${{ inputs.environment }}")
        self.assertEqual(apply["if"], "${{ needs.plan.outputs.changes == 'true' && github.ref == 'refs/heads/main' && inputs.action != 'Plan' }}")
        runs = [step.get("run", "") for step in apply["steps"]]
        self.assertTrue(any("sha256sum --check" in run for run in runs))
        self.assertTrue(any("infra/plan-policy.jq" in run for run in runs))
        self.assertIn('terraform -chdir="$TF_DIR" apply "$RUNNER_TEMP/plan/plan.tfplan"', runs)
        self.assertNotIn("instance_enabled", json.dumps(apply))
        self.assertNotIn("-var", json.dumps(apply))

    def test_workflows_use_the_setup_action_and_variables_are_repository_level(self):
        for name in ("plan", "apply"):
            uses = [step.get("uses") for step in self.jobs[name]["steps"]]
            self.assertIn("./.github/actions/infra-setup", uses)
        env = self.workflow["env"]
        self.assertEqual(env["ALLOWED_CIDRS"], "${{ vars.STAGING_ALLOWED_CIDRS }}")
        # The account and regions are reviewed in terraform.tfvars.json, so no repository variable can change them.
        for variable in ("AWS_ACCOUNT_ID", "AWS_REGION", "SSM_REGION"):
            self.assertNotIn(variable, env)

    def test_removed_terraform_script_has_no_callers(self):
        self.assertFalse((ROOT / "scripts/ci/terraform.sh").exists())
        self.assertFalse((ROOT / ".github/actions/infra-verify-plan").exists())
        for path in (ROOT / ".github").rglob("*.y*ml"):
            self.assertNotIn("terraform.sh", path.read_text(), str(path))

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
            (["app/models.py"], True, False), (["tests/unit/test_backup_scripts.py"], True, False),
            (["Dockerfile"], True, False), (["infra/modules/environment/main.tf"], False, True),
            (["scripts/ci/publish_images.py"], False, True), (["scripts/deploy.sh"], True, True),
            (["deploy/systemd/bmh-backup@.service"], True, True), (["versions.env"], True, True),
            (["tests/unit/test_publish_images.py"], False, True), (["tests/unit/test_deploy_steps.py"], False, True),
            (["tests/staging/acceptance.py"], True, True),
            (["requirements/base.txt"], False, True), (["infra/README.md"], True, True),
            (["docs/AWS_SETUP.md"], False, False), (["infra/environments/staging/README.md"], False, True),
            ([".github/workflows/ci.yml"], True, True), ([".github/workflows/infra.yml"], False, True),
            ([".github/actions/ssh-access/action.yml"], False, True),
            ([".github/actions/bake/action.yml"], True, True),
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
        self.assertEqual(sorted(self.trigger), ["pull_request", "push", "workflow_dispatch"])
        self.assertEqual(self.trigger["push"]["branches"], ["main"])
        ignored = self.trigger["push"]["paths-ignore"]
        for pattern in ("docs/**", "**.md", "infra/bootstrap/**"):
            self.assertIn(pattern, ignored)
        # Staging infrastructure changes reach Terraform now, so they must not be hidden.
        for pattern in ("infra/environments/**", "infra/modules/**", "infra/ansible/**", "scripts/**", ".github/workflows/cd.yml"):
            self.assertNotIn(pattern, ignored)
        self.assertIn("infra/environments/**", self.trigger["pull_request"]["paths"])
        inputs = self.trigger["workflow_dispatch"]["inputs"]
        self.assertEqual(list(inputs), ["environment", "action", "revision"])
        self.assertEqual(inputs["environment"]["options"], ["staging"])
        self.assertEqual(inputs["action"]["options"], ["Build & Deploy", "Deploy Existing Image"])
        self.assertEqual(inputs["action"]["default"], "Build & Deploy")
        self.assertEqual(inputs["revision"]["type"], "string")

    def test_run_title_is_environment_and_action(self):
        self.assertEqual(
            self.workflow["run-name"],
            "${{ github.event_name == 'pull_request' && format('PR #{0}', github.event.pull_request.number) || inputs.environment || 'staging' }}: "
            "${{ github.event_name == 'pull_request' && 'Terraform Plan' || inputs.action || 'Build & Deploy' }}")

    def test_job_names_and_order(self):
        self.assertEqual(list(self.jobs), ["publish", "terraform", "host", "deploy"])
        self.assertEqual([job["name"] for job in self.jobs.values()], [
            "Docker Build, Test & Push Images To GHCR", "Terraform Sync Infrastructure",
            "Terraform Reads S3 Remote State", "Ansible Configure Server & Deploy App"])
        self.assertNotIn("needs", self.jobs["publish"])
        self.assertNotIn("needs", self.jobs["terraform"])
        self.assertEqual(self.jobs["host"]["needs"], "terraform")
        self.assertEqual(self.deploy["needs"], ["publish", "terraform", "host"])

    def test_terraform_plans_on_every_run_and_applies_on_main_only(self):
        job = self.jobs["terraform"]
        self.assertEqual(job["uses"], "./.github/workflows/infra.yml")
        self.assertEqual(job["with"]["action"], "${{ github.ref == 'refs/heads/main' && 'Apply' || 'Plan' }}")
        self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(job["if"], "${{ inputs.action != 'Deploy Existing Image' }}")
        self.assertIs(job["with"]["keep_server_as_is"], True)
        # The lock is set once, inside infra.yml; a second group here would deadlock with it.
        self.assertNotIn("concurrency", job)
        # Deploy needs the Terraform job green; an apply with no changes is a green job whose apply step is skipped.
        self.assertIn("needs.terraform.result == 'success'", self.deploy["if"])

    def test_host_and_deploy_are_skipped_not_failed_when_staging_is_off(self):
        for job in (self.jobs["host"], self.jobs["deploy"]):
            self.assertIn("needs.terraform.outputs.server_exists == 'true'", job["if"])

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
        self.assertIn("format('{0}-host', inputs.environment)", infra["group"])
        self.assertEqual(self.deploy["concurrency"]["group"], "${{ inputs.environment || 'staging' }}-host")
        self.assertFalse(self.deploy["concurrency"]["cancel-in-progress"])
        for name in ("publish", "host"):
            self.assertNotIn("concurrency", self.jobs[name])

    def test_deploy_job_uses_the_staging_environment_and_the_documented_settings(self):
        self.assertEqual(self.deploy["environment"], "staging")
        self.assertEqual(self.deploy["timeout-minutes"], 75)
        env = self.deploy["env"]
        # The deploy job never touches Terraform: the server settings come from the host job.
        for name in ("TF_IN_AUTOMATION", "ALLOWED_CIDRS"):
            self.assertNotIn(name, env)
        # The registry token is visible only to the steps that talk to the registry.
        self.assertNotIn("GHCR_TOKEN", env)
        self.assertNotIn("GHCR_USERNAME", env)
        self.assertNotIn("GHCR_TOKEN", self.jobs["publish"]["env"])
        self.assertNotIn("GHCR_USER", self.jobs["publish"]["env"])
        for job, user, names in (
                ("deploy", "GHCR_USER", ["Find the image digests of the revision"]),
                ("publish", "GHCR_USER", ["Check whether the images are already published", "Push the tested images to GHCR"])):
            with_token = [step for step in self.jobs[job]["steps"] if "GHCR_TOKEN" in step.get("env", {})]
            deploying = [step["name"] for step in with_token]
            self.assertEqual(deploying, names if job == "publish" else names + ["Deploy the release with Ansible", "Roll back to the previous release"], job)
            for step in with_token:
                self.assertEqual(step["env"].get(user, step["env"].get("GHCR_USERNAME")), "${{ github.actor }}")
                self.assertEqual(step["env"]["GHCR_TOKEN"], "${{ github.token }}")
        self.assertIn("inputs.revision", env["REVISION"])
        self.assertIn("github.sha", env["REVISION"])
        # The read-only host job must stay free of an environment, so it keeps the plan role's OIDC subject.
        self.assertNotIn("environment", self.jobs["host"])
        self.assertNotIn("environment", self.jobs["publish"])

    def test_host_job_reads_state_with_the_plan_role_and_reports_the_server(self):
        steps = self.jobs["host"]["steps"]
        setup = next(step for step in steps if step.get("uses") == "./.github/actions/infra-setup")
        self.assertEqual(setup["with"], {"role": "plan"})
        self.assertEqual(self.jobs["host"]["outputs"], {
            "active": "${{ steps.host.outputs.active }}", "instance": "${{ steps.host.outputs.instance }}",
            "region": "${{ steps.host.outputs.region }}", "configuration": "${{ steps.host.outputs.configuration }}"})
        self.assertEqual(self.jobs["host"]["if"],
                         "${{ !cancelled() && github.event_name != 'pull_request' && (needs.terraform.result == 'success' || (inputs.action == 'Deploy Existing Image' && needs.terraform.result == 'skipped')) && (needs.terraform.outputs.server_exists == 'true' || github.event_name == 'workflow_dispatch') }}")
        guard = steps[0]
        self.assertEqual(guard["name"], "Require main")
        self.assertEqual(guard["if"], "${{ github.ref != 'refs/heads/main' }}")
        self.assertIn("::error::CD only publishes and deploys from main.", guard["run"])
        self.assertIn("exit 1", guard["run"])
        self.assertEqual(next(step for step in steps if step.get("id") == "host")["run"], "bash scripts/ci/read_host_outputs.sh")
        self.assertIn("terraform -chdir=\"$TF_DIR\" output -json", (ROOT / "scripts/ci/read_host_outputs.sh").read_text())
        manual = next(step for step in steps if step["name"] == "Require an active host for a manual deployment")
        self.assertIn("github.event_name == 'workflow_dispatch'", manual["if"])
        # On a push this job only runs when the server exists, so it needs no "no server" note.
        self.assertFalse(any("GITHUB_STEP_SUMMARY" in step.get("run", "") for step in steps))
        self.assertEqual(steps[-1]["if"], "${{ always() && github.ref == 'refs/heads/main' }}")

    def test_deploy_job_steps_run_in_the_safe_order(self):
        steps = self.deploy["steps"]
        names = [step["name"] for step in steps]
        self.assertEqual(names, [
            "Check out source and history", "Require main", "Read the account and regions from the environment configuration",
            "Sign in to AWS with the deploy role", "Install Ansible, the checks and the browser",
            "Check out the revision to deploy", "Find the image digests of the revision",
            "Write the release settings", "Open temporary SSH and HTTPS access", "Configure the server with Ansible",
            "Deploy the release with Ansible",
            "Check staging HTTPS, assets and deployed version", "Roll back to the previous release", "Collect server diagnostics",
            "Close temporary SSH and HTTPS access", "Remove temporary files", "Upload staging acceptance results"])
        self.assertEqual(steps[0]["with"], {"persist-credentials": False, "fetch-depth": 0})
        by_name = dict(zip(names, steps))
        # The deploy role, never the apply role, and no Terraform in this job.
        self.assertIn("-deploy", by_name["Sign in to AWS with the deploy role"]["with"]["role-to-assume"])
        self.assertNotIn("infra-setup", yaml.safe_dump(self.deploy))
        self.assertNotIn("terraform -chdir", yaml.safe_dump(self.deploy))
        self.assertEqual(by_name["Open temporary SSH and HTTPS access"]["with"]["ports"], "22 443")
        # Everything that talks to the server sits between opening and closing; the close always runs.
        opened, closed = names.index("Open temporary SSH and HTTPS access"), names.index("Close temporary SSH and HTTPS access")
        for name in ("Configure the server with Ansible", "Deploy the release with Ansible", "Check staging HTTPS, assets and deployed version", "Collect server diagnostics"):
            self.assertLess(opened, names.index(name))
            self.assertLess(names.index(name), closed)
        self.assertEqual(steps[closed]["uses"], "./.github/actions/ssh-close")
        self.assertEqual(steps[closed]["if"], "${{ always() }}")
        self.assertEqual(steps[-1]["if"], "${{ always() }}")
        # The revision is deployed from its own folder, so an old revision cannot remove this workflow's actions.
        self.assertIn("git worktree add", by_name["Check out the revision to deploy"]["run"])
        for name in ("Deploy the release with Ansible", "Check staging HTTPS, assets and deployed version"):
            self.assertEqual(by_name[name]["working-directory"], "${{ runner.temp }}/release")
        self.assertIn("publish_images.py resolve", by_name["Find the image digests of the revision"]["run"])
        self.assertIn("acceptance.py", by_name["Check staging HTTPS, assets and deployed version"]["run"])
        # Configure (its first play checks the secrets with the deploy role) runs from the revision, after SSH opens and before the deploy.
        configure = by_name["Configure the server with Ansible"]
        self.assertEqual(configure["working-directory"], "${{ runner.temp }}/release")
        self.assertIn('configure.yml --extra-vars "@$RUNNER_TEMP/release.json"', configure["run"])
        self.assertLess(names.index("Write the release settings"), names.index("Configure the server with Ansible"))
        self.assertLess(opened, names.index("Configure the server with Ansible"))
        self.assertLess(names.index("Configure the server with Ansible"), names.index("Deploy the release with Ansible"))
        self.assertEqual(steps[names.index("Collect server diagnostics")]["if"], "${{ failure() }}")
        self.assertNotIn("setup_credentials", (ROOT / ".github/workflows/cd.yml").read_text())

    def test_a_failed_deploy_prints_server_diagnostics_without_the_registry_token(self):
        steps = self.deploy["steps"]
        names = [step.get("name") for step in steps]
        step = steps[names.index("Collect server diagnostics")]
        self.assertEqual(names.index("Roll back to the previous release") + 1, names.index("Collect server diagnostics"))
        self.assertEqual(names.index("Collect server diagnostics") + 1, names.index("Close temporary SSH and HTTPS access"))
        self.assertEqual(step["if"], "${{ failure() }}")
        self.assertIs(step["continue-on-error"], True)
        self.assertNotIn("env", step)
        self.assertNotIn("GHCR_TOKEN", yaml.safe_dump(step))
        self.assertEqual(self.deploy["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})

    def test_a_failed_live_site_check_rolls_back_to_the_recorded_release_and_the_run_stays_red(self):
        steps = self.deploy["steps"]
        names = [step["name"] for step in steps]
        acceptance = steps[names.index("Check staging HTTPS, assets and deployed version")]
        rollback = steps[names.index("Roll back to the previous release")]
        self.assertEqual(acceptance["id"], "acceptance")
        self.assertEqual(names.index(rollback["name"]), names.index(acceptance["name"]) + 1)
        self.assertEqual(rollback["if"], "${{ failure() && steps.acceptance.outcome == 'failure' }}")
        # The acceptance step itself is never made green, so the run ends red whatever the rollback does.
        for step in steps:
            self.assertNotIn("continue-on-error", step if step["name"] != "Collect server diagnostics" else {})
        self.assertEqual(rollback["working-directory"], "${{ runner.temp }}/release")
        self.assertIn("previous-images.json", rollback["run"])
        self.assertIn("deploy.yml", rollback["run"])
        self.assertIn('bmh_image=$image bmh_nginx_image=$nginx', rollback["run"])
        self.assertIn("@sha256:", rollback["run"])
        self.assertEqual(rollback["env"]["GHCR_TOKEN"], "${{ github.token }}")
        by_name = dict(zip(names, steps))
        self.assertEqual(by_name["Close temporary SSH and HTTPS access"]["if"], "${{ always() }}")
        self.assertEqual(by_name["Collect server diagnostics"]["if"], "${{ failure() }}")
        self.assertIn("previous-images.json", by_name["Remove temporary files"]["run"])
        recorder = (ROOT / "infra/ansible/tasks/release.yml").read_text()
        self.assertIn("previous-images.json", recorder)
        self.assertLess(recorder.index("Record the images running before this deploy"), recorder.index("Deploy the selected application and proxy"))

    def test_deploy_existing_image_skips_terraform_and_build_and_deploy_still_needs_it(self):
        self.assertEqual(self.jobs["terraform"]["if"], "${{ inputs.action != 'Deploy Existing Image' }}")
        self.assertEqual(self.jobs["host"]["needs"], "terraform")
        self.assertIn("needs.terraform.result == 'success'", self.jobs["host"]["if"])
        self.assertIn("inputs.action == 'Deploy Existing Image' && needs.terraform.result == 'skipped'", self.jobs["host"]["if"])
        condition = self.deploy["if"]
        self.assertIn("needs.terraform.result == 'success' && needs.terraform.outputs.server_exists == 'true'", condition)
        self.assertIn("inputs.action == 'Deploy Existing Image' && needs.terraform.result == 'skipped'", condition)
        # A skipped Terraform job is accepted only for Deploy Existing Image; the host job still fails loudly when staging is off.
        self.assertEqual(condition.count("needs.terraform.result == 'skipped'"), 1)
        manual = next(step for step in self.jobs["host"]["steps"] if step["name"] == "Require an active host for a manual deployment")
        self.assertIn("steps.host.outputs.active != 'true'", manual["if"])

    def test_deploys_only_from_main_and_only_after_the_other_jobs(self):
        # publish and deploy gate on main as a whole condition; host fails loudly in its first step on any other ref.
        self.assertTrue(self.jobs["publish"]["if"].startswith("${{ github.ref == 'refs/heads/main' && ("))
        self.assertRegex(self.deploy["if"], r"^!cancelled\(\) && github\.ref == 'refs/heads/main' &&")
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
            for step in job.get("steps", []):
                self.assertNotIn("${{", step.get("run", ""), step.get("name"))


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
class TestWorkflowNamingConvention(unittest.TestCase):
    """Workflows, jobs, actions and run titles are named like the infra pipeline so they cannot drift."""

    ENTRY = ["cd.yml", "ci.yml", "infra.yml", "update-screenshots.yml"]
    VAGUE = {"Application", "Infrastructure", "Checks", "Release", "Staging"}

    def setUp(self):
        self.workflows = {name: load_workflow(name) for name in self.ENTRY}

    def test_only_the_expected_workflow_files_exist(self):
        found = sorted(path.name for path in (ROOT / ".github/workflows").glob("*.yml"))
        self.assertEqual(found, sorted(self.ENTRY),
                         "Name new workflows like the infra pipeline, then update ENTRY in this test")

    def test_entry_workflows_have_a_real_trigger_and_a_run_title(self):
        for name in self.ENTRY:
            workflow, trigger = self.workflows[name]
            self.assertTrue(set(trigger) & {"push", "pull_request", "workflow_dispatch"}, name)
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
            "cd.yml": "${{ github.event_name == 'pull_request' && format('PR #{0}', github.event.pull_request.number) || "
                      "inputs.environment || 'staging' }}: ${{ github.event_name == 'pull_request' && 'Terraform Plan' || "
                      "inputs.action || 'Build & Deploy' }}",
            "infra.yml": "${{ inputs.environment }}: ${{ inputs.action }}",
            "update-screenshots.yml": "${{ github.ref_name }}: Update Screenshots"})

    def test_dispatch_actions_are_pinned_so_a_rename_updates_test_and_docs(self):
        options = {name: self.workflows[name][1]["workflow_dispatch"]["inputs"]["action"]["options"]
                   for name in ("cd.yml", "infra.yml")}
        self.assertEqual(options, {
            "cd.yml": ["Build & Deploy", "Deploy Existing Image"],
            "infra.yml": ["Plan", "Apply", "Destroy"]})


@unittest.skipUnless(shutil.which("jq"), "Requires jq")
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

    def test_plan_and_apply_allow_creates_updates_no_ops_and_reads(self):
        data_read = {"address": "data.aws_caller_identity.current", "type": "aws_caller_identity", "mode": "data",
                     "change": {"actions": ["read"]}}
        for mode in ("apply",):
            self.assertEqual(self.check(mode, [plan_change(["create"]), plan_change(["update"]),
                                               plan_change(["no-op"]), data_read]).returncode, 0)

    def test_plan_and_apply_reject_deletes_and_replacements(self):
        self.assertNotEqual(self.check("apply", [plan_change(["delete"])]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"])]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["create", "delete"])]).returncode, 0)

    def test_apply_may_replace_the_firewall_of_this_server_so_a_new_allowed_address_applies(self):
        ports = dict(address="module.environment[0].aws_lightsail_instance_public_ports.app[0]", type_="aws_lightsail_instance_public_ports")
        mine = {"instance_name": "bmh-staging"}
        self.assertEqual(self.check("apply", [plan_change(["delete", "create"], before=mine, **ports)]).returncode, 0)
        # Only this resource, only for this server, only outside production.
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"], before={"instance_name": "other-server"}, **ports)]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete"], before=mine, **ports)]).returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"], before=mine, **ports)], environment="prod").returncode, 0)
        self.assertNotEqual(self.check("apply", [plan_change(["delete", "create"])]).returncode, 0)
        bucket = plan_change(["delete", "create"], address="aws_s3_bucket.backups", type_="aws_s3_bucket", before=mine)
        self.assertNotEqual(self.check("apply", [bucket]).returncode, 0)

    def test_destroy_allows_only_the_listed_expected_resources(self):
        self.assertEqual(self.check("destroy", [plan_change(["delete"])]).returncode, 0)
        other = {"name": "other-server", "tags_all": {"Project": "BMH", "Environment": "staging"}}
        self.assertNotEqual(self.check("destroy", [plan_change(["delete"], before=other)]).returncode, 0)
        unlisted = plan_change(["delete"], address="module.environment[0].aws_iam_policy.host[0]", type_="aws_iam_policy")
        self.assertNotEqual(self.check("destroy", [unlisted]).returncode, 0)

    def test_destroy_rejects_creates_and_updates(self):
        self.assertNotEqual(self.check("destroy", [plan_change(["create"])]).returncode, 0)
        self.assertNotEqual(self.check("destroy", [plan_change(["update"])]).returncode, 0)

    def test_production_cannot_be_destroyed(self):
        self.assertNotEqual(self.check("destroy", [plan_change(["delete"])], environment="prod").returncode, 0)


@unittest.skipUnless(shutil.which("jq") and yaml is not None, "Requires jq and PyYAML")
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
            ALLOWED_CIDRS="203.0.113.10/32, 198.51.100.0/24",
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


def action_steps(name):
    return yaml.safe_load((ROOT / ".github/actions" / name / "action.yml").read_text())["runs"]["steps"]


@unittest.skipUnless(yaml is not None, "Requires PyYAML on the workflow runner")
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
        self.assertEqual(names, ["Check the server belongs to this environment", "Get the temporary certificate and host keys",
                                 "Open the ports for this runner only", "Wait until the server accepts SSH"])
        check = self.script(names[0])
        self.assertIn("aws lightsail get-instance ", check)
        self.assertIn('.Project == "BMH" and .Environment == $environment', check)

    def test_known_hosts_come_from_the_api_and_ssh_checks_them_strictly(self):
        script = self.script("Get the temporary certificate and host keys")
        self.assertIn("get-instance-access-details", script)
        self.assertIn("--protocol ssh", script)
        self.assertIn(".hostKeys[]", script)
        self.assertIn('> "$dir/known_hosts"', script)
        self.assertIn("StrictHostKeyChecking yes", script)
        self.assertIn("UserKnownHostsFile $dir/known_hosts", script)
        self.assertNotIn("ssh-keyscan", self.text)
        self.assertNotIn("accept-new", self.text)
        self.assertIn("umask 077", script)
        self.assertIn("seq 1 30", script)   # waits up to 5 minutes for a new server's host keys, then fails clearly
        self.assertIn("within 5 minutes", script)

    def test_the_key_and_certificate_are_never_printed_only_the_expiry_is_logged(self):
        script = self.script("Get the temporary certificate and host keys")
        for line in script.splitlines():
            if ("privateKey" in line or "certKey" in line) and "jq -e" not in line and not line.strip().startswith("missing=$(jq -r"):
                self.assertRegex(line, r"> \"\$dir/identity(-cert\.pub)?\"$")
        self.assertNotRegex(self.text, r"\becho\b[^\n]*(privateKey|certKey|identity)")
        self.assertNotIn("set -x", self.text)
        self.assertIn("expires_at=", script)

    def test_the_firewall_is_opened_only_for_the_runner_address(self):
        script = self.script("Open the ports for this runner only")
        self.assertIn("https://checkip.amazonaws.com", script)
        self.assertIn("cidrs=$ip/32", script)
        self.assertNotIn("0.0.0.0", script)
        self.assertLess(script.index("BMH_SSH_RUNNER_CIDR"), script.index("open-instance-public-ports"))

    def test_close_removes_the_connection_then_the_ports_then_the_files(self):
        self.assertEqual([step["name"] for step in self.close], ["Close the SSH connection", "Close the ports for this runner"])
        self.assertIn("-O exit", self.close[0]["run"])
        ports = self.close[1]["run"]
        self.assertIn("close-instance-public-ports", ports)
        self.assertIn("cidrs=$BMH_SSH_RUNNER_CIDR", ports)
        self.assertIn('rm -rf "$RUNNER_TEMP/ssh"', ports)

    def test_connection_reuse_and_pipelining_are_configured(self):
        self.assertIn("ControlMaster auto", self.text)
        self.assertIn("ControlPath $dir/control-%C", self.text)
        config = (ROOT / "infra/ansible/ansible.cfg").read_text()
        self.assertIn("pipelining = True", config)
        self.assertIn("host_key_checking = True", config)

    def test_no_workflow_or_action_refers_to_the_removed_files(self):
        for path in (ROOT / ".github").rglob("*.y*ml"):
            for removed in ("runner_access", "host.sh", "reusable-ansible", "wait_for_host"):
                if path.name != "test_infrastructure_workflow.py":
                    self.assertNotIn(removed, path.read_text(), str(path))
        for removed in ("scripts/runner_access.py", "scripts/ci/host.sh", ".github/workflows/reusable-ansible.yml"):
            self.assertFalse((ROOT / removed).exists(), removed)


class TestCertificateArchive(unittest.TestCase):
    def test_restore_checks_paths_and_preserves_private_key_permissions(self):
        import io
        import tarfile
        with tempfile.TemporaryDirectory(prefix="bmh-certificate-test-") as temporary:
            destination = Path(temporary) / "app/nginx/ssl"
            program = (ROOT / "infra/ansible/templates/certificates.py.j2").read_text()
            program = program.replace("{{ bmh_root }}/nginx/ssl", str(destination))
            program = program.replace("pwd.getpwnam('{{ bmh_user }}')", "pwd.getpwuid(os.getuid())")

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
