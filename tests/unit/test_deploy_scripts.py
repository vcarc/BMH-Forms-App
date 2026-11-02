"""The deploy commands of scripts/ci/host.sh with stubbed git history, docker, ansible and runner access; no AWS or network."""
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
import unittest

try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[2]
APP_DIGEST, NGINX_DIGEST = "sha256:" + "1" * 64, "sha256:" + "2" * 64


@unittest.skipUnless(shutil.which("jq") and shutil.which("git"), "Requires jq and git")
class TestDeployCommands(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="deploy-scripts-")
        self.addCleanup(self.directory.cleanup)
        self.temp = Path(self.directory.name)
        self.repo = self.temp / "repo"
        self.bin = self.temp / "bin"
        self.bin.mkdir()
        self.log = self.temp / "calls.log"
        self.log.touch()
        self.tf_dir = self.temp / "env"
        self.tf_dir.mkdir()
        shutil.copy(ROOT / "infra/environments/staging/terraform.tfvars.json", self.tf_dir)
        self.main = self.commit("main commit", self.repo)
        git = self.git
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        git("checkout", "-q", "-b", "feature")
        self.feature = self.commit("feature commit")
        (self.temp / "configuration.json").write_text(json.dumps({"bmh_environment": "staging", "bmh_domain": "staging.example.test"}))
        self.stub("docker", 'echo "docker $*" >> "$CALLS"\n'
                  'if [ "$1" = login ]; then echo "login $* stdin=$(cat) user=${GHCR_USER-unset}" >> "$CALLS"; fi\n'
                  'if [ "$2" = imagetools ]; then case "$4" in *-nginx:*) echo "$NGINX_DIGEST";; *) [ -z "$MISSING_APP" ] && echo "$APP_DIGEST" || { echo "ERROR: not found" >&2; exit 1; };; esac; fi\n')
        self.stub("ansible-playbook", 'echo "ansible-playbook $*" >> "$CALLS"\n[ -z "$SYNTAX_ERROR" ] || { echo "ERROR! syntax" >&2; exit 4; }\n')
        self.stub("python3", f'exec "{sys.executable}" "$@"\n')
        self.stub("python", 'echo "python $*" >> "$CALLS"\n')
        (self.temp / "infra-configure/bin").mkdir(parents=True)
        stub = self.temp / "infra-configure/bin/python"
        stub.write_text('#!/usr/bin/env bash\necho "gate $*" >> "$CALLS"\n[ -z "$GATE_FAILS" ] || { printf "Parameter Store check failed for staging in sa-east-1; nothing was deployed.\\nMissing (create these):\\n  /bmh/staging/x (String)\\n100%% sure\\n" >&2; exit 1; }\n')
        stub.chmod(0o755)
        (self.temp / "summary.out").touch()
        self.env = dict(
            os.environ, ENVIRONMENT="staging", TF_DIR=str(self.tf_dir), RUNNER_TEMP=str(self.temp), CALLS=str(self.log),
            AWS_ACCOUNT_ID="128902946203", GITHUB_STEP_SUMMARY=str(self.temp / "summary.out"), GITHUB_REPOSITORY="Owner/Repo",
            REVISION=self.main, MIGRATION_MODE="compatible-migrations", HOST_INSTANCE="bmh-staging", HOST_REGION="us-east-1",
            APP_DIGEST=APP_DIGEST, NGINX_DIGEST=NGINX_DIGEST, PATH=f"{self.bin}:{os.environ['PATH']}")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message, init=None):
        if init:
            init.mkdir()
            self.git("init", "-q")
        (self.repo / "file").write_text(message)
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env bash\n" + body)
        path.chmod(0o755)

    def run_script(self, command, cwd=None, **extra):
        return subprocess.run(["bash", str(ROOT / "scripts/ci/host.sh"), command], cwd=cwd or self.repo,
                              env=dict(self.env, **extra), capture_output=True, text=True)

    def calls(self):
        return self.log.read_text().splitlines()

    def test_a_revision_on_main_is_accepted_and_one_off_main_is_refused(self):
        self.assertEqual(self.run_script("require_main_revision").returncode, 0)
        refused = self.run_script("require_main_revision", REVISION=self.feature)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(f"Revision {self.feature} is not on main. Deploys are only made from main.", refused.stderr)

    def test_a_malformed_or_unknown_revision_is_refused(self):
        for revision in ("", "main", "abc", self.main[:39], "f" * 40):
            with self.subTest(revision=revision):
                self.assertNotEqual(self.run_script("require_main_revision", REVISION=revision).returncode, 0)
        self.assertIn("not in this checkout", self.run_script("require_main_revision", REVISION="f" * 40).stderr)

    def test_prepare_release_pins_digests_and_adds_them_to_the_host_configuration(self):
        result = self.run_script("prepare_release", cwd=ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        release = json.loads((self.temp / "release.json").read_text())
        self.assertEqual(release, {
            "bmh_environment": "staging", "bmh_domain": "staging.example.test", "bmh_commit": self.main,
            "bmh_image": f"ghcr.io/owner/repo@{APP_DIGEST}", "bmh_nginx_image": f"ghcr.io/owner/repo-nginx@{NGINX_DIGEST}",
            "bmh_migration_mode": "compatible-migrations"})

    def test_prepare_release_signs_in_with_the_registry_user_and_the_token_only_on_stdin(self):
        result = self.run_script("prepare_release", cwd=ROOT, GHCR_USERNAME="octocat", GHCR_TOKEN="secret-token")
        self.assertEqual(result.returncode, 0, result.stderr)
        login = next(call for call in self.calls() if call.startswith("login "))
        self.assertEqual(login, "login login ghcr.io --username octocat --password-stdin stdin=secret-token user=octocat")
        self.assertNotIn("secret-token", result.stdout + result.stderr)
        self.assertNotIn("octocat", result.stdout + result.stderr)

    def test_prepare_release_with_a_token_but_no_user_name_fails_clearly(self):
        result = self.run_script("prepare_release", cwd=ROOT, GHCR_TOKEN="secret-token", GHCR_USERNAME="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GHCR_USERNAME", result.stderr)
        self.assertNotIn("secret-token", result.stderr)

    def test_the_secrets_gate_needs_the_tools_installed_first(self):
        (self.temp / "infra-configure/bin/python").unlink()
        result = self.run_script("check_secrets")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Run install_tools first.", result.stderr)

    def test_require_active_names_the_workflow_and_the_apply_action(self):
        result = self.run_script("require_active", HOST_ACTIVE="false")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Run Infra - Terraform & Ansible with the action Terraform Apply & Ansible Configure first.", result.stderr)

    def test_prepare_release_refuses_a_bad_migration_mode_or_unpublished_images(self):
        for mode in ("", "full", "maintenance; rm"):
            self.assertIn("MIGRATION_MODE", self.run_script("prepare_release", cwd=ROOT, MIGRATION_MODE=mode).stderr)
        (self.temp / "release.json").unlink(missing_ok=True)
        result = self.run_script("prepare_release", cwd=ROOT, MISSING_APP="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not published", result.stderr)
        self.assertFalse((self.temp / "release.json").exists())

    def test_the_playbook_is_syntax_checked_and_a_broken_one_stops_the_deploy(self):
        self.assertEqual(self.run_script("check_playbook").returncode, 0)
        self.assertIn("ansible-playbook --syntax-check -i infra/ansible/inventory.example.yml infra/ansible/deploy.yml", self.calls())
        self.assertNotEqual(self.run_script("check_playbook", SYNTAX_ERROR="1").returncode, 0)

    def test_deploy_and_acceptance_run_on_the_host_with_https_access(self):
        self.assertEqual(self.run_script("deploy_release").returncode, 0)
        self.assertEqual(self.run_script("check_release").returncode, 0)
        deploy, acceptance = self.calls()
        self.assertIn("--timeout 2700 --https -- ansible-playbook -i infra/ansible/inventory.example.yml infra/ansible/deploy.yml", deploy)
        self.assertIn(f"@{self.temp}/release.json", deploy)
        self.assertIn(f"--timeout 300 --https -- python tests/staging/acceptance.py --url https://staging.example.test --revision {self.main}", acceptance)
        self.assertIn("--instance bmh-staging --region us-east-1", deploy)

    def test_the_secrets_gate_passes_silently_with_the_apply_configuration(self):
        self.assertEqual(self.run_script("check_secrets").returncode, 0)
        self.assertEqual(self.calls(), [
            "gate scripts/setup_credentials.py --check-only --complete --environment staging "
            f"--configuration {self.tf_dir}/terraform.tfvars.json --ssm-region sa-east-1 --account-id 128902946203"])

    def test_a_failed_secrets_gate_shows_one_annotation_and_a_summary_with_everything(self):
        result = self.run_script("check_secrets", GATE_FAILS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error title=staging secrets check failed::Parameter Store check failed for staging in sa-east-1; "
                      "nothing was deployed.%0AMissing (create these):%0A  /bmh/staging/x (String)%0A100%25 sure", result.stdout)
        summary = (self.temp / "summary.out").read_text()
        self.assertIn("### staging secrets check failed", summary)
        self.assertIn("/bmh/staging/x (String)", summary)


if __name__ == "__main__":
    unittest.main()
