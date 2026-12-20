"""Run the shell of the deploy-environment.yml deploy job's steps (Require main, Write the release settings) on fixtures; no AWS or network.

Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
APP_DIGEST, NGINX_DIGEST = "sha256:" + "1" * 64, "sha256:" + "2" * 64


def deploy_step(name):
    workflow = yaml.safe_load((ROOT / ".github/workflows/deploy-environment.yml").read_text())
    return next(step for step in workflow["jobs"]["deploy"]["steps"] if step.get("name") == name)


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

    def test_release_settings_add_the_commit_and_digests_to_the_host_configuration(self):
        host = {"bmh_environment": "staging", "bmh_domain": "staging.example.test"}
        result = self.run_step("Write the release settings", HOST_CONFIGURATION=json.dumps(host), AWS_ACCOUNT_ID="123456789012", AWS_REGION="eu-west-1",
                               REVISION=self.main,
                               IMAGE=f"ghcr.io/owner/repo@{APP_DIGEST}", NGINX_IMAGE=f"ghcr.io/owner/repo-nginx@{NGINX_DIGEST}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.temp / "release.json").read_text()), {
            **host, "bmh_account_id": "123456789012", "bmh_commit": self.main,
            "bmh_image": f"ghcr.io/owner/repo@{APP_DIGEST}", "bmh_nginx_image": f"ghcr.io/owner/repo-nginx@{NGINX_DIGEST}",
            "bmh_allow_planned_downtime": False})
        # Planned downtime is allowed only when the checkbox value is exactly true.
        for value, expected in [("true", True), ("false", False), ("", False)]:
            self.run_step("Write the release settings", HOST_CONFIGURATION=json.dumps(host), AWS_ACCOUNT_ID="123456789012", REVISION=self.main,
                          IMAGE="i", NGINX_IMAGE="n", ALLOW_PLANNED_DOWNTIME=value)
            self.assertIs(json.loads((self.temp / "release.json").read_text())["bmh_allow_planned_downtime"], expected, value)

    def test_diagnostics_are_read_only_and_copy_application_logs_for_staging_only(self):
        # Comments explain what the script avoids, so only its commands are checked.
        script = "\n".join(line for line in (ROOT / "scripts/ci/server_diagnostics.sh").read_text().splitlines() if not line.lstrip().startswith("#"))
        for forbidden in ("inspect", ".deploy/environment", "printenv", "compose", ".env", "credentials", "GHCR"):
            self.assertNotIn(forbidden, script)
        self.assertIn("/run/lock/bmh-forms-app.lock", script)
        self.assertIn("fuser", script)
        remote = script.split("<<'REMOTE'")[1]
        before_logs, logs = remote.split('if [ "$1" = true ]; then')
        self.assertNotIn("docker logs", before_logs)
        self.assertNotIn("last-failed-deploy.log", before_logs)
        self.assertIn("docker logs", logs)
        step = deploy_step("Collect server diagnostics")
        self.assertIs(step["continue-on-error"], True)
        self.assertNotIn("env", step)

    def diagnostics_flag(self, environment):
        # Runs the script with a fake ssh that records the argument the remote part receives.
        with tempfile.TemporaryDirectory(prefix="diagnostics-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            ssh = temp / "bin/ssh"
            ssh.write_text('#!/usr/bin/env bash\nshift 6; echo "$1" > "$TEMP_LOG"; cat > /dev/null\n')
            ssh.chmod(0o755)
            (temp / "config").write_text("")
            env = dict(os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", ENVIRONMENT=environment, RUNNER_TEMP=str(temp),
                       BMH_SSH_CONFIG=str(temp / "config"), TEMP_LOG=str(temp / "log"))
            result = subprocess.run(["bash", str(ROOT / "scripts/ci/server_diagnostics.sh")], capture_output=True, text=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            return (temp / "log").read_text().strip()

    def test_application_logs_are_printed_for_staging_only_because_prod_holds_real_patient_data(self):
        self.assertEqual(self.diagnostics_flag("staging"), "true")
        self.assertEqual(self.diagnostics_flag("prod"), "false")
        self.assertEqual(self.diagnostics_flag(""), "false")
        self.assertEqual(self.diagnostics_flag("qa"), "false")


def action_script(action, name):
    data = yaml.safe_load((ROOT / f".github/actions/{action}/action.yml").read_text())
    return next(step for step in data["runs"]["steps"] if step.get("name") == name)["run"]


STUBS = {
    "aws": 'echo "aws $*" >> "$STUB_LOG"; case "$*" in *"open-instance-public-ports"*"fromPort=$STUB_FAIL_PORT,"*) exit 1;; '
           '*get-instance-access-details*) cat "$STUB_DETAILS";; *get-instance-port-states*) cat "$STUB_PORTS";; esac',
    "curl": 'printf "%s" "$STUB_IP"',
    "ssh": 'echo "ssh $*" >> "$STUB_LOG"',
    "date": 'if [ "$1" = "-d" ]; then echo "$STUB_EXPIRES"; else echo 1000; fi',
}
SECRET = "SECRET-KEY-MATERIAL"


class TestSshSteps(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="ssh-steps-")
        self.addCleanup(self.directory.cleanup)
        self.temp = Path(self.directory.name)
        (self.temp / "bin").mkdir()
        for name, body in STUBS.items():
            path = self.temp / "bin" / name
            path.write_text("#!/bin/bash\n" + body + "\n")
            path.chmod(0o755)
        (self.temp / "ssh").mkdir()
        (self.temp / "ssh/identity").write_text(SECRET)
        self.log, self.env_file = self.temp / "log", self.temp / "env"
        (self.temp / "ports").write_text(json.dumps({"portStates": [{"fromPort": 22, "toPort": 22, "protocol": "tcp", "state": "open", "cidrs": ["10.0.0.0/8"]}]}))
        self.log.touch()
        self.env_file.touch()

    def run_script(self, script, expires=None, **env):
        details = {"privateKey": SECRET, "certKey": SECRET, "username": "u", "ipAddress": "1.2.3.4", "hostKeys": [{"algorithm": "a", "publicKey": "k"}],
                   "expiresAt": 5000 if expires is None else expires}
        if expires == "absent":
            del details["expiresAt"]
        (self.temp / "details").write_text(json.dumps(details))
        base = dict(os.environ, PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(self.temp), GITHUB_ENV=str(self.env_file),
                    GITHUB_OUTPUT=str(self.temp / "out"), STUB_LOG=str(self.log), STUB_DETAILS=str(self.temp / "details"), STUB_PORTS=str(self.temp / "ports"),
                    STUB_IP="9.9.9.9", INSTANCE="i", REGION="r", PORTS="22 443", ENVIRONMENT="staging", GITHUB_WORKSPACE=str(self.temp))
        return subprocess.run(["bash", "-eo", "pipefail", "-c", script], env=dict(base, **env), capture_output=True, text=True)

    def open_ports(self, **env):
        base = dict(os.environ, PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}", GITHUB_ENV=str(self.env_file), STUB_LOG=str(self.log),
                    STUB_PORTS=str(self.temp / "ports"), STUB_IP="9.9.9.9", INSTANCE="i", REGION="r", PORTS="22 443")
        return subprocess.run(["bash", str(ROOT / "scripts/ci/open_ssh_ports.sh")], capture_output=True, text=True, env=dict(base, **env))

    def test_a_missing_or_garbage_runner_address_opens_nothing(self):
        for ip in ("", "<html>oops</html>"):
            with self.subTest(ip=ip):
                self.assertNotEqual(self.open_ports(STUB_IP=ip).returncode, 0)
                self.assertNotIn("open-instance-public-ports", self.log.read_text())
                self.assertEqual(self.env_file.read_text(), "")

    def test_a_failed_second_open_records_and_closes_only_the_first_port(self):
        self.assertNotEqual(self.open_ports(STUB_FAIL_PORT="443").returncode, 0)
        recorded = dict(line.split("=", 1) for line in self.env_file.read_text().split())
        self.assertEqual(recorded["BMH_SSH_PORTS"], "22")
        self.log.write_text("")
        closed = self.run_script(action_script("ssh-close", "Close the ports for this runner"), **{k: v for k, v in recorded.items()})
        self.assertEqual(closed.returncode, 0, closed.stderr)
        calls = self.log.read_text()
        self.assertEqual(calls.count("close-instance-public-ports"), 1)
        self.assertIn("fromPort=22,", calls)
        self.assertFalse((self.temp / "ssh").exists())

    def test_a_port_already_open_to_everyone_is_neither_opened_nor_recorded_so_it_is_never_closed(self):
        everyone = {"fromPort": 443, "toPort": 443, "protocol": "tcp", "state": "open", "cidrs": ["0.0.0.0/0"], "ipv6Cidrs": ["::/0"]}
        (self.temp / "ports").write_text(json.dumps({"portStates": [everyone]}))
        result = self.open_ports()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text()
        self.assertEqual(calls.count("open-instance-public-ports"), 1)
        self.assertIn("fromPort=22,", calls)
        self.assertNotIn("fromPort=443,", calls)
        recorded = dict(line.split("=", 1) for line in self.env_file.read_text().split())
        self.assertEqual(recorded["BMH_SSH_PORTS"], "22")

    def test_ports_open_to_everyone_on_a_different_port_or_protocol_do_not_count(self):
        (self.temp / "ports").write_text(json.dumps({"portStates": [
            {"fromPort": 80, "toPort": 80, "protocol": "tcp", "cidrs": ["0.0.0.0/0"]},
            {"fromPort": 443, "toPort": 443, "protocol": "udp", "cidrs": ["0.0.0.0/0"]}]}))
        self.assertEqual(self.open_ports().returncode, 0)
        self.assertEqual(self.log.read_text().count("open-instance-public-ports"), 2)

    def test_close_with_nothing_opened_is_a_no_op_that_removes_the_key_directory(self):
        result = self.run_script(action_script("ssh-close", "Close the ports for this runner"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "")
        self.assertFalse((self.temp / "ssh").exists())

    def test_key_material_never_reaches_the_output(self):
        script = action_script("ssh-access", "Get the temporary certificate and host keys")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        bad = self.run_script(script, expires=1100)
        self.assertNotIn(SECRET, result.stdout + result.stderr + bad.stdout + bad.stderr)

    def test_a_certificate_that_expires_within_five_minutes_is_refused(self):
        script = action_script("ssh-access", "Get the temporary certificate and host keys")
        self.assertNotEqual(self.run_script(script, expires=1299).returncode, 0)
        self.assertEqual(self.run_script(script, expires=1301).returncode, 0)
        late = self.run_script(script, expires="2026-01-01T00:00:00+00:00", STUB_EXPIRES="1100")
        self.assertIn("expires too soon", late.stdout)

    def test_an_incomplete_response_names_the_missing_field_but_never_a_value(self):
        script = action_script("ssh-access", "Get the temporary certificate and host keys")
        (self.temp / "details").write_text(json.dumps({"privateKey": SECRET, "certKey": SECRET, "ipAddress": "1.2.3.4", "hostKeys": [{"algorithm": "a", "publicKey": "k"}]}))
        result = subprocess.run(["bash", "-eo", "pipefail", "-c", script], capture_output=True, text=True, env=dict(
            os.environ, PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(self.temp), GITHUB_ENV=str(self.env_file),
            GITHUB_OUTPUT=str(self.temp / "out"), STUB_LOG=str(self.log), STUB_DETAILS=str(self.temp / "details"),
            INSTANCE="i", REGION="r", ENVIRONMENT="staging"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing: username", result.stdout + result.stderr)
        self.assertNotIn(SECRET, result.stdout + result.stderr)

    def test_a_response_without_expires_at_is_accepted(self):
        # Lightsail marks expiresAt optional; OpenSSH then enforces the certificate's own validity.
        script = action_script("ssh-access", "Get the temporary certificate and host keys")
        self.assertEqual(self.run_script(script, expires="absent").returncode, 0)


class TestHostJobOutput(unittest.TestCase):
    def test_the_configuration_output_has_no_account_id_but_the_release_still_gets_the_bucket(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/deploy-environment.yml").read_text())
        host_step = next(step for step in workflow["jobs"]["host"]["steps"] if step.get("name") == "Read the server and settings from remote state")
        with tempfile.TemporaryDirectory(prefix="host-job-") as directory:
            temp = Path(directory)
            (temp / "bin").mkdir()
            outputs = {"instance_name": {"value": "i"}, "domain": {"value": "s.example.test."},
                       "host_configuration": {"value": {"bmh_environment": "staging", "bmh_region": "eu-west-1",
                                                    "bmh_address": "203.0.113.20", "bmh_dns_managed": True}}}
            (temp / "fixture.json").write_text(json.dumps(outputs))
            terraform = temp / "bin/terraform"
            terraform.write_text(f"#!/bin/bash\ncat {temp / 'fixture.json'}\n")
            terraform.chmod(0o755)
            (temp / "out").touch()
            env = dict(os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(temp / "out"),
                       GITHUB_ENV=str(temp / "genv"), TF_ROOT="infra/environments/staging", ENVIRONMENT="staging", AWS_ACCOUNT_ID="123456789012", AWS_REGION="eu-west-1")
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", host_step["run"]], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            configuration = next(line for line in (temp / "out").read_text().splitlines() if line.startswith("configuration="))
            self.assertNotRegex(configuration, r"\d{12}")
            self.assertEqual(json.loads(configuration.split("=", 1)[1])["bmh_domain"], "s.example.test")
            release = subprocess.run(["bash", "-eo", "pipefail", "-c", deploy_step("Write the release settings")["run"]], capture_output=True, text=True,
                                     env=dict(env, HOST_CONFIGURATION=configuration.split("=", 1)[1], REVISION="a" * 40, IMAGE="i", NGINX_IMAGE="n"))
            self.assertEqual(release.returncode, 0, release.stderr)
            self.assertEqual(json.loads((temp / "release.json").read_text())["bmh_account_id"], "123456789012")


if __name__ == "__main__":
    unittest.main()
