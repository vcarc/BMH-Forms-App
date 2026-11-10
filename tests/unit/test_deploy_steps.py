"""Run the shell of the CD deploy job's steps (Require main, Write the release settings) on fixtures; no AWS or network."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass
try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[2]
APP_DIGEST, NGINX_DIGEST = "sha256:" + "1" * 64, "sha256:" + "2" * 64


def deploy_step(name):
    workflow = yaml.safe_load((ROOT / ".github/workflows/cd.yml").read_text())
    return next(step for step in workflow["jobs"]["deploy"]["steps"] if step.get("name") == name)


@unittest.skipUnless(yaml is not None and shutil.which("jq") and shutil.which("git"), "Requires PyYAML, jq and git")
class TestDeploySteps(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="deploy-steps-")
        self.addCleanup(self.directory.cleanup)
        self.temp = Path(self.directory.name)
        self.repo = self.temp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.main = self.commit("main commit")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "-q", "-b", "feature")
        self.feature = self.commit("feature commit")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        (self.repo / "file").write_text(message)
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def run_step(self, name, **env):
        return subprocess.run(["bash", "-eo", "pipefail", "-c", deploy_step(name)["run"]], cwd=self.repo,
                              env=dict(os.environ, RUNNER_TEMP=str(self.temp), **env), capture_output=True, text=True)

    def test_a_revision_on_main_is_accepted_and_one_off_main_is_refused(self):
        self.assertEqual(self.run_step("Require main", REVISION=self.main).returncode, 0)
        refused = self.run_step("Require main", REVISION=self.feature)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("is not on main. Deploys are only made from main.", refused.stdout)

    def test_a_malformed_or_unknown_revision_is_refused(self):
        for revision in ("", "main", "abc", self.main[:39], "f" * 40):
            with self.subTest(revision=revision):
                self.assertNotEqual(self.run_step("Require main", REVISION=revision).returncode, 0)
        self.assertIn("is not in this checkout", self.run_step("Require main", REVISION="f" * 40).stdout)

    def test_release_settings_add_the_commit_digests_and_mode_to_the_host_configuration(self):
        host = {"bmh_environment": "staging", "bmh_domain": "staging.example.test"}
        result = self.run_step("Write the release settings", HOST_CONFIGURATION=json.dumps(host), AWS_ACCOUNT_ID="123456789012",
                               REVISION=self.main, MIGRATION_MODE="compatible-migrations",
                               IMAGE=f"ghcr.io/owner/repo@{APP_DIGEST}", NGINX_IMAGE=f"ghcr.io/owner/repo-nginx@{NGINX_DIGEST}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.temp / "release.json").read_text()), {
            **host, "bmh_account_id": "123456789012", "bmh_commit": self.main,
            "bmh_image": f"ghcr.io/owner/repo@{APP_DIGEST}", "bmh_nginx_image": f"ghcr.io/owner/repo-nginx@{NGINX_DIGEST}",
            "bmh_migration_mode": "compatible-migrations"})

    def test_diagnostics_are_read_only_and_copy_application_logs_for_staging_only(self):
        script = deploy_step("Collect server diagnostics")["run"]
        for forbidden in ("inspect", ".deploy/environment", "printenv", "compose", ".env", "credentials", "GHCR"):
            self.assertNotIn(forbidden, script)
        remote = script.split("<<'REMOTE'")[1]
        before_staging, staging_only = remote.split('if [ "$1" = staging ]; then')
        self.assertNotIn("docker logs", before_staging)
        self.assertNotIn("last-failed-deploy.log", before_staging)
        self.assertIn("docker logs", staging_only)
        step = deploy_step("Collect server diagnostics")
        self.assertEqual(step["if"], "${{ failure() }}")
        self.assertIs(step["continue-on-error"], True)
        self.assertNotIn("env", step)


if __name__ == "__main__":
    unittest.main()
