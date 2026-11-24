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

    def select(self, event, requested=""):
        result = subprocess.run(["bash", str(ROOT / "scripts/ci/select_targets.sh")], cwd=self.temp, capture_output=True, text=True,
                                env=dict(os.environ, EVENT_NAME=event, REQUESTED_ENVIRONMENT=requested, GITHUB_OUTPUT=str(self.output)))
        return result, dict(line.split("=", 1) for line in self.output.read_text().split())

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
        self.environment("prod", WITHOUT_DNS)
        self.assertEqual(self.select("push")[1], {"staging": "true", "prod": "false"})
        self.assertEqual(self.select("pull_request")[1], {"staging": "true", "prod": "true"})
        self.output.write_text("")
        self.assertEqual(self.select("workflow_dispatch", "prod")[1], {"staging": "false", "prod": "true"})

    def test_prod_with_dns_record_is_deployed_on_push(self):
        self.environment("staging", WITH_DNS)
        self.environment("prod", WITH_DNS)
        self.assertEqual(self.select("push")[1], {"staging": "true", "prod": "true"})

    def test_dispatch_selects_only_the_requested_environment(self):
        self.environment("staging", WITH_DNS)
        self.environment("prod", WITH_DNS)
        self.assertEqual(self.select("workflow_dispatch", "staging")[1], {"staging": "true", "prod": "false"})

    def test_dispatch_of_an_unknown_environment_fails(self):
        self.environment("staging", WITH_DNS)
        result, _ = self.select("workflow_dispatch", "qa")
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
