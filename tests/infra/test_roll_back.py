"""scripts/ci/roll_back.sh with stub ssh and ansible-playbook commands on PATH; no server, Ansible or network.

Run from the repo root with `python -m unittest discover -s tests/infra -t .`.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "ghcr.io/owner/repo@sha256:" + "1" * 64
NGINX = "ghcr.io/owner/repo-nginx@sha256:" + "2" * 64
STUBS = {
    "ssh": 'echo "ssh $*" >> "$STUB_LOG"; exit "$STUB_MARKER_EXIT"',
    "ansible-playbook": 'echo "ansible-playbook cwd=$PWD config=$ANSIBLE_CONFIG $*" >> "$STUB_LOG"; exit "$STUB_ANSIBLE_EXIT"',
}


class TestRollBack(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="roll-back-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        (self.temp / "bin").mkdir()
        (self.temp / "release").mkdir()
        for name, body in STUBS.items():
            (self.temp / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.temp / "bin" / name).chmod(0o755)
        self.log = self.temp / "log"
        self.log.touch()
        self.record(IMAGE, NGINX)

    def record(self, image, nginx):
        (self.temp / "previous-images.json").write_text(json.dumps({"image": image, "nginx_image": nginx}))

    def roll_back(self, outcome="failure", marker=0, ansible=0):
        return subprocess.run(["bash", str(ROOT / "scripts/ci/roll_back.sh")], capture_output=True, text=True, env=dict(
            os.environ, PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(self.temp), ANSIBLE_CONFIG="/main-checkout/infra/ansible/ansible.cfg",
            BMH_SSH_CONFIG="/ssh/config", DEPLOY_OUTCOME=outcome, STUB_LOG=str(self.log), STUB_MARKER_EXIT=str(marker), STUB_ANSIBLE_EXIT=str(ansible)))

    def calls(self):
        return self.log.read_text()

    def test_a_failed_deploy_without_the_marker_has_nothing_to_roll_back(self):
        result = self.roll_back(outcome="failure", marker=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing to put back", result.stdout)
        self.assertNotIn("ansible-playbook", self.calls())

    def test_a_digest_that_does_not_match_is_refused(self):
        for image, nginx in (("ghcr.io/owner/repo:latest", NGINX), (IMAGE, "docker.io/x@sha256:" + "2" * 64), (IMAGE, "ghcr.io/o/r@sha256:" + "z" * 64), ("null", "null")):
            with self.subTest(image=image, nginx=nginx):
                self.record(image, nginx)
                result = self.roll_back()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("No previous release by digest", result.stdout)
                self.assertNotIn("ansible-playbook", self.calls())

    def test_a_missing_record_of_the_previous_release_is_nothing_to_put_back(self):
        (self.temp / "previous-images.json").unlink()
        result = self.roll_back()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ansible-playbook", self.calls())

    def test_a_rollback_runs_the_revisions_playbook_with_the_previous_images_and_the_main_config(self):
        result = self.roll_back()
        self.assertEqual(result.returncode, 0, result.stderr)
        playbook = [line for line in self.calls().splitlines() if line.startswith("ansible-playbook")]
        self.assertEqual(len(playbook), 1)
        self.assertIn(f"cwd={(self.temp / 'release').resolve()}", playbook[0].replace(str(self.temp), str(self.temp.resolve())))
        self.assertIn("config=/main-checkout/infra/ansible/ansible.cfg", playbook[0])
        self.assertIn("infra/ansible/deploy.yml", playbook[0])
        self.assertIn(f"@{self.temp}/release.json", playbook[0])
        self.assertIn(f"bmh_image={IMAGE} bmh_nginx_image={NGINX}", playbook[0])

    def test_a_failed_rollback_exits_with_an_error_message(self):
        result = self.roll_back(ansible=2)
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::Putting the previous release back failed", result.stdout)

    def test_the_marker_decides_after_a_failed_deploy_but_not_after_a_failed_acceptance_check(self):
        for outcome, marker in (("failure", 0), ("failure", 255), ("success", 1)):   # live; connection error; acceptance failed
            with self.subTest(outcome=outcome, marker=marker):
                self.log.write_text("")
                self.assertEqual(self.roll_back(outcome=outcome, marker=marker).returncode, 0)
                self.assertIn("test -e /opt/bmh-forms-app/.deploy/new-release-live", self.calls())
                self.assertIn("ansible-playbook", self.calls())


if __name__ == "__main__":
    unittest.main()
