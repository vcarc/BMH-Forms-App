"""scripts/ci/require_checks.py is the CI gate: it fails unless every selected job succeeded."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ci/require_checks.py"
CSS = "c" * 64
SPEC = importlib.util.spec_from_file_location("require_checks", SCRIPT)
require_checks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(require_checks)


def results(**changes):
    jobs = {"select": {"result": "success", "outputs": {}},
            "unit": {"result": "success", "outputs": {}},
            "integration": {"result": "success", "outputs": {"css_sha256": CSS}},
            "recovery": {"result": "success", "outputs": {}},
            "visual": {"result": "success", "outputs": {"css_sha256": CSS}},
            "infrastructure": {"result": "success", "outputs": {}}}
    for name, result in changes.items():
        jobs[name]["result"] = result
    return jobs


class TestRequireChecks(unittest.TestCase):
    def test_every_selected_job_must_succeed(self):
        for name in ("select", "unit", "integration", "recovery", "visual", "infrastructure"):
            for status, passes in (("success", True), ("failure", False), ("cancelled", False), ("skipped", False)):
                with self.subTest(job=name, status=status):
                    error = require_checks.problem(results(**{name: status}), True, True)
                    self.assertEqual(error is None, passes, error)

    def test_unselected_groups_may_be_skipped(self):
        skipped_app = results(unit="skipped", integration="skipped", recovery="skipped", visual="skipped")
        self.assertIsNone(require_checks.problem(skipped_app, False, True))
        self.assertIsNone(require_checks.problem(results(infrastructure="skipped"), True, False))
        self.assertIsNotNone(require_checks.problem(skipped_app, True, True))
        self.assertIsNone(require_checks.problem(dict(skipped_app, infrastructure={"result": "skipped"}), False, False))

    def test_screenshot_css_must_match_the_production_image(self):
        jobs = results()
        jobs["visual"]["outputs"]["css_sha256"] = "d" * 64
        self.assertIn("CSS", require_checks.problem(jobs, True, False))
        jobs["visual"]["outputs"]["css_sha256"] = jobs["integration"]["outputs"]["css_sha256"] = "not-a-hash"
        self.assertIn("CSS", require_checks.problem(jobs, True, False))
        jobs["visual"]["outputs"] = jobs["integration"]["outputs"] = {}
        self.assertIn("CSS", require_checks.problem(jobs, True, False))

    def test_command_reads_the_environment_and_exits_nonzero_on_failure(self):
        for jobs, app, infra, passes in ((results(), "true", "true", True),
                                         (results(unit="failure"), "true", "true", False),
                                         (results(unit="failure"), "false", "true", True)):
            with self.subTest(app=app, infra=infra, passes=passes):
                env = dict(os.environ, CHECK_RESULTS=json.dumps(jobs), APP_CHECKS=app, INFRA_CHECKS=infra)
                result = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, passes, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
