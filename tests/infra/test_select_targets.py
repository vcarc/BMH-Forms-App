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

    def run_script(self, event, requested="", action="", ref="refs/heads/main", summary=None):
        env = {key: value for key, value in os.environ.items() if key != "GITHUB_STEP_SUMMARY"}
        if summary is not None:
            env["GITHUB_STEP_SUMMARY"] = str(summary)
        result = subprocess.run(["bash", str(ROOT / "scripts/ci/select_targets.sh")], cwd=self.temp, capture_output=True, text=True,
                                env=dict(env, EVENT_NAME=event, REQUESTED_ENVIRONMENT=requested, ACTION=action, REF=ref,
                                         GITHUB_OUTPUT=str(self.output)))
        return result, dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def select(self, event, requested="", action=BUILD):
        result, outputs = self.run_script(event, requested, action)
        return result, {key: value for key, value in outputs.items() if key != "terraform_action"}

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
        return summary.read_text().splitlines()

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


if __name__ == "__main__":
    unittest.main()
