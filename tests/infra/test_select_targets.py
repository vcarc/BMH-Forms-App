"""scripts/ci/select_targets.sh on fixture tfvars files in a temporary copy of the layout; no AWS or network.

Run from the repo root with `python -m unittest discover -s tests/infra -t .`.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
WITH_DNS = {"dns_record": {"zone_id": "Z1", "name": "forms.example.test"}}
WITHOUT_DNS = {"dns_record": None}
SYNTHETIC = {**WITH_DNS, "synthetic_data": True}
BUILD, EXISTING = "Build & Deploy", "Deploy Existing Image"


class TestSelectTargets(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="select-targets-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.output = self.temp / "output"
        self.output.touch()

    def environment(self, name, values):
        path = self.temp / "infra/environments" / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "terraform.tfvars.json").write_text(json.dumps(values))

    def run_script(self, event, requested="", action="", ref="refs/heads/main", summary=None, **extra):
        env = {key: value for key, value in os.environ.items() if key != "GITHUB_STEP_SUMMARY"}
        if summary is not None:
            env["GITHUB_STEP_SUMMARY"] = str(summary)
        result = subprocess.run(["bash", str(ROOT / "scripts/ci/select_targets.sh")], cwd=self.temp, capture_output=True, text=True,
                                env=dict(env, EVENT_NAME=event, REQUESTED_ENVIRONMENT=requested, ACTION=action, REF=ref,
                                         GITHUB_OUTPUT=str(self.output), **extra))
        return result, dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def select(self, event, requested="", action=BUILD):
        result, outputs = self.run_script(event, requested, action)
        return result, {key: value for key, value in outputs.items() if key not in ("terraform_action", "rehearsal_required")}

    def terraform_action(self, event, requested="", action="", ref="refs/heads/main"):
        result, outputs = self.run_script(event, requested, action, ref)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("terraform_action", outputs)
        return outputs["terraform_action"]

    def test_without_a_prod_tfvars_only_staging_is_selected_and_a_prod_dispatch_fails(self):
        self.environment("staging", WITH_DNS)
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                result, selected = self.select(event)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(selected, {"staging": "true", "prod": "false"})
        self.output.write_text("")
        refused, selected = self.select("workflow_dispatch", "prod")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("does not exist", refused.stdout)
        self.assertEqual(selected, {})

    def test_prod_without_dns_record_is_not_deployed_on_push_but_is_on_dispatch(self):
        self.environment("staging", WITH_DNS)
        self.environment("prod", {**WITHOUT_DNS, "synthetic_data": True})
        self.assertEqual(self.select("push")[1], {"staging": "true", "prod": "false"})
        self.assertEqual(self.select("pull_request")[1], {"staging": "true", "prod": "true"})
        self.output.write_text("")
        self.assertEqual(self.select("workflow_dispatch", "prod")[1], {"staging": "false", "prod": "true"})

    def test_prod_with_dns_record_is_deployed_on_push(self):
        self.environment("staging", WITH_DNS)
        self.environment("prod", WITH_DNS)
        self.assertEqual(self.select("push")[1], {"staging": "true", "prod": "true"})

    def test_dispatch_selects_only_the_requested_environment(self):
        self.environment("staging", SYNTHETIC)
        self.environment("prod", WITH_DNS)
        self.assertEqual(self.select("workflow_dispatch", "staging")[1], {"staging": "true", "prod": "false"})

    def test_dispatch_of_an_unknown_environment_fails(self):
        self.environment("staging", SYNTHETIC)
        result, _ = self.select("workflow_dispatch", "qa")
        self.assertNotEqual(result.returncode, 0)

    def test_terraform_action_is_decided_from_event_action_and_ref(self):
        self.environment("staging", SYNTHETIC)
        cases = [
            ("push on main applies", ("push",), "Apply"),
            ("pull request plans", ("pull_request",), "Plan"),
            ("pull request plans even when the ref is main", ("pull_request", "", "", "refs/heads/main"), "Plan"),
            ("manual Build & Deploy on main applies", ("workflow_dispatch", "staging", "Build & Deploy"), "Apply"),
            ("manual Deploy Existing Image skips Terraform", ("workflow_dispatch", "staging", "Deploy Existing Image"), ""),
            ("a pull request from another ref plans", ("pull_request", "", "", "refs/pull/7/merge"), "Plan"),
        ]
        for name, arguments, expected in cases:
            with self.subTest(name):
                self.output.write_text("")
                self.assertEqual(self.terraform_action(*arguments), expected)

    def test_missing_action_counts_as_empty_and_missing_ref_is_not_main(self):
        self.environment("staging", WITH_DNS)
        env = {key: value for key, value in os.environ.items() if key not in ("ACTION", "REF")}
        run = lambda **extra: subprocess.run(["bash", str(ROOT / "scripts/ci/select_targets.sh")], cwd=self.temp, capture_output=True, text=True,
                                             env=dict(env, EVENT_NAME="push", REQUESTED_ENVIRONMENT="", GITHUB_OUTPUT=str(self.output), **extra))
        result = run(REF="refs/heads/main")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("terraform_action=Apply\n", self.output.read_text())
        self.assertNotEqual(run().returncode, 0)

    def test_a_non_synthetic_environment_is_deployed_by_hand_only_from_an_existing_image(self):
        self.environment("staging", SYNTHETIC)
        self.environment("prod", WITH_DNS)
        refused, outputs = self.run_script("workflow_dispatch", "prod", BUILD)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("Deploy Existing Image", refused.stdout)
        self.assertEqual(outputs, {})
        self.assertEqual(self.select("workflow_dispatch", "prod", EXISTING)[1], {"staging": "false", "prod": "true"})
        self.output.write_text("")
        self.assertEqual(self.select("workflow_dispatch", "staging", BUILD)[1], {"staging": "true", "prod": "false"})
        self.output.write_text("")
        self.assertEqual(self.select("push")[1], {"staging": "true", "prod": "true"})

    def test_the_manual_rule_follows_the_synthetic_data_value_not_the_environment_name(self):
        for values in (WITH_DNS, {**WITH_DNS, "synthetic_data": False}):
            with self.subTest(values=values):
                self.environment("staging", values)
                self.output.write_text("")
                self.assertNotEqual(self.run_script("workflow_dispatch", "staging", BUILD)[0].returncode, 0)
                self.output.write_text("")
                self.assertEqual(self.select("workflow_dispatch", "staging", EXISTING)[1], {"staging": "true", "prod": "false"})
        self.environment("prod", SYNTHETIC)
        self.output.write_text("")
        self.assertEqual(self.select("workflow_dispatch", "prod", BUILD)[1], {"staging": "false", "prod": "true"})

    def test_only_main_publishes_or_deploys_but_a_pull_request_runs_from_any_ref(self):
        self.environment("staging", SYNTHETIC)
        for event, requested, action in (("push", "", ""), ("workflow_dispatch", "staging", BUILD), ("workflow_dispatch", "staging", EXISTING)):
            with self.subTest(event=event, action=action):
                self.output.write_text("")
                result, outputs = self.run_script(event, requested, action, "refs/heads/feature")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("CD only publishes and deploys from main.", result.stdout)
                self.assertEqual(outputs, {})
        self.assertEqual(self.terraform_action("pull_request", ref="refs/pull/7/merge"), "Plan")

    def summary_of(self, event, requested="", action=""):
        summary = self.temp / "summary"
        summary.write_text("")
        result, _ = self.run_script(event, requested, action, summary=summary)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line for line in summary.read_text().splitlines() if line.startswith("- **")]  # the rehearsal line is tested in TestRehearsalRequired

    def test_the_summary_says_why_each_environment_is_or_is_not_in_scope(self):
        self.environment("staging", SYNTHETIC)
        self.environment("prod", WITHOUT_DNS)
        self.assertEqual(self.summary_of("push"), [
            "- **staging** is in scope: its terraform.tfvars.json sets dns_record, so it owns its domain.",
            "- **prod** is not in scope: it has no terraform.tfvars.json or it does not set dns_record."])
        self.output.write_text("")
        self.assertEqual(self.summary_of("pull_request"), [
            "- **staging** is in scope: its terraform.tfvars.json exists, so its plan is shown.",
            "- **prod** is in scope: its terraform.tfvars.json exists, so its plan is shown."])
        self.output.write_text("")
        self.assertEqual(self.summary_of("workflow_dispatch", "staging", BUILD), [
            "- **staging** is in scope: it was chosen for this manual run.",
            "- **prod** is not in scope: it was not chosen for this manual run."])

    def test_a_pull_request_summary_names_a_missing_tfvars_file(self):
        self.environment("staging", SYNTHETIC)
        self.assertEqual(self.summary_of("pull_request")[1], "- **prod** is not in scope: it has no terraform.tfvars.json.")

    def test_no_summary_is_written_when_the_summary_variable_is_unset(self):
        self.environment("staging", SYNTHETIC)
        result, _ = self.run_script("push")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestRehearsalRequired(unittest.TestCase):
    """rehearsal_required: prod's baseline is the tag deployed/prod; a risky change since it must be deployed to staging before prod follows."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="rehearsal-")
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.output = self.repo / "output.txt"
        self.summary = self.repo / "summary.txt"
        for name, values in (("staging", SYNTHETIC), ("prod", WITH_DNS)):
            path = self.repo / "infra/environments" / name
            path.mkdir(parents=True)
            (path / "terraform.tfvars.json").write_text(json.dumps(values))
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.test")
        self.git("config", "user.name", "t")
        self.base = self.commit({"app/__init__.py": "0"})

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.repo, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, files):
        for name, text in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def tag(self, environment, revision):
        self.git("tag", "-f", f"deployed/{environment}", revision)

    def run_script(self, event="push", sha=None, requested="", action=""):
        self.output.write_text("")
        self.summary.write_text("")
        env = {key: value for key, value in os.environ.items() if key != "SHA"}
        result = subprocess.run(["bash", str(ROOT / "scripts/ci/select_targets.sh")], cwd=self.repo, capture_output=True, text=True,
                                env=dict(env, EVENT_NAME=event, REQUESTED_ENVIRONMENT=requested, ACTION=action, REF="refs/heads/main",
                                         SHA=sha or self.git("rev-parse", "HEAD"), GITHUB_OUTPUT=str(self.output), GITHUB_STEP_SUMMARY=str(self.summary)))
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def required(self, **arguments):
        return self.run_script(**arguments)["rehearsal_required"]

    def test_a_code_only_change_since_the_tag_needs_no_rehearsal(self):
        self.tag("prod", self.base)
        self.commit({"app/views.py": "1", "tests/test_x.py": "1", "docs/a.md": "1", "infrastructure.txt": "1", "scripts/other.sh": "1", "deployment/x": "1"})
        outputs = self.run_script()
        self.assertEqual(outputs["rehearsal_required"], "false")
        self.assertEqual(outputs["staging"], "true")  # the existing outputs are unchanged
        self.assertIn(f"- Staging does not have to deploy before prod: prod last released {self.base[:7]} and no risky file changed since.", self.summary.read_text())

    def test_a_change_under_each_risky_path_needs_a_rehearsal(self):
        paths = ("infra/modules/environment/main.tf", "infra/ansible/site.yml", "nginx/nginx.conf", "deploy/bmh.service", "docker-compose.prod.yml",
                 "scripts/deploy.sh", "scripts/backup.sh", "scripts/server-maintenance.sh", "scripts/restore.sh", "scripts/ci/roll_back.sh",
                 "scripts/ci/read_host_outputs.sh", "scripts/ci/open_ssh_ports.sh", ".github/workflows/release-environment.yml",
                 ".github/workflows/infra.yml", ".github/actions/ssh-access/action.yml", ".github/actions/ssh-close/action.yml", "versions.env",
                 "migrations/versions/001.py")
        for path in paths:
            with self.subTest(path):
                self.tag("prod", self.git("rev-parse", "HEAD"))
                self.commit({"app/views.py": path, path: path})
                self.assertEqual(self.required(), "true")
                self.assertIn("- Staging must deploy before prod: prod last released", self.summary.read_text())
                self.assertIn(f"{path} changed since", self.summary.read_text())

    def test_a_rename_out_of_a_risky_path_needs_a_rehearsal(self):
        self.commit({"nginx/nginx.conf": "server { listen 80; }\n" * 20})
        self.tag("prod", self.git("rev-parse", "HEAD"))
        (self.repo / "app").mkdir(exist_ok=True)
        self.git("mv", "nginx/nginx.conf", "app/nginx.conf")
        self.git("commit", "-q", "-m", "move")
        self.assertEqual(self.required(), "true")
        self.assertIn("nginx/nginx.conf changed since", self.summary.read_text())

    def test_a_risky_change_that_was_never_deployed_holds_prod_after_a_later_code_only_push(self):
        self.tag("prod", self.base)
        risky = self.commit({"nginx/nginx.conf": "1"})  # pushed while staging was off: prod was held and the tag stayed
        later = self.commit({"app/views.py": "1"})  # a harmless push after it
        self.assertEqual(self.required(sha=later), "true")
        # Once prod has really released the risky commit or a later one, the baseline moves and the hold ends.
        for revision in (risky, later):
            with self.subTest(tag=revision[:7]):
                self.tag("prod", revision)
                self.assertEqual(self.required(sha=later), "false")

    def test_no_recorded_release_counts_as_risky(self):
        self.assertEqual(self.required(), "true")
        self.assertIn("no release recorded for prod", self.summary.read_text())

    def test_a_rerun_of_an_older_revision_does_not_release_prod_over_a_newer_one(self):
        older = self.commit({"app/views.py": "1"})
        newer = self.commit({"app/views.py": "2"})
        self.tag("prod", newer)
        outputs = self.run_script(sha=older)
        self.assertEqual((outputs["staging"], outputs["prod"]), ("true", "false"))
        self.assertIn(f"**prod** was not released: a newer revision ({newer[:7]}) is already released, so nothing was changed", self.summary.read_text())
        self.assertNotIn("prod** is in scope", self.summary.read_text())

    def test_the_same_revision_or_a_descendant_of_the_tag_is_still_released(self):
        released = self.commit({"app/views.py": "1"})
        self.tag("prod", released)
        child = self.commit({"app/views.py": "2"})
        for sha in (released, child):
            with self.subTest(sha=sha[:7]):
                self.assertEqual(self.run_script(sha=sha)["prod"], "true")
                self.assertNotIn("newer revision", self.summary.read_text())

    def test_without_a_tag_prod_is_still_selected_and_needs_a_rehearsal(self):
        outputs = self.run_script()
        self.assertEqual((outputs["prod"], outputs["rehearsal_required"]), ("true", "true"))

    def test_the_downgrade_guard_ignores_an_environment_that_holds_synthetic_data_only(self):
        older = self.commit({"app/views.py": "1"})
        self.tag("staging", self.commit({"app/views.py": "2"}))
        self.tag("prod", older)
        self.assertEqual(self.run_script(sha=older)["staging"], "true")

    def test_a_tag_that_is_not_a_commit_of_this_checkout_counts_as_risky(self):
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.repo, input="not a commit", capture_output=True, text=True,
                              check=True).stdout.strip()
        tag_file = self.repo / ".git/refs/tags/deployed/prod"
        tag_file.parent.mkdir(parents=True, exist_ok=True)
        for target in (blob, "1" * 40):  # an object that is not a commit, an object this checkout does not have
            with self.subTest(target=target[:7]):
                tag_file.write_text(target + "\n")
                self.assertEqual(self.required(), "true")

    def test_a_failing_diff_counts_as_risky(self):
        self.tag("prod", self.base)
        self.assertEqual(self.required(sha="2" * 40), "true")

    def test_an_environment_that_holds_synthetic_data_only_is_not_counted(self):
        prod_values = self.repo / "infra/environments/prod/terraform.tfvars.json"
        prod_values.write_text(json.dumps(SYNTHETIC))
        self.commit({"app/views.py": "1"})
        self.assertEqual(self.required(), "false")  # prod is synthetic here and staging is too: no tag is needed
        self.assertIn("no environment that may hold real data is selected", self.summary.read_text())

    def test_a_non_synthetic_environment_that_is_not_selected_is_not_counted(self):
        (self.repo / "infra/environments/prod/terraform.tfvars.json").write_text(json.dumps({"dns_record": None}))
        self.commit({"app/views.py": "1"})
        self.assertEqual(self.required(), "false")

    def test_pull_requests_and_manual_runs_never_need_a_rehearsal(self):
        self.commit({"infra/x.tf": "1"})
        for event, requested, action in (("pull_request", "", ""), ("workflow_dispatch", "staging", "Deploy Existing Image")):
            with self.subTest(event=event):
                self.assertEqual(self.required(event=event, requested=requested, action=action), "false")
                self.assertIn("- Staging does not have to deploy before prod: this is not a push", self.summary.read_text())


if __name__ == "__main__":
    unittest.main()
