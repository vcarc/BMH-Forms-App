"""scripts/ci/roll_back.sh with stub ssh and ansible-playbook commands on PATH; no server or network.

The record it reads is also produced here by the real Ansible tasks of tasks/release.yml (against a stand-in for Docker), so the writer and the reader are
tested together and not each against data made by hand.
Run from the repo root with `python -m tests.infra`.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "ghcr.io/owner/repo@sha256:" + "1" * 64
NGINX = "ghcr.io/owner/repo-nginx@sha256:" + "2" * 64
STUBS = {
    "ssh": 'echo "ssh $*" >> "$STUB_LOG"; exit "$STUB_MARKER_EXIT"',
    "ansible-playbook": 'echo "ansible-playbook cwd=$PWD config=$ANSIBLE_CONFIG $*" >> "$STUB_LOG"; exit "$STUB_ANSIBLE_EXIT"',
}
# A stand-in for the Docker commands of the "Read the images running before this deploy" task: containers come from $FAKE_CONTAINERS (service -> id, image, env);
# one with a "project" belongs to that Compose project and names its service itself.
FAKE_DOCKER = r"""#!/usr/bin/env python3
import json, os, sys
containers = json.loads(os.environ.get('FAKE_CONTAINERS', '{}'))
args = sys.argv[1:]
if args[0] == 'ps':
    label = lambda name: next((a.split(name + '=')[1] for a in args if a.startswith('label=com.docker.compose.' + name + '=')), None)
    for key, container in containers.items():
        if container.get('service', key) == label('service') and label('project') in (None, container.get('project', 'bmh-forms-app')):
            print(container['id'])
elif args[0] == 'inspect':
    container = next(c for c in containers.values() if c['id'] == args[-1])
    if 'Config.Image' in args[2]:
        print(container['image'])
    elif 'Config.Labels' in args[2]:
        print(container.get('labels', {}).get('org.opencontainers.image.revision', ''))
    else:
        print('\n'.join(container['env']))
"""


class RollBackCase(unittest.TestCase):
    """The fixture: a worktree that is a repository with one previous commit, stubs for ssh and ansible-playbook, and a way to write the record."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="roll-back-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        (self.temp / "bin").mkdir()
        # The worktree of the revision being deployed: a repository, because the script checks that the previous revision is a commit of it.
        release = self.temp / "release"
        release.mkdir()
        git = lambda *args: subprocess.run(["git", "-C", str(release), *args], check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        git("-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "--allow-empty", "-m", "previous")
        self.previous = git("rev-parse", "HEAD")
        for name, body in STUBS.items():
            (self.temp / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.temp / "bin" / name).chmod(0o755)
        self.log = self.temp / "log"
        self.log.touch()
        self.record(IMAGE, NGINX, self.previous)

    def record(self, image, nginx, revision="", image_revision=None, nginx_revision=None):
        """The record tasks/release.yml writes. Unless a test says otherwise the OCI labels of both images name the same commit as the release ID."""
        (self.temp / "previous-images.json").write_text(json.dumps({
            "image": image, "nginx_image": nginx, "revision": revision,
            "image_revision": revision if image_revision is None else image_revision,
            "nginx_revision": revision if nginx_revision is None else nginx_revision}))

    def roll_back(self, outcome="failure", marker=0, ansible=0):
        return subprocess.run(["bash", str(ROOT / "scripts/ci/roll_back.sh")], capture_output=True, text=True, env=dict(
            os.environ, PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(self.temp), ANSIBLE_CONFIG="/main-checkout/infra/ansible/ansible.cfg",
            BMH_SSH_CONFIG="/ssh/config", DEPLOY_OUTCOME=outcome, STUB_LOG=str(self.log), STUB_MARKER_EXIT=str(marker), STUB_ANSIBLE_EXIT=str(ansible)))

    def calls(self):
        return self.log.read_text()

    def playbooks(self):
        return [line for line in self.calls().splitlines() if line.startswith("ansible-playbook")]


class TestRollBack(RollBackCase):
    def test_a_failed_deploy_without_the_marker_has_nothing_to_roll_back(self):
        result = self.roll_back(outcome="failure", marker=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing to put back", result.stdout)
        self.assertNotIn("ansible-playbook", self.calls())

    def test_a_previous_release_that_was_not_recorded_by_digest_is_refused_not_guessed(self):
        for image, nginx in (("ghcr.io/owner/repo:latest", NGINX), (IMAGE, "docker.io/x@sha256:" + "2" * 64), (IMAGE, "ghcr.io/o/r@sha256:" + "z" * 64), ("null", "null"), (IMAGE, "")):
            with self.subTest(image=image, nginx=nginx):
                self.record(image, nginx, self.previous)
                result = self.roll_back()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("not recorded by image digest", result.stdout)
                self.assertEqual(self.playbooks(), [])

    def test_a_missing_record_of_the_previous_release_is_nothing_to_put_back(self):
        (self.temp / "previous-images.json").unlink()
        result = self.roll_back()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.playbooks(), [])

    def test_no_application_before_the_deploy_means_no_previous_release_to_put_back(self):
        for nginx in ("", NGINX):   # a first deploy; a restore window with the proxy up and the application stopped
            with self.subTest(nginx=nginx):
                self.record("", nginx, "")
                result = self.roll_back()
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn("The application was not running before this deploy", result.stdout)
                self.assertEqual(self.playbooks(), [])

    def test_images_without_a_usable_revision_are_never_put_back_under_the_new_files(self):
        for revision in ("", "abc", "z" * 40, "A" * 40, "0" * 40, "null"):   # none, short, not hex, upper case, not a commit of this checkout, a string
            with self.subTest(revision=revision):
                self.record(IMAGE, NGINX, revision)
                result = self.roll_back()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertRegex(result.stdout, "::error::The previous (images carry no release revision|release \\(0+\\) is not in this checkout)")
                self.assertEqual(self.playbooks(), [])

    def test_images_that_do_not_both_say_which_commit_they_were_built_from_are_refused(self):
        for image_revision, nginx_revision in (("", self.previous), (self.previous, ""), ("abc", self.previous), (self.previous, "Z" * 40), ("", "")):
            with self.subTest(application=image_revision, nginx=nginx_revision):
                self.record(IMAGE, NGINX, self.previous, image_revision, nginx_revision)
                result = self.roll_back()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("do not both say which commit they were built from", result.stdout)
                self.assertEqual(self.playbooks(), [])

    def test_images_of_different_releases_are_never_put_back_together(self):
        other = "d" * 40
        cases = {"the Nginx image is of another release": (self.previous, other), "the application image is of another release": (other, self.previous),
                 "both images agree with each other but not with the release ID": (other, other)}
        for name, (image_revision, nginx_revision) in cases.items():
            with self.subTest(name):
                self.record(IMAGE, NGINX, self.previous, image_revision, nginx_revision)
                result = self.roll_back()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("belong to different releases", result.stdout)
                self.assertIn(f"Nginx image: {nginx_revision}", result.stdout)
                self.assertEqual(self.playbooks(), [])

    def test_a_rollback_runs_the_revisions_playbook_with_the_previous_images_revision_and_the_main_config(self):
        result = self.roll_back()
        self.assertEqual(result.returncode, 0, result.stderr)
        playbook = self.playbooks()
        self.assertEqual(len(playbook), 1)
        self.assertIn(f"cwd={(self.temp / 'release').resolve()}", playbook[0].replace(str(self.temp), str(self.temp.resolve())))
        self.assertIn("config=/main-checkout/infra/ansible/ansible.cfg", playbook[0])
        self.assertIn("infra/ansible/deploy.yml", playbook[0])
        self.assertIn(f"@{self.temp}/release.json", playbook[0])
        self.assertIn(f"bmh_image={IMAGE} bmh_nginx_image={NGINX}", playbook[0])
        self.assertIn(f"bmh_commit={self.previous}", playbook[0])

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


class TestTheRecordTheDeployWritesIsTheOneRollBackReads(RollBackCase):
    """The "Read the images running before this deploy" and "Record the images running before this deploy" tasks, run by Ansible against what
    the containers report, and the file they leave read by the real script."""

    def produce(self, containers, current=None):
        """Run the two real tasks; return the JSON they wrote. `current` makes a `current` link to a release folder, as a server has."""
        root = self.temp / "server"
        (root / "releases").mkdir(parents=True, exist_ok=True)
        if current:
            (root / "current").symlink_to("releases/" + current)
        # Only the stand-in for Docker goes first on PATH: the stubs of ssh and ansible-playbook for roll_back.sh live in another folder, and the real Ansible runs here.
        (self.temp / "docker-bin").mkdir(exist_ok=True)
        (self.temp / "docker-bin/docker").write_text(FAKE_DOCKER)
        (self.temp / "docker-bin/docker").chmod(0o755)
        tasks = {task["name"]: task for task in yaml.safe_load((ROOT / "infra/ansible/tasks/release.yml").read_text())}
        play = self.temp / "record.yml"
        play.write_text(yaml.safe_dump([dict(name="Record", hosts="localhost", gather_facts=False, vars=dict(bmh_root=str(root)),
                                              tasks=[tasks["Read the images running before this deploy"], tasks["Record the images running before this deploy"]])]))
        env = dict(os.environ, PATH=f"{self.temp / 'docker-bin'}:{os.environ['PATH']}", RUNNER_TEMP=str(self.temp), FAKE_CONTAINERS=json.dumps(containers),
                   ANSIBLE_LOCAL_TEMP=str(self.temp / "local"), ANSIBLE_REMOTE_TEMP=str(self.temp / "remote"), ANSIBLE_NOCOLOR="1")
        (self.temp / "previous-images.json").unlink(missing_ok=True)
        result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads((self.temp / "previous-images.json").read_text())

    def running(self, release_id, web_label=None, nginx_label=None, image=IMAGE, nginx=NGINX):
        """The running containers: the web image's release ID, and the OCI revision label of each image (the commit of the release ID unless given)."""
        label = lambda value: {} if value == "" else {"org.opencontainers.image.revision": value}
        web_label = release_id if web_label is None else web_label
        nginx_label = release_id if nginx_label is None else nginx_label
        return {"web": {"id": "web1", "image": image, "env": ["PATH=/usr/bin", f"STATIC_FILE_VERSION={release_id}", "APP_ENV=production"], "labels": label(web_label)},
                "nginx": {"id": "nginx1", "image": nginx, "env": ["NGINX_VERSION=1"], "labels": label(nginx_label)}}

    def test_a_running_release_is_recorded_with_its_images_and_put_back_with_its_own_files(self):
        record = self.produce(self.running(self.previous), current=self.previous)
        self.assertEqual(record, {"image": IMAGE, "nginx_image": NGINX, "revision": self.previous, "image_revision": self.previous, "nginx_revision": self.previous})
        result = self.roll_back()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"bmh_commit={self.previous} ", self.playbooks()[0] + " ")
        self.assertIn(f"bmh_image={IMAGE} bmh_nginx_image={NGINX}", self.playbooks()[0])

    def test_containers_of_another_compose_project_are_ignored(self):
        other = {f"other-{service}": dict(container, id="other-" + container["id"], project="other", service=service)
                 for service, container in self.running("e" * 40, image="other-app", nginx="other-nginx").items()}
        record = self.produce({**other, **self.running(self.previous)})
        self.assertEqual(record, {"image": IMAGE, "nginx_image": NGINX, "revision": self.previous, "image_revision": self.previous, "nginx_revision": self.previous})
        self.assertEqual(set(self.produce(other).values()), {""})

    def test_the_revision_is_the_one_the_running_images_carry_not_the_one_the_current_link_names(self):
        # A deploy that was cut short after traffic moved can leave `current` on the earlier release while the containers run the new one.
        behind = "e" * 40
        record = self.produce(self.running(self.previous), current=behind)
        self.assertEqual(record["revision"], self.previous)

    def test_a_web_image_of_one_release_with_an_nginx_image_of_another_is_recorded_as_it_runs_and_refused_by_the_rollback(self):
        # A deploy that was cut short (a cancelled or crashed run, with no rollback step) can leave the new web image beside the previous Nginx image.
        other = "d" * 40
        record = self.produce(self.running(self.previous, nginx_label=other), current=self.previous)
        self.assertEqual((record["revision"], record["image_revision"], record["nginx_revision"]), (self.previous, self.previous, other))
        result = self.roll_back()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("belong to different releases", result.stdout)
        self.assertEqual(self.playbooks(), [])

    def test_images_without_a_revision_label_are_recorded_without_one_and_refused_by_the_rollback(self):
        for web_label, nginx_label in (("", None), (None, ""), ("not-a-commit", None)):
            with self.subTest(web=web_label, nginx=nginx_label):
                record = self.produce(self.running(self.previous, web_label=web_label, nginx_label=nginx_label))
                self.assertEqual(record["revision"], self.previous)
                self.assertTrue(record["image_revision"] == "" or record["nginx_revision"] == "")
                result = self.roll_back()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("do not both say which commit they were built from", result.stdout)
                self.assertEqual(self.playbooks(), [])

    def test_a_first_deploy_records_nothing_and_has_nothing_to_roll_back(self):
        record = self.produce({})
        self.assertEqual(record, {"image": "", "nginx_image": "", "revision": "", "image_revision": "", "nginx_revision": ""})
        result = self.roll_back()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.playbooks(), [])

    def test_images_that_carry_no_commit_as_their_release_id_are_recorded_without_a_revision_and_refused_by_the_rollback(self):
        for release_id in ("release-a", "dev", ""):
            with self.subTest(release_id=release_id):
                record = self.produce(self.running(release_id, web_label=self.previous, nginx_label=self.previous))
                self.assertEqual(record, {"image": IMAGE, "nginx_image": NGINX, "revision": "", "image_revision": self.previous, "nginx_revision": self.previous})
                result = self.roll_back()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(self.playbooks(), [])


if __name__ == "__main__":
    unittest.main()
