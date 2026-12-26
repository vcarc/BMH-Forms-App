"""Guard the Infra - Terraform workflow, the production plan check and the CD rules that matter, without AWS.

Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

from tests.infra.gh_expressions import interpolate, job_runs, runs
from tests.infra.test_scan_images import FAKE_GH

ROOT = Path(__file__).resolve().parents[2]


def plan_change(actions, address="module.environment.aws_lightsail_instance.app", type_="aws_lightsail_instance"):
    return {"address": address, "type": type_, "mode": "managed", "change": {"actions": actions}}


def load_workflow(name):
    workflow = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
    return workflow, workflow.get("on", workflow.get(True))


def run_step(step, env, bin_dir=None, cwd=None):
    """Run one step's script the way GitHub does (bash -eo pipefail) with the given environment."""
    environment = dict(os.environ, **env)
    if bin_dir:
        environment["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
    return subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=environment, capture_output=True, text=True, cwd=cwd)


def fake_terraform(temp, show_text="", show_json=None, plan_exit_code=0):
    """A stand-in for terraform: records its arguments, prints the saved plan for `show` and exits with the code a plan would give."""
    (temp / "bin").mkdir()
    (temp / "show.txt").write_text(show_text)
    (temp / "show.json").write_text(json.dumps(show_json if show_json is not None else {"resource_changes": []}))
    script = temp / "bin/terraform"
    script.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> {temp / "calls"}\n'
        'case "$*" in\n'
        f'  *"show -json"*) cat {temp / "show.json"} ;;\n'
        f'  *" show "*) cat {temp / "show.txt"} ;;\n'
        f'  *" plan "*) exit {plan_exit_code} ;;\n'
        "esac\n")
    script.chmod(0o755)
    return temp / "bin"


class TestInfrastructureWorkflow(unittest.TestCase):
    """infra.yml is the only place Terraform plans, applies and destroys; a pull request or a push only plans and CD never calls it."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("infra.yml")
        self.jobs = self.workflow["jobs"]
        self.steps = {step["name"]: step for step in self.jobs["plan"]["steps"]}
        self.names = list(self.steps)

    def dispatch(self, environment="staging", action="Plan", ref="refs/heads/main"):
        return {"github": {"event_name": "workflow_dispatch", "ref": ref}, "inputs": {"environment": environment, "action": action}}

    def test_it_runs_on_pull_requests_pushes_to_main_and_by_hand_only_so_cd_cannot_call_it(self):
        self.assertEqual(set(self.trigger), {"pull_request", "push", "workflow_dispatch"})
        self.assertEqual(self.trigger["push"]["branches"], ["main"])
        self.assertNotIn("infra.yml", (ROOT / ".github/workflows/cd.yml").read_text())
        self.assertNotIn("infra.yml", (ROOT / ".github/workflows/deploy-environment.yml").read_text())

    def test_the_oidc_token_is_granted_per_job_only(self):
        """Structural only: token permissions exist only on GitHub's runners; this guards the least-privilege rule."""
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        aws = {"contents": "read", "id-token": "write"}
        self.assertEqual({name: job["permissions"] for name, job in self.jobs.items()}, {
            "plan": aws, "apply": aws, "confirm": aws,
            "report": {"actions": "read", "issues": "write"}, "bootstrap": {"contents": "read", "issues": "write"}})

    def test_only_the_apply_job_has_an_environment_and_the_apply_role(self):
        """Structural only: the plan role trusts branches and pull requests, the apply role only the protected GitHub Environment's subject."""
        plan, apply = self.jobs["plan"], self.jobs["apply"]
        self.assertNotIn("environment", plan)
        self.assertEqual(apply["environment"], "${{ inputs.environment }}")
        roles = {name: next(step for step in job["steps"] if step.get("uses") == "./.github/actions/infra-setup")["with"]["role"]
                 for name, job in self.jobs.items() if "id-token" in job["permissions"]}
        self.assertEqual(roles, {"plan": "plan", "apply": "apply", "confirm": "plan"})
        self.assertEqual([name for name, job in self.jobs.items() if "environment" in job], ["apply"])
        self.assertNotIn(" apply ", json.dumps(plan))

    def test_what_may_run_is_refused_before_anything_signs_in_to_aws(self):
        step = self.steps["Check Permissions"]
        self.assertLess(self.names.index("Check Permissions"), self.names.index("Setup Terraform"))
        for environment, action, ref, passes in [
                ("prod", "Destroy", "refs/heads/main", False), ("prod", "Apply", "refs/heads/main", True), ("prod", "Plan", "refs/heads/main", True),
                ("staging", "Destroy", "refs/heads/main", True), ("staging", "Apply", "refs/heads/main", True),
                ("staging", "Apply", "refs/heads/other", False), ("staging", "Destroy", "refs/heads/other", False),
                ("prod", "Apply", "refs/heads/other", False), ("staging", "Plan", "refs/heads/other", True), ("prod", "Plan", "refs/pull/7/merge", True)]:
            with self.subTest(environment=environment, action=action, ref=ref):
                result = run_step(step, {"ENVIRONMENT": environment, "ACTION": action, "GITHUB_REF": ref})
                self.assertEqual(result.returncode == 0, passes)
                if not passes:
                    self.assertIn("::error::", result.stdout)

    def test_apply_runs_only_from_main_for_an_apply_or_destroy_whose_plan_has_changes(self):
        apply = self.jobs["apply"]
        self.assertEqual(apply["needs"], "plan")
        self.assertEqual(self.jobs["plan"]["outputs"]["changes"], "${{ steps.plan.outputs.changes }}")
        for event, ref, action, plan_result, changes, expected in [
                ("workflow_dispatch", "refs/heads/main", "Apply", "success", "true", True),
                ("workflow_dispatch", "refs/heads/main", "Destroy", "success", "true", True),
                ("workflow_dispatch", "refs/heads/main", "Plan", "success", "true", False),
                ("workflow_dispatch", "refs/heads/other", "Apply", "success", "true", False),
                ("workflow_dispatch", "refs/heads/main", "Apply", "success", "false", False),
                ("workflow_dispatch", "refs/heads/main", "Apply", "success", "", False),
                ("workflow_dispatch", "refs/heads/main", "Apply", "failure", "true", False),
                ("push", "refs/heads/main", "", "success", "true", False),
                ("pull_request", "refs/heads/main", "", "success", "true", False)]:
            context = {"github": {"event_name": event, "ref": ref}, "inputs": {"action": action},
                       "needs": {"plan": {"result": plan_result, "outputs": {"changes": changes}}}}
            with self.subTest(event=event, ref=ref, action=action, plan=plan_result, changes=changes):
                self.assertEqual(job_runs(apply["if"], context), expected)

    def test_a_pull_request_or_a_push_plans_both_environments_and_a_manual_run_the_one_chosen(self):
        matrix = self.jobs["plan"]["strategy"]["matrix"]["environment"]
        for event in ("pull_request", "push"):
            self.assertEqual(sorted(interpolate(matrix, {"github": {"event_name": event}, "inputs": {}})), ["prod", "staging"])
        for environment in ("staging", "prod"):
            self.assertEqual(interpolate(matrix, self.dispatch(environment)), [environment])

    def test_each_environment_is_planned_in_its_own_root_with_the_flags_of_its_event(self):
        step = self.steps["Plan"]
        for environment, event, action, flags, destroy in [
                ("staging", "workflow_dispatch", "Plan", False, False), ("prod", "workflow_dispatch", "Apply", False, False),
                ("staging", "workflow_dispatch", "Destroy", False, True), ("staging", "pull_request", "Plan", True, False),
                ("prod", "pull_request", "Plan", True, False), ("staging", "push", "Plan", False, False)]:
            with self.subTest(environment=environment, event=event, action=action), tempfile.TemporaryDirectory(prefix="plan-step-") as directory:
                temp = Path(directory)
                bin_dir = fake_terraform(temp)
                (temp / "out").touch()
                result = run_step(step, {"RUNNER_TEMP": str(temp), "GITHUB_OUTPUT": str(temp / "out"), "TF_ROOT": f"infra/environments/{environment}",
                                         "ACTION": action, "GITHUB_EVENT_NAME": event}, bin_dir)
                self.assertEqual(result.returncode, 0, result.stderr)
                call = (temp / "calls").read_text()
                self.assertIn(f"-chdir=infra/environments/{environment} plan -detailed-exitcode", call)
                # A pull request plan is advisory: no refresh (a deploy in flight opens the firewall) and no lock (it must never block a deploy).
                # A manual run or a push refreshes and takes the state lock, waiting for whoever holds it.
                self.assertIn("-lock-timeout=5m", call)
                self.assertEqual("-refresh=false -lock=false" in call, flags)
                self.assertEqual("-destroy" in call, destroy)
                self.assertNotIn("-var", call)

    def test_the_detailed_exit_code_decides_whether_there_is_anything_to_apply(self):
        for plan_exit_code, outputs, passes in [(0, "changes=false", True), (2, "changes=true", True), (1, "", False)]:
            with self.subTest(plan_exit_code=plan_exit_code), tempfile.TemporaryDirectory(prefix="plan-code-") as directory:
                temp = Path(directory)
                bin_dir = fake_terraform(temp, plan_exit_code=plan_exit_code)
                (temp / "out").touch()
                result = run_step(self.steps["Plan"], {"RUNNER_TEMP": str(temp), "GITHUB_OUTPUT": str(temp / "out"), "TF_ROOT": "infra/environments/staging",
                                                       "ACTION": "Plan", "GITHUB_EVENT_NAME": "workflow_dispatch"}, bin_dir)
                self.assertEqual(result.returncode == 0, passes)
                self.assertEqual((temp / "out").read_text().strip(), outputs)

    def test_a_production_plan_that_deletes_or_replaces_is_refused_before_it_is_saved(self):
        step = self.steps["Protect Production"]
        self.assertLess(self.names.index("Plan"), self.names.index("Protect Production"))
        self.assertLess(self.names.index("Protect Production"), self.names.index("Upload Plan"))
        for environment, expected in (("prod", True), ("staging", False)):
            self.assertEqual(runs(step["if"], {"matrix": {"environment": environment}}), expected)
        data_read = {"address": "data.aws_caller_identity.current", "type": "aws_caller_identity", "mode": "data", "change": {"actions": ["read"]}}
        for changes, passes in [([plan_change(["create"]), plan_change(["update"]), plan_change(["no-op"]), data_read], True), ([], True),
                                ([plan_change(["delete"])], False), ([plan_change(["delete", "create"])], False), ([plan_change(["create", "delete"])], False),
                                ([plan_change(["create"]), plan_change(["delete"], address="aws_s3_bucket.backups", type_="aws_s3_bucket")], False)]:
            with self.subTest(changes=[change["change"]["actions"] for change in changes]), tempfile.TemporaryDirectory(prefix="prod-check-") as directory:
                temp = Path(directory)
                bin_dir = fake_terraform(temp, show_json={"resource_changes": changes})
                result = run_step(step, {"RUNNER_TEMP": str(temp), "TF_ROOT": "infra/environments/prod"}, bin_dir)
                self.assertEqual(result.returncode == 0, passes)
                if not passes:
                    self.assertIn("::error::", result.stdout)

    def test_the_summary_shows_the_whole_plan_with_before_and_after_values_and_terraforms_own_masking(self):
        text = ('  ~ resource "aws_lightsail_instance_public_ports" "app" {\n'
                '      ~ port_info {\n          ~ cidrs = ["203.0.113.7/32"] -> ["198.51.100.9/32"]\n        }\n    }\n'
                '  + resource "aws_sns_topic_subscription" "email" {\n      + endpoint = (sensitive value)\n    }\n\n'
                "Plan: 1 to add, 1 to change, 0 to destroy.\n")
        with tempfile.TemporaryDirectory(prefix="summary-") as directory:
            temp = Path(directory)
            bin_dir = fake_terraform(temp, show_text=text)
            result = run_step(self.steps["Plan Summary"], {"RUNNER_TEMP": str(temp), "TF_ROOT": "infra/environments/staging", "ENVIRONMENT": "staging", "ACTION": "Apply",
                                                           "GITHUB_STEP_SUMMARY": str(temp / "summary")}, bin_dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = (temp / "summary").read_text()
        self.assertIn("### staging: Terraform Apply", summary)
        self.assertIn("Plan: 1 to add, 1 to change, 0 to destroy.", summary.split("<details>")[0])
        self.assertIn(text, summary)
        self.assertIn('["203.0.113.7/32"] -> ["198.51.100.9/32"]', summary)
        self.assertIn("endpoint = (sensitive value)", summary)
        # It is shown whenever the plan itself succeeded, including a prod plan the check refused, and never for a cancelled run or a failed plan.
        step_if = self.steps["Plan Summary"]["if"]
        for status, outcome, expected in [("success", "success", True), ("failure", "success", True), ("success", "failure", False)]:
            context = {"steps": {"plan": {"outcome": outcome}}}
            self.assertEqual(runs(step_if, context, status), expected)
        self.assertFalse(runs(step_if, {"steps": {"plan": {"outcome": "success"}}}, "cancelled"))

    def test_the_plan_is_saved_only_for_an_apply_or_destroy_with_changes_and_found_again_on_a_rerun(self):
        upload, download = self.steps["Upload Plan"], next(step for step in self.jobs["apply"]["steps"] if step["name"] == "Download Plan")
        for event, action, changes, expected in [("workflow_dispatch", "Apply", "true", True), ("workflow_dispatch", "Destroy", "true", True),
                                                 ("workflow_dispatch", "Plan", "true", False), ("workflow_dispatch", "Apply", "false", False),
                                                 ("pull_request", "", "true", False)]:
            context = {"github": {"event_name": event}, "inputs": {"action": action}, "steps": {"plan": {"outputs": {"changes": changes}}}}
            with self.subTest(event=event, action=action, changes=changes):
                self.assertEqual(runs(upload["if"], context), expected)
        # A re-run of only the failed Apply downloads the plan of the first attempt, and a re-run of everything replaces it: one name per environment, overwritten.
        self.assertIs(upload["with"]["overwrite"], True)
        for environment in ("staging", "prod"):
            saved = interpolate(upload["with"]["name"], {"matrix": {"environment": environment}})
            self.assertEqual(saved, interpolate(download["with"]["name"], {"inputs": {"environment": environment}}))
            self.assertNotIn("attempt", saved)
        self.assertNotIn("attempt", json.dumps(self.workflow))

    def test_the_apply_job_applies_the_downloaded_plan_file_only(self):
        steps = self.jobs["apply"]["steps"]
        names = [step["name"] for step in steps]
        self.assertLess(names.index("Download Plan"), names.index("Apply"))
        self.assertEqual(steps[names.index("Apply")]["run"], 'terraform -chdir="$TF_ROOT" apply -lock-timeout=5m "$RUNNER_TEMP/tfplan"')
        self.assertEqual(steps[names.index("Download Plan")]["with"]["path"], "${{ runner.temp }}")
        self.assertEqual(self.steps["Upload Plan"]["with"]["path"], "${{ runner.temp }}/tfplan")

    def test_pull_request_plans_never_wait_for_a_deploy_and_manual_runs_share_the_deploy_lock(self):
        group, cancel = self.workflow["concurrency"]["group"], self.workflow["concurrency"]["cancel-in-progress"]
        deploy = load_workflow("deploy-environment.yml")[0]["jobs"]["deploy"]["concurrency"]
        pull_request = {"github": {"event_name": "pull_request", "event": {"pull_request": {"number": 7}}}, "inputs": {}}
        self.assertEqual(interpolate(group, pull_request), "plan-pr-7")
        self.assertIs(interpolate(cancel, pull_request), True)
        for environment in ("staging", "prod"):
            context = self.dispatch(environment)
            self.assertEqual(interpolate(group, context), interpolate(deploy["group"], context))
            self.assertIs(interpolate(cancel, context), False)
        self.assertIs(deploy["cancel-in-progress"], False)
        # A plan of main never shares that lock, where it could replace a waiting deploy, and is never cancelled while it holds the state lock.
        push = {"github": {"event_name": "push", "run_id": 9}, "inputs": {}}
        self.assertEqual(interpolate(group, push), "plan-9")
        self.assertIs(interpolate(cancel, push), False)


class TestUnappliedChanges(unittest.TestCase):
    """Infrastructure code on main that is not applied: which changes start the check, what a plan means, and the life of the issue."""
    TITLE = "Unapplied infrastructure changes: staging"
    COUNTS = "1 to add, 2 to change, 0 to destroy"

    def setUp(self):
        workflow, self.trigger = load_workflow("infra.yml")
        self.jobs = workflow["jobs"]
        directory = tempfile.TemporaryDirectory(prefix="unapplied-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)

    def step(self, job, name):
        return next(step for step in self.jobs[job]["steps"] if step["name"] == name)

    def test_only_code_that_terraform_applies_starts_the_check(self):
        def starts(path):
            result = False
            for pattern in self.trigger["push"]["paths"]:
                expression = re.escape(pattern.lstrip("!")).replace(r"/\*\*/", "/(.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
                if re.fullmatch(expression, path):
                    result = not pattern.startswith("!")
            return result
        for path in ("infra/environments/prod/main.tf", "infra/environments/staging/.terraform.lock.hcl", "infra/modules/environment/compute.tf",
                     "infra/bootstrap/iam.tf", "infra/bootstrap/terraform.tfvars"):
            self.assertTrue(starts(path), path)
        for path in ("infra/environments/staging/README.md", "infra/modules/environment/tests/safety.tftest.hcl", "infra/bootstrap/tests/github.tftest.hcl",
                     "infra/ansible/deploy.yml", "infra/parameters.yml", "app/models.py", "versions.env"):
            self.assertFalse(starts(path), path)

    def classify(self, changes="true", actions=(["update"],), text="", aws=""):
        """The step after the plan. aws is what the AWS CLI prints when it fails; None means that the server exists."""
        temp = Path(tempfile.mkdtemp(dir=self.temp))
        bin_dir = fake_terraform(temp, show_text=text, show_json={"resource_changes": [plan_change(action) for action in actions]})
        (bin_dir / "aws").write_text("#!/bin/sh\nexit 0\n" if aws is None else f"#!/bin/sh\necho '{aws}' >&2\nexit 254\n")
        (bin_dir / "aws").chmod(0o755)
        (temp / "out").touch()
        result = run_step(self.step("plan", "Classify Pending Changes"), {
            "RUNNER_TEMP": str(temp), "GITHUB_OUTPUT": str(temp / "out"), "TF_ROOT": "x", "ENVIRONMENT": "staging", "AWS_REGION": "us-east-1", "CHANGES": changes}, bin_dir)
        return result.returncode, (temp / "out").read_text().strip()

    def test_a_plan_is_reported_as_nothing_left_or_as_terraforms_counts_without_any_value(self):
        self.assertEqual(self.classify(changes="false"), (0, "staging=none"))
        plan = f'  ~ cidrs = ["203.0.113.7/32"]\n\nPlan: {self.COUNTS}.\n\nChanges to Outputs:\n  ~ address = "203.0.113.7"\n'
        self.assertEqual(self.classify(text=plan), (0, f"staging={self.COUNTS}"))
        self.assertEqual(self.classify(actions=(), text='Changes to Outputs:\n  ~ address = "203.0.113.7"\n'), (0, "staging=only output values change"))

    def test_only_aws_saying_there_is_no_server_means_that_an_environment_was_not_created(self):
        new = (["create"], ["create"])
        self.assertEqual(self.classify(actions=new, aws="An error occurred (NotFoundException)"), (0, "staging=unprovisioned"))
        for name, aws in {"permission": "An error occurred (AccessDeniedException)", "network": "Could not connect to the endpoint URL", "server missing from the state": None}.items():
            with self.subTest(name):
                self.assertEqual(self.classify(actions=new, aws=aws), (1, ""))
        # A creation that stopped halfway left something in the state: that is pending work, not an environment that does not exist.
        self.assertEqual(self.classify(actions=(["create"], ["no-op"]), text=f"Plan: {self.COUNTS}.\n", aws="NotFoundException"), (0, f"staging={self.COUNTS}"))

    def test_an_apply_with_changes_is_judged_by_the_plan_after_it(self):
        step_if = self.step("plan", "Classify Pending Changes")["if"]
        for event, action, changes, outcome, expected in [
                ("push", "Plan", "true", "success", True), ("workflow_dispatch", "Plan", "true", "success", True), ("workflow_dispatch", "Apply", "false", "success", True),
                ("workflow_dispatch", "Apply", "true", "success", False), ("push", "Plan", "", "failure", False), ("pull_request", "Plan", "true", "success", False)]:
            context = {"github": {"event_name": event}, "env": {"ACTION": action}, "steps": {"plan": {"outcome": outcome, "outputs": {"changes": changes}}}}
            with self.subTest(event=event, action=action, changes=changes, outcome=outcome):
                self.assertEqual(runs(step_if, context), expected)
        pending = self.step("report", "Update Infrastructure Issue")["env"]["PENDING"]
        for planned, confirmed, expected in [("none", "", "none"), (self.COUNTS, "", self.COUNTS), ("", "none", "none"), ("", self.COUNTS, self.COUNTS), ("", "", "")]:
            needs = {"plan": {"outputs": {"staging": planned, "prod": "none"}}, "confirm": {"outputs": {"staging": confirmed}}}
            self.assertEqual(interpolate(pending, {"matrix": {"environment": "staging"}, "needs": needs}) or "", expected)
        confirm = self.jobs["confirm"]
        self.assertEqual(confirm["env"]["ACTION"], "Plan")
        for action, apply_result, expected in [("Apply", "success", True), ("Apply", "failure", False), ("Apply", "skipped", False), ("Destroy", "success", False)]:
            self.assertEqual(job_runs(confirm["if"], {"inputs": {"action": action}, "needs": {"apply": {"result": apply_result}}}), expected)

    def test_the_issue_is_updated_after_every_plan_of_main_even_a_failed_one(self):
        for event, ref, action, result, expected in [
                ("push", "refs/heads/main", "", "success", True), ("push", "refs/heads/main", "", "failure", True), ("workflow_dispatch", "refs/heads/main", "Plan", "success", True),
                ("workflow_dispatch", "refs/heads/main", "Apply", "failure", True), ("workflow_dispatch", "refs/heads/main", "Destroy", "success", False),
                ("workflow_dispatch", "refs/heads/other", "Plan", "success", False), ("pull_request", "refs/pull/7/merge", "", "success", False)]:
            context = {"github": {"event_name": event, "ref": ref}, "inputs": {"action": action},
                       "needs": {"plan": {"result": result}, "apply": {"result": "skipped"}, "confirm": {"result": "skipped"}}}
            with self.subTest(event=event, ref=ref, action=action, result=result):
                self.assertEqual(job_runs(self.jobs["report"]["if"], context), expected)

    def gh(self, step, issues=(), later_runs=(), **env):
        """Run a report step against a stand-in gh and return the calls that change an issue."""
        temp = Path(tempfile.mkdtemp(dir=self.temp))
        (temp / "bin").mkdir()
        (temp / "bin/gh").write_text(FAKE_GH)
        (temp / "bin/gh").chmod(0o755)
        result = run_step(step, {"GH_LOG": str(temp / "log"), "GH_ISSUES": json.dumps(list(issues)), "GH_RUNS": json.dumps({"workflow_runs": list(later_runs)}), "RUNNER_TEMP": str(temp),
                                 "GH_REPO": "owner/repo", "GITHUB_RUN_NUMBER": "20", "GITHUB_SHA": "b" * 40, "ASSIGNEE": "owner", "RUN_URL": "https://example.test/run/9", **env},
                          temp / "bin", cwd=env.get("cwd"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(line) for line in (temp / "log").read_text().splitlines()] if (temp / "log").exists() else []
        return [call for call in calls if call["args"][:2] != ["issue", "list"] and call["args"][0] == "issue" and call["args"][1] != "view"]

    def report(self, pending, body=None, later_runs=(), author="app/github-actions"):
        issues = [] if body is None else [{"number": 7, "title": self.TITLE, "author": {"login": author}, "body": body}]
        return self.gh(self.step("report", "Update Infrastructure Issue"), issues, later_runs, TITLE=self.TITLE, ENVIRONMENT="staging", PENDING=pending)

    @staticmethod
    def verbs(calls):
        return [call["args"][1] for call in calls]

    def test_pending_changes_open_one_assigned_issue_and_later_ones_update_it(self):
        [create] = self.report(self.COUNTS)
        self.assertEqual(create["args"][:4], ["issue", "create", "--title", self.TITLE])
        self.assertEqual(create["args"][-2:], ["--assignee", "owner"])
        self.assertIn(self.COUNTS, create["body"])
        self.assertIn("https://example.test/run/9", create["body"])
        self.assertEqual(self.verbs(self.report(self.COUNTS, body=create["body"])), ["edit"])
        edit, comment = self.report("3 to add, 0 to change, 0 to destroy", body=create["body"])
        self.assertEqual((edit["args"][:3], comment["args"][:3]), (["issue", "edit", "7"], ["issue", "comment", "7"]))
        self.assertIn("3 to add", edit["body"])
        self.assertEqual(self.verbs(self.report(self.COUNTS, body="x", author="stranger")), ["create"])

    def test_only_a_plan_that_found_nothing_closes_the_issue(self):
        [close] = self.report("none", body="x")
        self.assertEqual(close["args"][:3], ["issue", "close", "7"])
        self.assertEqual(self.report("none"), [])
        self.assertEqual(self.report("unprovisioned", body="x") + self.report("unprovisioned"), [])
        [comment] = self.report("", body="x")
        self.assertEqual(comment["args"][:3], ["issue", "comment", "7"])
        self.assertIn("did not finish", comment["args"][-1])
        self.assertEqual(self.verbs(self.report("")), ["create"])

    def test_a_run_changes_nothing_when_a_later_one_reports_the_same_environment(self):
        def run(number, event="push", title="main: Terraform Plan", conclusion=None):
            return {"run_number": number, "event": event, "display_title": title, "conclusion": conclusion}
        cases = {"later push": (run(21), True), "later apply": (run(21, "workflow_dispatch", "staging: Terraform Apply", "success"), True),
                 "itself": (run(20), False), "earlier push": (run(19), False), "later run of prod": (run(21, "workflow_dispatch", "prod: Terraform Plan"), False),
                 "cancelled": (run(21, conclusion="cancelled"), False), "pull request from a fork's main": (run(21, "pull_request", "PR #7: Terraform Plan"), False)}
        for name, (later, superseded) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.verbs(self.report("none", body="x", later_runs=[later])), [] if superseded else ["close"])
                self.assertEqual(self.verbs(self.report(self.COUNTS, later_runs=[later])), [] if superseded else ["create"])

    def test_a_change_of_the_bootstrap_asks_for_a_manual_review(self):
        repository = self.temp / "repository"

        def commit(path):
            (repository / path).parent.mkdir(parents=True, exist_ok=True)
            (repository / path).write_text(path)
            for command in (["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", path]):
                subprocess.run(["git", "-C", str(repository), *command], check=True)
            return subprocess.run(["git", "-C", str(repository), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

        subprocess.run(["git", "init", "-q", str(repository)], check=True)
        start, role = commit("infra/environments/prod/main.tf"), commit("infra/bootstrap/iam.tf")
        # Two commits in one push: the first changed the bootstrap.
        last = commit("infra/bootstrap/tests/iam.tftest.hcl")
        title = "Unapplied infrastructure changes: bootstrap"
        issue = {"number": 7, "title": title, "author": {"login": "app/github-actions"}, "body": "x"}
        for before, after, issues, expected in [(start, last, [], ["create"]), (start, role, [issue], ["comment"]), (role, last, [], [])]:
            with self.subTest(before=before, issues=len(issues)):
                calls = self.gh(self.step("bootstrap", "Update Bootstrap Issue"), issues, TITLE=title, BEFORE=before, GITHUB_SHA=after,
                                COMPARE_URL="https://example.test/compare", cwd=str(repository))
                self.assertEqual(self.verbs(calls), expected)
                for call in calls:
                    self.assertIn("manual review: https://example.test/compare", " ".join(call["args"]))
        for event, expected in (("push", True), ("pull_request", False), ("workflow_dispatch", False)):
            self.assertEqual(job_runs(self.jobs["bootstrap"]["if"], {"github": {"event_name": event}}), expected)

    def test_the_jobs_that_write_issues_take_everything_as_environment_variables(self):
        for job in ("report", "bootstrap"):
            for step in self.jobs[job]["steps"]:
                self.assertNotIn("${{", step.get("run", ""))


class TestCiWorkflow(unittest.TestCase):
    """ci.yml tests, scans and releases every time; only a push to main publishes, and a release is authorized only after every job passed."""

    PUBLISHING = ["Authenticate GHCR", "Publish Images", "Record Release"]

    def setUp(self):
        self.workflow, self.trigger = load_workflow("ci.yml")
        self.jobs = self.workflow["jobs"]
        self.steps = [step["name"] for step in self.jobs["publish"]["steps"]]
        self.step = {step["name"]: step for step in self.jobs["publish"]["steps"]}

    def event(self, name, ref="refs/heads/main"):
        return {"github": {"event_name": name, "ref": ref, "event": {"pull_request": {"number": 7}}}}

    def fake_docker(self, temp, fail_on=(), repo_digests=None):
        """A stand-in for docker: records its arguments, fails for the given words and answers `image inspect` with the repository digests of a reference."""
        (temp / "bin").mkdir()
        (temp / "bin/docker").write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            f"open({str(temp / 'calls')!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            f"fail_on, repo_digests = {list(fail_on)!r}, {repo_digests or {}!r}\n"
            "line = ' '.join(sys.argv[1:])\n"
            "if any(word in line for word in fail_on):\n    sys.exit(1)\n"
            "if sys.argv[1:3] == ['image', 'inspect']:\n"
            "    if sys.argv[-1] not in repo_digests:\n        sys.exit(1)\n"
            "    print(json.dumps(repo_digests[sys.argv[-1]]))\n")
        (temp / "bin/docker").chmod(0o755)
        return temp / "bin"

    def calls(self, temp):
        return (temp / "calls").read_text().splitlines() if (temp / "calls").exists() else []

    def test_every_job_runs_every_time_with_nothing_chosen_by_changed_files_except_the_release_authorization(self):
        self.assertEqual(set(self.jobs), {"static", "unit", "visual", "publish", "authorize"})
        self.assertEqual(set(self.trigger), {"pull_request", "push", "workflow_dispatch"})
        for name, job in self.jobs.items():
            self.assertEqual("if" in job or "needs" in job, name == "authorize", name)
        self.assertNotIn("paths", self.trigger["pull_request"] or {})
        # The one exception: a push to main that changes only these documentation files. Pull requests run everything, so the required checks always report.
        self.assertNotIn("paths-ignore", self.trigger["pull_request"] or {})
        ignored = self.trigger["push"]["paths-ignore"]
        self.assertEqual(ignored, ["README.md", "docs/**/*.md", "infra/README.md", "infra/environments/staging/README.md"])
        self.assertNotIn("paths", self.trigger["push"])
        # None of them reaches an image or a release folder.
        excluded = (ROOT / ".dockerignore").read_text().splitlines()
        self.assertTrue({"README.md", "docs/", "*.md", "infra/"} <= set(excluded))
        archive = next(t for t in yaml.safe_load((ROOT / "infra/ansible/tasks/source.yml").read_text())
                       if t["name"] == "Prepare the release folder")["block"][1]["ansible.builtin.command"]["argv"]
        self.assertEqual(archive[-4:], ["docker-compose.prod.yml", "versions.env", "scripts", "deploy"])
        self.assertNotIn("paths-filter", (ROOT / ".github/workflows/ci.yml").read_text())

    def test_write_permissions_are_held_only_by_the_jobs_that_need_them_and_nothing_gets_a_cloud_token(self):
        """Structural only: token permissions exist only on GitHub's runners; this guards the least-privilege rule."""
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        for name, job in self.jobs.items():
            permissions = job.get("permissions", {})
            self.assertNotIn("id-token", permissions, name)
            self.assertEqual(permissions.get("packages") == "write", name == "publish", name)
            self.assertEqual(permissions.get("contents") == "write", name == "authorize", name)

    def test_a_pull_request_run_is_replaced_by_a_newer_push_but_a_run_on_main_is_never_cancelled(self):
        group, cancel = self.workflow["concurrency"]["group"], self.workflow["concurrency"]["cancel-in-progress"]
        pull_request, push = self.event("pull_request", "refs/pull/7/merge"), self.event("push")
        self.assertEqual(interpolate(group, pull_request), "ci-7")
        self.assertIs(interpolate(cancel, pull_request), True)
        self.assertIs(interpolate(cancel, push), False)

    def test_images_are_scanned_and_tested_before_anything_signs_in_and_published_only_by_a_push_to_main(self):
        self.assertEqual(self.steps[self.steps.index("Authenticate GHCR"):], self.PUBLISHING)
        for scan in ("Scan Application Image", "Scan Nginx Image"):
            self.assertLess(self.steps.index(scan), self.steps.index("Start Test Stack"))
            self.assertLess(self.steps.index(scan), self.steps.index("Authenticate GHCR"))
        for name in self.PUBLISHING:
            for event, ref, expected in [("push", "refs/heads/main", True), ("pull_request", "refs/pull/7/merge", False),
                                         ("workflow_dispatch", "refs/heads/main", False), ("workflow_dispatch", "refs/heads/other", False),
                                         ("push", "refs/heads/other", False)]:
                with self.subTest(step=name, event=event, ref=ref):
                    self.assertEqual(runs(self.step[name]["if"], self.event(event, ref)), expected)
            # A failed test, scan or publish leaves every step after it skipped: no status function brings them back.
            self.assertFalse(runs(self.step[name]["if"], self.event("push"), "failure"), name)
        self.assertNotIn("continue-on-error", json.dumps(self.jobs["publish"]))
        self.assertEqual(self.step["Upload Test Reports"]["if"], "${{ always() }}")

    def test_the_stack_is_removed_before_the_independent_operational_tests_and_cleaned_up_when_a_test_fails(self):
        self.assertLess(self.steps.index("Stop Test Stack"), self.steps.index("Test Backup & Restore"))
        self.assertLess(self.steps.index("Stop Test Stack"), self.steps.index("Test Deployment & Rollback"))
        self.assertLess(self.steps.index("Test Proxy & Runtime"), self.steps.index("Start Test Stack"))
        for name in ("Collect Stack Logs", "Stop Test Stack"):
            for stack, failed, expected in [("success", "failure", True), ("failure", "failure", True), ("skipped", "failure", False)]:
                context = {"steps": {"stack": {"outcome": stack}}}
                self.assertEqual(runs(self.step[name]["if"], context, failed), expected, name)
        self.assertIn("down", self.step["Stop Test Stack"]["run"])

    def scan(self, image, name, fail_on=()):
        """Run the shared scan-image step the way CI calls it, with its inputs as environment (what the composite action maps them to)."""
        step = yaml.safe_load((ROOT / ".github/actions/scan-image/action.yml").read_text())["runs"]["steps"][0]
        with tempfile.TemporaryDirectory(prefix="scan-") as directory:
            temp = Path(directory)
            bin_dir = self.fake_docker(temp, fail_on=fail_on)
            result = run_step(step, {"IMAGE": image, "REPORT": name, "REPORTS": "test-artifacts/verification", "REGISTRY_LOGIN": "false",
                                     "TRIVY_VERSION": "9.9.9@sha256:" + "d" * 64}, bin_dir, cwd=temp)
            return result, self.calls(temp)

    def test_each_runtime_image_gets_one_saved_report_a_table_from_it_and_a_gate_that_blocks_only_fixable_critical_findings(self):
        action = yaml.safe_load((ROOT / ".github/actions/scan-image/action.yml").read_text())
        for step, image, report in (("Scan Application Image", "sha256:app", "application"), ("Scan Nginx Image", "sha256:nginx", "nginx")):
            with self.subTest(step=step):
                # CI calls the shared action, with the image it built and a report name; the action's own default is the folder uploaded with the test reports.
                self.assertEqual(self.step[step]["uses"], "./.github/actions/scan-image")
                self.assertEqual(self.step[step]["with"], {"image": "${{ env.BMH_TEST_" + ("APP" if report == "application" else "NGINX") + "_IMAGE }}", "name": report})
                result, calls = self.scan(image, report)
                self.assertEqual(result.returncode, 0, result.stderr)
                scan, table, gate = calls
                for call in calls:
                    self.assertIn("ghcr.io/aquasecurity/trivy:9.9.9@sha256:" + "d" * 64, call)
                    # No registry credentials leave the job for an image that is not from GHCR (and CI scans local images).
                    self.assertNotIn("TRIVY_PASSWORD", call)
                # The report keeps unfixed findings and is saved in the folder that is uploaded with the test reports; it never fails the job.
                self.assertIn("--severity HIGH,CRITICAL --format json", scan)
                self.assertIn(f"--output /reports/trivy-{report}.json", scan)
                self.assertTrue(scan.endswith(image), scan)
                self.assertNotIn("--ignore-unfixed", scan)
                self.assertNotIn("--exit-code", scan)
                self.assertIn(f"convert --format table --quiet /reports/trivy-{report}.json", table)
                # Only the gate can fail on findings, with its own exit code, so a scanner error (exit code 1) is never mistaken for a finding.
                self.assertIn("--severity CRITICAL --ignore-unfixed --exit-code 10", gate)
                self.assertTrue(gate.endswith(image), gate)
        upload = next(step for step in self.jobs["publish"]["steps"] if step["name"] == "Upload Test Reports")["with"]["path"]
        self.assertEqual(upload, "test-artifacts/verification/")
        self.assertEqual(action["inputs"]["reports"]["default"] + "/", upload)
        self.assertIn('-v "$PWD/$REPORTS:/reports"', action["runs"]["steps"][0]["run"])

    def test_registry_credentials_reach_trivy_only_when_the_caller_asks_for_them(self):
        step = yaml.safe_load((ROOT / ".github/actions/scan-image/action.yml").read_text())["runs"]["steps"][0]
        for login, expected in (("false", False), ("true", True)):
            with tempfile.TemporaryDirectory(prefix="scan-") as directory:
                temp = Path(directory)
                bin_dir = self.fake_docker(temp)
                result = run_step(step, {"IMAGE": "ghcr.io/o/r@sha256:" + "a" * 64, "REPORT": "application", "REPORTS": "reports", "REGISTRY_LOGIN": login,
                                         "TRIVY_VERSION": "9.9.9"}, bin_dir, cwd=temp)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(all("-e TRIVY_USERNAME -e TRIVY_PASSWORD" in call for call in self.calls(temp)), expected, login)

    def test_a_fixable_critical_finding_or_a_scanner_error_fails_the_step(self):
        result, calls = self.scan("sha256:app", "application", fail_on=["--exit-code 10"])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls), 3)
        result, calls = self.scan("sha256:app", "application", fail_on=["image --scanners vuln --severity HIGH,CRITICAL"])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls), 1, "a scanner error must stop the step before any gate decision")

    def test_both_images_are_scanned_even_when_the_first_scan_fails_and_nothing_after_the_scans_then_runs(self):
        nginx_scan = self.step["Scan Nginx Image"]["if"]
        for application, failed, expected in [("success", "success", True), ("failure", "failure", True), ("skipped", "failure", False)]:
            context = {"steps": {"scan_application": {"outcome": application}}}
            self.assertEqual(runs(nginx_scan, context, failed), expected, application)
        self.assertFalse(runs(nginx_scan, {"steps": {"scan_application": {"outcome": "success"}}}, "cancelled"))
        for later in ("Test Proxy & Runtime", "Start Test Stack", "Authenticate GHCR", "Publish Images"):
            self.assertFalse(runs(self.step[later].get("if"), self.event("push"), "failure"), later)

    def test_trivy_stays_pinned_to_an_immutable_digest_instead_of_a_tag_or_an_action(self):
        """A digest cannot be moved after the fact, which is what the March 2026 compromise did to tags. It says nothing about signatures: see the verification notes in versions.env."""
        self.assertRegex((ROOT / "versions.env").read_text(), r"(?m)^TRIVY_VERSION=\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$")
        for path in (ROOT / ".github").rglob("*.yml"):
            self.assertNotIn("aquasecurity/", path.read_text().replace("ghcr.io/aquasecurity/trivy", ""), path.name)

    def publish(self, attempt, fail_on=()):
        with tempfile.TemporaryDirectory(prefix="publish-") as directory:
            temp = Path(directory)
            bin_dir = self.fake_docker(temp, fail_on=fail_on)
            (temp / "env").touch()
            result = run_step(self.step["Publish Images"], {"GITHUB_REPOSITORY": "Owner/Repo", "GITHUB_RUN_ID": "4242", "GITHUB_RUN_ATTEMPT": str(attempt), "GITHUB_ENV": str(temp / "env"),
                                                            "BMH_TEST_APP_IMAGE": "sha256:app", "BMH_TEST_NGINX_IMAGE": "sha256:nginx"}, bin_dir)
            return result, self.calls(temp), (temp / "env").read_text().splitlines()

    def test_every_attempt_publishes_the_tested_image_ids_under_its_own_build_tag(self):
        result, first, env = self.publish(1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(first, ["tag sha256:app ghcr.io/owner/repo:build-4242-1", "tag sha256:nginx ghcr.io/owner/repo-nginx:build-4242-1",
                                 "push ghcr.io/owner/repo:build-4242-1", "push ghcr.io/owner/repo-nginx:build-4242-1"])
        self.assertEqual(env, ["RELEASE_APP=ghcr.io/owner/repo:build-4242-1", "RELEASE_NGINX=ghcr.io/owner/repo-nginx:build-4242-1"])
        _, second, _ = self.publish(2)
        self.assertFalse({call for call in first if call.startswith("push")} & {call for call in second if call.startswith("push")}, "a rerun must never push to an earlier attempt's tag")

    def test_a_failed_push_fails_the_job_so_nothing_is_recorded_or_authorized(self):
        for failing in ("repo:build", "repo-nginx:build"):
            with self.subTest(failing=failing):
                result, _, env = self.publish(1, fail_on=[f"push ghcr.io/owner/{failing}"])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(env, [])

    def record(self, repo_digests):
        with tempfile.TemporaryDirectory(prefix="record-") as directory:
            temp = Path(directory)
            bin_dir = self.fake_docker(temp, repo_digests=repo_digests)
            (temp / "out").touch()
            result = run_step(self.step["Record Release"], {"GITHUB_RUN_ATTEMPT": "2", "GITHUB_OUTPUT": str(temp / "out"), "GITHUB_STEP_SUMMARY": str(temp / "summary"),
                                                            "RELEASE_APP": "ghcr.io/owner/repo:build-4242-2", "RELEASE_NGINX": "ghcr.io/owner/repo-nginx:build-4242-2"}, bin_dir)
            return result, (temp / "out").read_text().splitlines()

    def test_the_recorded_digest_is_the_one_of_the_repository_the_image_was_pushed_to_even_when_the_image_has_others(self):
        ours_app, ours_nginx = "ghcr.io/owner/repo@sha256:" + "1" * 64, "ghcr.io/owner/repo-nginx@sha256:" + "2" * 64
        result, output = self.record({"ghcr.io/owner/repo:build-4242-2": ["docker.io/other/repo@sha256:" + "9" * 64, ours_app],
                                      "ghcr.io/owner/repo-nginx:build-4242-2": [ours_nginx, "ghcr.io/owner/repo@sha256:" + "8" * 64]})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output, [f"image={ours_app}", f"nginx_image={ours_nginx}", "build_attempt=2"])

    def test_an_image_without_exactly_one_digest_of_its_repository_is_never_recorded(self):
        ours_nginx = "ghcr.io/owner/repo-nginx@sha256:" + "2" * 64
        for name, digests in [("no digest at all", []), ("only another repository", ["ghcr.io/other/repo@sha256:" + "1" * 64]),
                              ("two different digests", ["ghcr.io/owner/repo@sha256:" + "1" * 64, "ghcr.io/owner/repo@sha256:" + "3" * 64])]:
            with self.subTest(name):
                result, output = self.record({"ghcr.io/owner/repo:build-4242-2": digests, "ghcr.io/owner/repo-nginx:build-4242-2": [ours_nginx]})
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(output, [])

    def test_the_release_is_created_only_after_every_job_passed_and_only_by_a_push_to_main(self):
        authorize = self.jobs["authorize"]
        self.assertEqual(sorted(authorize["needs"]), ["publish", "static", "unit", "visual"])
        results = {"static": "success", "unit": "success", "visual": "success", "publish": "success"}
        for event, ref, changes, expected in [("push", "refs/heads/main", {}, True), ("push", "refs/heads/main", {"visual": "failure"}, False),
                                              ("push", "refs/heads/main", {"unit": "skipped"}, False), ("push", "refs/heads/main", {"publish": "cancelled"}, False),
                                              ("pull_request", "refs/pull/7/merge", {}, False), ("workflow_dispatch", "refs/heads/main", {}, False)]:
            context = {**self.event(event, ref), "needs": {name: {"result": result} for name, result in {**results, **changes}.items()}}
            with self.subTest(event=event, changes=changes):
                self.assertEqual(job_runs(authorize["if"], context), expected)
        # It runs no repository code: no checkout and no action, only the one command that creates the release.
        self.assertEqual([step["name"] for step in authorize["steps"]], ["Create Release"])
        self.assertNotIn("uses", authorize["steps"][0])

    def test_the_release_is_named_after_the_authorizing_attempt_and_records_the_images_of_the_build_attempt(self):
        step = self.jobs["authorize"]["steps"][0]
        with tempfile.TemporaryDirectory(prefix="authorize-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            (temp / "bin/gh").write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> {temp / "gh-calls"}\n')
            (temp / "bin/gh").chmod(0o755)
            env = {"GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "4242", "GITHUB_RUN_ATTEMPT": "3", "GITHUB_REPOSITORY": "Owner/Repo", "BUILD_ATTEMPT": "1",
                   "IMAGE": "ghcr.io/owner/repo@sha256:" + "1" * 64, "NGINX_IMAGE": "ghcr.io/owner/repo-nginx@sha256:" + "2" * 64}
            result = run_step(step, env, temp / "bin", cwd=temp)
            self.assertEqual(result.returncode, 0, result.stderr)
            record = json.loads((temp / "release.json").read_text())
            call = (temp / "gh-calls").read_text()
        # Attempt 3 completed the workflow, but the images were built by attempt 1 and kept when only the failed jobs ran again.
        self.assertEqual(record, {"revision": "a" * 40, "run_id": 4242, "run_attempt": 3, "build_attempt": 1, "image": env["IMAGE"], "nginx_image": env["NGINX_IMAGE"]})
        self.assertTrue(call.startswith("release create release-4242-3 release.json --repo Owner/Repo --target " + "a" * 40), call)
        self.assertIn("--latest=false", call)

    def test_the_unit_job_leaves_out_exactly_the_markers_that_the_release_job_runs(self):
        """pytest.ini declares the markers and the unit job lists them again: a new marker must be added to both or the test fails."""
        markers = set(re.findall(r"^\s+(needs_\w+):", (ROOT / "pytest.ini").read_text(), re.M))
        python = next(step["run"] for step in self.jobs["unit"]["steps"] if step["name"] == "Test Python")
        self.assertEqual(set(re.findall(r"needs_\w+", python)), markers)

    def test_every_bake_target_a_workflow_asks_for_is_defined(self):
        defined = set(re.findall(r'^(?:target|group) "(\w+)"', (ROOT / "docker-bake.hcl").read_text(), re.M))
        asked = set()
        for name in ("ci.yml", "update-visual-baselines.yml"):
            workflow, _ = load_workflow(name)
            for job in workflow["jobs"].values():
                asked |= {step["with"]["targets"] for step in job["steps"] if step.get("uses") == "./.github/actions/bake"}
        self.assertTrue(asked and asked <= defined, (asked, defined))

    def test_both_runtime_images_are_built_locally_with_the_revision_label_and_are_only_pushed_by_the_publish_step(self):
        text = (ROOT / "docker-bake.hcl").read_text()
        self.assertIn('"org.opencontainers.image.revision" = GITHUB_SHA', text)
        self.assertIn('output = ["type=docker"]', text)
        self.assertNotIn("ghcr.io", text)
        self.assertNotIn("org.opencontainers.image.revision", (ROOT / "Dockerfile").read_text())


class TestUpdateScreenshotsWorkflow(unittest.TestCase):
    """update-visual-baselines.yml is manual only and ends by starting ci.yml on the branch it pushed."""

    def setUp(self):
        self.workflow, self.trigger = load_workflow("update-visual-baselines.yml")
        self.job = self.workflow["jobs"]["screenshots"]

    def test_permissions_are_minimal(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.job["permissions"],
                         {"contents": "write", "pull-requests": "write", "actions": "write"})

    def test_the_push_token_comes_from_the_environment_through_the_gh_credential_helper_after_the_containers_finished(self):
        steps = self.job["steps"]
        checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout"))
        self.assertIs(checkout["with"]["persist-credentials"], False)
        names = [step["name"] for step in steps]
        push = next(step for step in steps if step["name"].startswith("Open a PR"))
        run = push["run"]
        self.assertEqual(push["env"]["GH_TOKEN"], "${{ github.token }}")
        self.assertIn("gh auth setup-git", run)
        self.assertNotIn("--global", run)
        self.assertNotIn("extraheader", run)
        # Only the last step has the token, and it runs after every step that starts a screenshot container.
        self.assertEqual(names[-1], push["name"])
        self.assertEqual([step["name"] for step in steps if "GH_TOKEN" in step.get("env", {})], [push["name"]])
        self.assertLess(run.index("gh auth setup-git"), run.index("git push"))



def needs_of(job):
    return job["needs"] if isinstance(job["needs"], list) else [job["needs"]]


class TestCdWorkflow(unittest.TestCase):
    """cd.yml deploys a release that CI authorized and calls one release workflow per environment; these tests check the rules that must always hold, not the wording."""

    SHA = "b" * 40
    REPO = "Owner/Repo"
    TAG = "release-55-2"

    def setUp(self):
        self.workflow, self.trigger = load_workflow("cd.yml")
        self.jobs = self.workflow["jobs"]
        self.reusable, self.reusable_trigger = load_workflow("deploy-environment.yml")
        self.rjobs = self.reusable["jobs"]
        self.deploy = self.rjobs["deploy"]
        self.host = self.rjobs["host"]
        self.resolve = self.jobs["resolve"]
        self.steps = {step["name"]: step for step in self.resolve["steps"]}
        self.staging, self.prod = self.jobs["release-staging"], self.jobs["release-prod"]

    def automatic(self, conclusion="success", event="push", branch="main", attempt=2):
        return {"github": {"event_name": "workflow_run", "event": {"workflow_run": {"id": 55, "run_attempt": attempt, "conclusion": conclusion, "event": event, "head_branch": branch}}}}

    def manual(self, environment="staging", release="release-55-1"):
        return {"github": {"event_name": "workflow_dispatch"}, "inputs": {"environment": environment, "release": release}}

    def test_cd_runs_after_ci_or_by_hand_and_names_the_ci_workflow_it_follows(self):
        self.assertEqual(set(self.trigger), {"workflow_run", "workflow_dispatch"})
        self.assertEqual(self.trigger["workflow_run"]["workflows"], [load_workflow("ci.yml")[0]["name"]])
        self.assertEqual(self.trigger["workflow_run"]["types"], ["completed"])
        self.assertNotIn("concurrency", self.workflow)

    def test_cd_never_builds_publishes_or_provisions(self):
        """Structural only: CD deploys the digests CI recorded and Terraform runs only in Infra - Terraform."""
        for workflow in ("cd.yml", "deploy-environment.yml"):
            text = (ROOT / ".github/workflows" / workflow).read_text()
            for forbidden in (r"actions/bake", r"docker/bake-action", r"docker build(?!x)", r"docker push", r"docker tag", r"terraform apply", r"infra\.yml"):
                self.assertIsNone(re.search(forbidden, text), f"{workflow} must not use {forbidden}")
        self.assertFalse((ROOT / "scripts/ci/publish_images.py").exists())
        for key in ("terraform_action", "deploy"):
            self.assertNotIn(key, self.reusable_trigger["workflow_call"]["inputs"])

    def test_only_a_successful_push_to_main_ci_run_starts_an_automatic_deploy_and_only_staging_gets_it_while_a_manual_prod_release_goes_through_staging(self):
        for context, expected in [(self.automatic(), True), (self.automatic("failure"), False), (self.automatic("cancelled"), False),
                                  (self.automatic(event="pull_request"), False), (self.automatic(event="workflow_dispatch"), False),
                                  (self.automatic(branch="feature"), False), (self.manual(), True)]:
            with self.subTest(run=context["github"].get("event", context["github"])):
                self.assertEqual(runs(self.resolve["if"], context), expected)
        released = {"needs": {"resolve": {"result": "success"}, "release-staging": {"result": "success"}}}
        # Staging is released by every automatic run and every manual run (a prod release deploys the same release to staging first); prod only by a manual prod run.
        for context, staging, prod in [(self.automatic(), True, False), (self.manual("staging"), True, False), (self.manual("prod"), True, True)]:
            with self.subTest(event=context["github"]["event_name"], environment=context.get("inputs", {}).get("environment")):
                self.assertEqual(job_runs(self.staging["if"], {**context, **released}), staging)
                self.assertEqual(job_runs(self.prod["if"], {**context, **released}), prod)
        for name in ("release-staging", "release-prod"):
            for result in ("skipped", "failure"):
                context = {**self.manual("prod" if name == "release-prod" else "staging"), "needs": {"resolve": {"result": result}}}
                self.assertFalse(job_runs(self.jobs[name]["if"], context), (name, result))

    def test_prod_waits_for_staging_and_a_staging_that_did_not_succeed_never_lets_it_through(self):
        # A staging that is intentionally absent ends green (the reusable workflow finds no server and stops), so only success continues.
        self.assertEqual(self.prod["needs"], ["resolve", "release-staging"])
        for staging_result, expected in [("success", True), ("failure", False), ("cancelled", False), ("skipped", False)]:
            context = {**self.manual("prod"), "needs": {"resolve": {"result": "success"}, "release-staging": {"result": staging_result}}}
            self.assertEqual(job_runs(self.prod["if"], context), expected, staging_result)
        # A staging deploy deferred for planned downtime ends green but deployed nothing, so prod waits; a staging with no server has no deferral.
        for deferred, expected in [("true", False), ("false", True), (None, True)]:
            context = {**self.manual("prod"), "needs": {"resolve": {"result": "success"}, "release-staging": {"result": "success", "outputs": {"deferred": deferred}}}}
            self.assertEqual(job_runs(self.prod["if"], context), expected, deferred)

    def test_only_a_person_can_allow_planned_downtime_and_it_is_off_by_default(self):
        box = self.trigger["workflow_dispatch"]["inputs"]["allow_planned_downtime"]
        self.assertEqual((box["type"], box["default"]), ("boolean", False))
        self.assertEqual(self.reusable_trigger["workflow_call"]["inputs"]["allow_planned_downtime"]["default"], False)
        for context, expected in [(self.automatic(), False), ({**self.manual(), "inputs": {"environment": "staging", "allow_planned_downtime": False}}, False),
                                  ({**self.manual(), "inputs": {"environment": "staging", "allow_planned_downtime": True}}, True)]:
            self.assertIs(interpolate(self.staging["with"]["allow_planned_downtime"], context) in (True, "true"), expected, context)
        self.assertEqual(self.prod["with"]["allow_planned_downtime"], "${{ inputs.allow_planned_downtime }}")

    def test_the_state_is_confirmed_with_aws_before_a_server_is_skipped_or_deployed(self):
        names = [step["name"] for step in self.host["steps"]]
        confirm = names.index("Confirm with AWS that the server exists, or that it is absent")
        self.assertGreater(confirm, names.index("Read the server and settings from remote state"))
        self.assertLess(confirm, names.index("Say that the environment is off"))
        script = self.host["steps"][confirm]["run"]
        # Only a NotFoundException counts as absent; any other AWS answer stops the run, and a disagreement with the state does too.
        self.assertIn("NotFoundException", script)
        self.assertIn("could not say whether", script)
        self.assertEqual(script.count("exit 1"), 3)

    def test_a_missing_server_fails_only_the_run_of_the_environment_a_person_asked_for(self):
        for job, context, expected in [("release-staging", self.manual("staging"), True), ("release-staging", self.manual("prod"), False),
                                       ("release-staging", self.automatic(), False), ("release-prod", self.manual("prod"), True)]:
            value = self.jobs[job]["with"]["fail_when_off"]
            asked = interpolate(value, context) if isinstance(value, str) else value
            self.assertIs(asked in (True, "true"), expected, (job, context["github"]["event_name"]))
        fail = next(step for step in self.host["steps"] if step["name"] == "Fail when a person asked for an environment that has no server")
        self.assertTrue(runs(fail["if"], {"steps": {"host": {"outputs": {"active": "false"}}}, "inputs": {"fail_when_off": True}}))
        self.assertFalse(runs(fail["if"], {"steps": {"host": {"outputs": {"active": "false"}}}, "inputs": {"fail_when_off": False}}))
        self.assertFalse(runs(fail["if"], {"steps": {"host": {"outputs": {"active": "true"}}}, "inputs": {"fail_when_off": True}}))

    def test_an_automatic_run_deploys_the_release_of_the_attempt_that_completed_and_never_the_newest_or_latest_one(self):
        """Releases are immutable per attempt, so a rerun that finishes while CD runs cannot change what this run deploys."""
        self.assertEqual(interpolate(self.resolve["env"]["TAG"], self.automatic(attempt=2)), "release-55-2")
        self.assertEqual(interpolate(self.resolve["env"]["TAG"], self.automatic(attempt=3)), "release-55-3")
        self.assertEqual(interpolate(self.resolve["env"]["TAG"], self.manual(release="release-9-1")), "release-9-1")
        self.assertEqual(self.trigger["workflow_dispatch"]["inputs"]["release"]["required"], True)
        self.assertNotRegex(json.dumps(self.resolve), r"release list|--latest|releases/latest")

    def test_a_release_must_be_requested_from_main_by_its_tag(self):
        step = self.steps["Check Release Rules"]
        for ref, tag, passes in [("refs/heads/main", "release-123-1", True), ("refs/heads/other", "release-123-1", False), ("refs/heads/main", "", False),
                                 ("refs/heads/main", "latest", False), ("refs/heads/main", "release-123", False), ("refs/heads/main", "build-123-1", False),
                                 ("refs/heads/main", "release-1-1;echo", False)]:
            with self.subTest(ref=ref, tag=tag):
                result = run_step(step, {"GITHUB_REF": ref, "TAG": tag})
                self.assertEqual(result.returncode == 0, passes)
                if not passes:
                    self.assertIn("::error::", result.stdout)

    def fake_gh(self, temp, release=None, record=None, run=None):
        """A stand-in for gh: `release view` prints the release, `release download --output` writes the record, `api` prints the CI run attempt or fails when there is none."""
        (temp / "bin").mkdir()
        (temp / "fixture.json").write_text(json.dumps({"release": release, "record": record, "run": run}))
        (temp / "bin/gh").write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            f"open({str(temp / 'calls')!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            f"fixture = json.load(open({str(temp / 'fixture.json')!r}))\n"
            "if sys.argv[1:3] == ['release', 'view']:\n    print(json.dumps(fixture['release']))\n"
            "elif sys.argv[1:3] == ['release', 'download']:\n"
            "    record = fixture['record']\n    open(sys.argv[sys.argv.index('--output') + 1], 'w').write(record if isinstance(record, str) else json.dumps(record))\n"
            "elif sys.argv[1] == 'api':\n"
            "    run = fixture['run']\n"
            "    if run is None:\n        print('gh: Not Found (HTTP 404)', file=sys.stderr)\n        sys.exit(1)\n"
            "    if isinstance(run, dict) and '__error__' in run:\n        print(run['__error__'], file=sys.stderr)\n        sys.exit(1)\n"
            "    print(json.dumps(run))\n"
            "else:\n    sys.exit(1)\n")
        (temp / "bin/gh").chmod(0o755)
        return temp / "bin"

    def release(self, **changes):
        return {**{"tagName": self.TAG, "isDraft": False, "isImmutable": False, "author": {"login": "github-actions[bot]"}}, **changes}

    def read_release(self, release):
        with tempfile.TemporaryDirectory(prefix="read-release-") as directory:
            temp = Path(directory)
            bin_dir = self.fake_gh(temp, release=release, record=self.record())
            result = run_step(self.steps["Read Release"], {"TAG": self.TAG, "GITHUB_REPOSITORY": self.REPO, "RUNNER_TEMP": str(temp)}, bin_dir)
            return result, (temp / "calls").read_text().splitlines(), (temp / "release.json").exists()

    def test_only_a_published_release_created_by_the_ci_bot_is_read_and_its_record_is_not_even_downloaded_otherwise(self):
        result, calls, downloaded = self.read_release(self.release())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(downloaded)
        self.assertEqual(len(calls), 2)
        for name, release in [("a draft", self.release(isDraft=True)), ("a person's release", self.release(author={"login": "someone"})),
                              ("another tag", self.release(tagName="release-55-1"))]:
            with self.subTest(name):
                result, calls, downloaded = self.read_release(release)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(downloaded)
                self.assertEqual(len(calls), 1)
                self.assertIn("::error::", result.stdout)

    def record(self, **changes):
        record = {"revision": self.SHA, "run_id": 55, "run_attempt": 2, "build_attempt": 1,
                  "image": "ghcr.io/owner/repo@sha256:" + "1" * 64, "nginx_image": "ghcr.io/owner/repo-nginx@sha256:" + "2" * 64}
        return {**record, **changes}

    def attempt(self, **changes):
        run = {"path": ".github/workflows/ci.yml", "event": "push", "head_branch": "main", "conclusion": "success", "run_attempt": 2, "head_sha": self.SHA,
               "head_repository": {"full_name": self.REPO}}
        return {**run, **changes}

    GONE = object()

    def verify(self, record=None, attempt=None, immutable=False, trigger=""):
        with tempfile.TemporaryDirectory(prefix="verify-release-") as directory:
            temp = Path(directory)
            bin_dir = self.fake_gh(temp, run=None if attempt is self.GONE else attempt or self.attempt())
            record = record if record is not None else self.record()
            (temp / "release.json").write_text(record if isinstance(record, str) else json.dumps(record))
            (temp / "meta.json").write_text(json.dumps(self.release(isImmutable=immutable)))
            (temp / "out").touch()
            result = run_step(self.steps["Verify Release"], {"TAG": self.TAG, "GITHUB_REPOSITORY": self.REPO, "RUNNER_TEMP": str(temp), "GITHUB_OUTPUT": str(temp / "out"),
                                                             "TRIGGER_REVISION": trigger}, bin_dir)
            return result, (temp / "out").read_text(), (temp / "calls").read_text().splitlines() if (temp / "calls").exists() else []

    def test_the_deployed_images_are_exactly_the_digests_of_the_record_and_the_exact_authorizing_attempt_is_the_one_checked(self):
        result, output, calls = self.verify()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.splitlines(), ["image=ghcr.io/owner/repo@sha256:" + "1" * 64, "nginx_image=ghcr.io/owner/repo-nginx@sha256:" + "2" * 64, f"revision={self.SHA}"])
        # The attempt that authorized the release (2), never the latest attempt of the run: a later failed rerun must not invalidate it.
        self.assertEqual(calls, ["api repos/Owner/Repo/actions/runs/55/attempts/2"])

    def test_a_record_of_another_release_with_a_tag_or_a_foreign_image_or_an_impossible_build_attempt_is_refused(self):
        for name, record in [("another run", self.record(run_id=56)), ("another attempt", self.record(run_attempt=1)), ("a short revision", self.record(revision="abc")),
                             ("a build attempt later than the authorizing one", self.record(build_attempt=3)), ("build attempt zero", self.record(build_attempt=0)),
                             ("a fractional build attempt", self.record(build_attempt=1.5)), ("a text build attempt", self.record(build_attempt="1")),
                             ("no build attempt", {key: value for key, value in self.record().items() if key != "build_attempt"}),
                             ("a tag instead of a digest", self.record(image="ghcr.io/owner/repo:latest")), ("a short digest", self.record(image="ghcr.io/owner/repo@sha256:abc")),
                             ("an image of another repository", self.record(image="ghcr.io/evil/repo@sha256:" + "1" * 64)),
                             ("an nginx image of another repository", self.record(nginx_image="ghcr.io/owner/other-nginx@sha256:" + "2" * 64)),
                             ("the app image where nginx belongs", self.record(nginx_image="ghcr.io/owner/repo@sha256:" + "2" * 64)),
                             ("a missing image", {key: value for key, value in self.record().items() if key != "image"}), ("no JSON", "not json")]:
            with self.subTest(name):
                result, output, _ = self.verify(record=record)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(output, "")

    def test_the_authorizing_attempt_must_be_a_successful_push_to_main_attempt_of_ci_for_that_exact_revision(self):
        for name, change in [("a failed attempt", {"conclusion": "failure"}), ("an unfinished attempt", {"conclusion": None}), ("another workflow", {"path": ".github/workflows/infra.yml"}),
                             ("a pull request attempt", {"path": ".github/workflows/ci.yml@refs/pull/7/merge", "event": "pull_request"}),
                             ("a manual CI attempt", {"event": "workflow_dispatch"}), ("another branch", {"head_branch": "feature"}), ("another revision", {"head_sha": "c" * 40}),
                             ("another attempt number", {"run_attempt": 3}), ("a fork", {"head_repository": {"full_name": "someone/repo"}})]:
            with self.subTest(name):
                result, output, _ = self.verify(attempt=self.attempt(**change))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(output, "")
                self.assertIn("::error::", result.stdout)
        # A failing check is final, immutable release or not.
        result, _, _ = self.verify(attempt=self.attempt(conclusion="failure"), immutable=True)
        self.assertNotEqual(result.returncode, 0)

    def test_after_a_workflow_run_the_release_must_carry_the_revision_of_that_run(self):
        self.assertEqual(self.verify(trigger=self.SHA)[0].returncode, 0)
        self.assertEqual(self.verify(trigger="")[0].returncode, 0)
        result, output, _ = self.verify(trigger="c" * 40)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output, "")

    def test_an_authorization_that_cannot_be_verified_stops_the_deploy_whatever_the_reason(self):
        """A missing attempt (404), no permission, rate limit, server or network error: nothing is deployed, and immutability never substitutes for the check."""
        for name, error in [("a missing attempt", "gh: Not Found (HTTP 404)"), ("no permission", "gh: Forbidden (HTTP 403)"), ("a bad credential", "gh: Bad credentials (HTTP 401)"),
                            ("a rate limit", "gh: API rate limit exceeded (HTTP 429)"), ("a server error", "gh: Internal Server Error (HTTP 500)"),
                            ("a network failure", "error connecting to api.github.com")]:
            for immutable in (False, True):
                with self.subTest(name, immutable=immutable):
                    result, output, _ = self.verify(attempt={"__error__": error}, immutable=immutable)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(output, "")
                    self.assertIn("could not be verified", result.stdout)
        result, output, _ = self.verify(attempt=self.GONE, immutable=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output, "")

    def test_staging_and_prod_get_the_very_same_image_pair_from_this_one_job(self):
        for key in ("image", "nginx_image", "revision"):
            self.assertEqual(self.staging["with"][key], self.prod["with"][key])
            self.assertIn("needs.resolve.outputs", self.prod["with"][key])
        self.assertEqual(self.resolve["outputs"].keys(), {"image", "nginx_image", "revision"})
        self.assertEqual([name for name, job in {**self.jobs, **self.rjobs}.items() if any(step["name"] == "Verify Release" for step in job.get("steps", []))], ["resolve"])

    def test_the_two_releases_are_the_same_workflow_and_prod_waits_for_staging(self):
        """Structural only: GitHub's reusable-workflow calls and job graph cannot be run locally."""
        self.assertEqual(self.staging["uses"], "./.github/workflows/deploy-environment.yml")
        self.assertEqual(self.staging["uses"], self.prod["uses"])
        self.assertEqual(needs_of(self.staging), ["resolve"])
        self.assertEqual(needs_of(self.prod), ["resolve", "release-staging"])
        for job in (self.staging, self.prod):
            self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write", "packages": "read", "issues": "write"})
        self.assertEqual(self.reusable_trigger["workflow_call"]["outputs"], {"deferred": {
            "description": "true when the release needs planned downtime that was not allowed; nothing was deployed.", "value": "${{ jobs.deploy.outputs.deferred }}"}})
        self.assertEqual({name for name, job in self.jobs.items() if "uses" in job}, {"release-staging", "release-prod"})

    def test_no_job_hard_codes_its_environment(self):
        """Structural only: it reads the YAML text for names, which no script run can show."""
        self.assertEqual(self.deploy["environment"]["name"], "${{ inputs.environment }}")
        for workflow in (self.workflow, self.reusable, load_workflow("infra.yml")[0]):
            for name, job in workflow["jobs"].items():
                self.assertNotIn(job.get("environment"), ("staging", "prod"), name)
        self.assertEqual(self.staging["with"]["environment"], "staging")
        self.assertEqual(self.prod["with"]["environment"], "prod")
        text = (ROOT / ".github/workflows/deploy-environment.yml").read_text()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        self.assertNotRegex(code, r"\b(staging|prod)\b")

    def test_a_deploy_survives_skipped_needs_but_never_a_failed_one(self):
        for name in ("release-staging", "release-prod"):
            job = self.jobs[name]
            self.assertIn("!cancelled()", job["if"], name)
            self.assertIn("needs.resolve.result == 'success'", job["if"], name)
        self.assertNotIn("needs", self.host)
        self.assertEqual(needs_of(self.deploy), ["host"])

    def test_deploys_of_one_environment_wait_for_each_other_and_for_terraform_and_never_cancel(self):
        infra_group = load_workflow("infra.yml")[0]["concurrency"]["group"]
        self.assertIn("-host", infra_group)
        self.assertEqual(self.deploy["concurrency"]["group"], "${{ inputs.environment }}-host")
        self.assertIs(self.deploy["concurrency"]["cancel-in-progress"], False)
        self.assertNotIn("concurrency", self.host)

    def test_permissions_are_least_privilege_per_job_and_nothing_writes_to_the_repository_or_the_registry(self):
        self.assertEqual(self.workflow["permissions"], {})
        self.assertEqual(self.reusable["permissions"], {"contents": "read"})
        self.assertEqual(self.resolve["permissions"], {"contents": "read", "actions": "read"})
        self.assertEqual(self.host["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(self.deploy["permissions"], {"contents": "read", "id-token": "write", "packages": "read"})
        # Only the job that reports planned maintenance writes issues; it has no cloud token and no registry access.
        self.assertEqual(self.rjobs["report-maintenance"]["permissions"], {"contents": "read", "issues": "write"})
        for jobs in (self.jobs, self.rjobs):
            for name, job in jobs.items():
                for scope in ("contents", "packages", "actions"):
                    self.assertNotEqual(job.get("permissions", {}).get(scope), "write", name)
        # A caller must grant at least what its nested jobs ask for.
        rank = {"read": 1, "write": 2}
        for job in (self.staging, self.prod):
            for nested in (self.host, self.deploy, self.rjobs["report-maintenance"]):
                for scope, level in nested["permissions"].items():
                    self.assertGreaterEqual(rank.get(job["permissions"].get(scope), 0), rank[level], scope)
        # The read-only host job has no GitHub Environment, so it keeps the plan role's OIDC subject.
        self.assertNotIn("environment", self.host)
        self.assertEqual(next(step for step in self.host["steps"] if step.get("uses") == "./.github/actions/infra-setup")["with"], {"role": "plan"})

    def test_only_the_diagnostics_step_may_fail_without_failing_the_job(self):
        for step in self.deploy["steps"]:
            if step["name"] != "Collect server diagnostics":
                self.assertNotIn("continue-on-error", step, step["name"])
        self.assertNotIn("terraform -chdir", yaml.safe_dump(self.deploy))

    def test_a_missing_server_is_skipped_green_unless_the_environment_was_asked_for(self):
        self.assertEqual(self.deploy["outputs"], {"deferred": "${{ steps.deferral.outputs.deferred }}", "maintenance": "${{ steps.deferral.outputs.maintenance }}"})
        self.assertNotIn("if", self.deploy["steps"][-1])  # runs only when every step before it succeeded
        self.assertIn("needs.host.outputs.active", self.deploy["if"])
        for output in ("active", "instance", "region", "address", "dns_managed", "configuration"):
            self.assertIn(output, self.host["outputs"])
        fail = next(step for step in self.host["steps"] if step["name"] == "Fail when a person asked for an environment that has no server")
        for asked, expected in [(False, False), (True, True)]:
            context = {"steps": {"host": {"outputs": {"active": "false"}}}, "inputs": {"fail_when_off": asked}}
            self.assertEqual(runs(fail["if"], context), expected, asked)

    def test_the_registry_token_reaches_only_the_steps_that_talk_to_the_registry(self):
        self.assertNotIn("GHCR_TOKEN", self.deploy.get("env", {}))
        for step in self.deploy["steps"]:
            if "GHCR_TOKEN" in step.get("env", {}):
                self.assertEqual(step["env"]["GHCR_USERNAME"], "${{ github.actor }}")
                self.assertEqual(step["env"]["GHCR_TOKEN"], "${{ github.token }}")
        self.assertNotIn("GHCR_TOKEN", json.dumps(self.resolve))
        self.assertNotIn("GHCR_USER:", (ROOT / ".github/workflows/cd.yml").read_text())


class TestReleaseEnvironmentDeployJob(unittest.TestCase):
    def setUp(self):
        workflow, _ = load_workflow("deploy-environment.yml")
        self.job = workflow["jobs"]["deploy"]
        self.names = [step["name"] for step in self.job["steps"]]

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
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env={**env, "DEFERRED": "true"}, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"Deferred {'a' * 40} on staging", (temp / "summary").read_text().splitlines()[-1])

    def test_a_deferral_is_read_only_from_this_job_and_skips_the_acceptance_check_and_the_rollback(self):
        step = next(step for step in self.job["steps"] if step["name"] == "Read whether the release was deferred for planned downtime")
        self.assertLess(self.names.index("Deploy the release with Ansible"), self.names.index(step["name"]))
        self.assertLess(self.names.index(step["name"]), self.names.index("Check HTTPS, assets and deployed version"))
        with tempfile.TemporaryDirectory(prefix="deferral-step-") as directory:
            temp = Path(directory)
            env = dict(os.environ, RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(temp / "out"))
            subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=True, capture_output=True)
            self.assertEqual((temp / "out").read_text(), "deferred=false\n")
            (temp / "maintenance.json").write_text('{"release": "r", "reason": "the MySQL container changes"}')
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=True, capture_output=True, text=True)
            self.assertIn("deferred=true\nmaintenance={\"release\":\"r\",\"reason\":\"the MySQL container changes\"}\n", (temp / "out").read_text())
            self.assertIn("::notice::Deferred", result.stdout)
        acceptance = next(step for step in self.job["steps"] if step["name"] == "Check HTTPS, assets and deployed version")
        self.assertFalse(runs(acceptance["if"], {"steps": {"deferral": {"outputs": {"deferred": "true"}}}}))
        self.assertTrue(runs(acceptance["if"], {"steps": {"deferral": {"outputs": {"deferred": "false"}}}}))
        rollback = next(step for step in self.job["steps"] if step["name"] == "Roll back to the previous release")
        self.assertFalse(runs(rollback["if"], {"steps": {"deploy": {"outcome": "success"}, "acceptance": {"outcome": "skipped"}}}, "success"))

    def test_a_deferral_from_configure_skips_the_deploy_playbook(self):
        step = next(step for step in self.job["steps"] if step["name"] == "Deploy the release with Ansible")
        with tempfile.TemporaryDirectory(prefix="deploy-guard-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            (temp / "bin/ansible-playbook").write_text('#!/bin/bash\necho "$*" >> "$RUNNER_TEMP/calls"\n')
            (temp / "bin/ansible-playbook").chmod(0o755)
            env = dict(os.environ, RUNNER_TEMP=str(temp), PATH=f"{temp / 'bin'}:{os.environ['PATH']}")
            subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=True)
            self.assertEqual((temp / "calls").read_text(), f"infra/ansible/deploy.yml --extra-vars @{temp}/release.json\n")
            (temp / "calls").unlink()
            (temp / "maintenance.json").write_text("{}")
            subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=True)
            self.assertFalse((temp / "calls").exists())

    def test_the_maintenance_report_runs_after_every_finished_deploy_and_can_never_fail_the_run(self):
        workflow, _ = load_workflow("deploy-environment.yml")
        job = workflow["jobs"]["report-maintenance"]
        self.assertEqual(job["needs"], ["host", "deploy"])
        self.assertEqual(job["concurrency"], {"group": "${{ inputs.environment }}-maintenance-issue", "cancel-in-progress": False})
        for active, deploy, expected in [("true", "success", True), ("true", "failure", True), ("true", "cancelled", False), ("true", "skipped", False),
                                         ("false", "skipped", False)]:
            context = {"needs": {"host": {"result": "success", "outputs": {"active": active}}, "deploy": {"result": deploy}}}
            self.assertEqual(job_runs(job["if"], context), expected, (active, deploy))
        [report] = [step for step in job["steps"] if "run" in step]
        self.assertIs(report["continue-on-error"], True)
        self.assertEqual(report["run"], "bash scripts/ci/maintenance_issue.sh")
        self.assertEqual(report["env"]["GH_TOKEN"], "${{ github.token }}")

    def test_the_job_timeout_covers_every_step_timeout(self):
        total = sum(step.get("timeout-minutes", 0) for step in self.job["steps"])
        self.assertGreaterEqual(self.job["timeout-minutes"], total)

    def test_diagnostics_are_collected_before_the_rollback_and_access_closes_last(self):
        self.assertLess(self.names.index("Collect server diagnostics"), self.names.index("Roll back to the previous release"))
        self.assertLess(self.names.index("Roll back to the previous release"), self.names.index("Close temporary SSH and HTTPS access"))

    def test_the_rollback_runs_only_when_the_deploy_or_the_acceptance_check_failed(self):
        step = next(step for step in self.job["steps"] if step["name"] == "Roll back to the previous release")
        for status, deploy, acceptance, expected in [("failure", "failure", "skipped", True), ("failure", "success", "failure", True),
                                                     ("success", "success", "success", False), ("failure", "skipped", "skipped", False),  # Configure failed
                                                     ("cancelled", "cancelled", "skipped", False), ("cancelled", "success", "cancelled", False)]:
            with self.subTest(status=status, deploy=deploy, acceptance=acceptance):
                context = {"steps": {"deploy": {"outcome": deploy}, "acceptance": {"outcome": acceptance}}}
                self.assertEqual(runs(step["if"], context, status), expected)


class TestHostStep(unittest.TestCase):
    """The host job's step that reads the server from the Terraform state, without AWS; Terraform is a stub that prints the outputs."""

    def run_step(self, outputs):
        workflow, _ = load_workflow("deploy-environment.yml")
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
                "host_configuration": {"value": {"bmh_environment": "staging", "bmh_region": "us-east-1",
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
        # Deploying an earlier release needs it: those playbooks refuse to run without it.
        self.assertIs(configuration["bmh_dns_managed"], True)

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


class TestSecurityPatternScan(unittest.TestCase):
    """The Semgrep step as written in ci.yml, with stand-ins for the download and the scanner: findings pass, a scan that did not happen fails."""

    def run_scan(self, report, scanner_status=0, checksum=None, event="push", added=None):
        workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        step = next(s for s in workflow["jobs"]["static"]["steps"] if s.get("name") == "Scan Code for Security Patterns")
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary)
            repo, bin_folder = temp / "repo", temp / "bin"
            for name in ("app/a.py", "app/static/b.js", "app/templates/c.html", "scripts/d.py", "run_scheduler.py"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text("x")
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
            for commit in ("base", "change"):
                subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "--allow-empty", "-m", commit], check=True)
            self.base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD^1"], check=True, capture_output=True, text=True).stdout.strip()
            (temp / "rules/top/python").mkdir(parents=True)
            subprocess.run(["tar", "-czf", str(temp / "rules.tar.gz"), "-C", str(temp / "rules"), "top"], check=True)
            bin_folder.mkdir()
            (bin_folder / "curl").write_text(f'#!/bin/sh\nwhile [ "$1" != --output ]; do shift; done\ncp {temp / "rules.tar.gz"} "$2"\n')
            written = temp / "report.json"
            if report is not None:
                written.write_text(json.dumps(report))
            compared = temp / "added.json"
            if added is not None:
                compared.write_text(json.dumps(added))
            (bin_folder / "docker").write_text(
                f'#!/bin/sh\necho "$*" >> {temp}/scans\ncase "$*" in *--baseline-commit*) source={compared} name=semgrep-added ;; *) source={written} name=semgrep ;; esac\n'
                f'[ ! -f $source ] || cp $source "{temp}/semgrep/report/$name.json"\nexit {scanner_status}\n')
            for stub in bin_folder.iterdir():
                stub.chmod(0o755)
            digest = checksum or hashlib.sha256((temp / "rules.tar.gz").read_bytes()).hexdigest()
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=repo, capture_output=True, text=True, timeout=60,
                                    env=dict(os.environ, PATH=f"{bin_folder}:{os.environ['PATH']}", RUNNER_TEMP=str(temp), SEMGREP_VERSION="x", GITHUB_EVENT_NAME=event,
                                             GITHUB_STEP_SUMMARY=str(temp / "summary"), SEMGREP_RULES_COMMIT="x", SEMGREP_RULES_SHA256=digest))
            summary = (temp / "summary").read_text() if (temp / "summary").exists() else ""
            self.scans = (temp / "scans").read_text().splitlines() if (temp / "scans").exists() else []
        return result, summary

    def report(self, scanned=("app/a.py", "app/static/b.js", "app/templates/c.html", "scripts/d.py", "run_scheduler.py"), errors=()):
        return {"results": [{"check_id": "rules.python.sample", "extra": {"severity": "ERROR"}}], "errors": list(errors),
                "paths": {"scanned": list(scanned)}}

    def test_findings_and_partly_read_templates_are_reported_without_failing(self):
        partial = {"level": "warn", "type": ["PartialParsing", [{"path": "app/templates/c.html"}]]}
        result, summary = self.run_scan(self.report(errors=[partial]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("| ERROR | sample | 1 |", summary)
        self.assertIn("only in part: 1", summary)

    def test_a_scan_that_did_not_happen_fails(self):
        partial = lambda path, level="warn": {"level": level, "path": path}
        cases = {"rules checksum": dict(report=self.report(), checksum="0" * 64),
                 "scanner failure": dict(report=self.report(), scanner_status=2),
                 "no report": dict(report=None),
                 "empty report": dict(report={}),
                 "a file not scanned": dict(report=self.report(scanned=("app/a.py", "app/static/b.js", "app/templates/c.html", "scripts/d.py"))),
                 "Python read in part": dict(report=self.report(errors=[partial("app/a.py")])),
                 "an error": dict(report=self.report(errors=[partial("app/templates/c.html", "error")]))}
        for name, case in cases.items():
            with self.subTest(name):
                self.assertNotEqual(self.run_scan(**case)[0].returncode, 0)

    def test_a_pull_request_also_shows_what_it_adds_to_its_base_without_failing(self):
        added = {"results": [{"check_id": "rules.python.sample", "path": "app/a.py", "start": {"line": 7}}]}
        result, summary = self.run_scan(self.report(), event="pull_request", added=added)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning file=app/a.py,line=7::Semgrep, new in this pull request: sample", result.stdout)
        self.assertIn("1 findings (informational)", summary)
        self.assertIn("Added by this pull request: 1", summary)
        full, comparison = self.scans
        self.assertNotIn("--baseline-commit", full)
        self.assertIn(f"--baseline-commit {self.base} ", comparison)

    def test_a_comparison_that_did_not_happen_fails_and_a_push_makes_none(self):
        self.assertNotEqual(self.run_scan(self.report(), event="pull_request")[0].returncode, 0)
        result, summary = self.run_scan(self.report())
        self.assertEqual((result.returncode, len(self.scans)), (0, 1))
        self.assertNotIn("Added by", summary)
