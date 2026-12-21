"""scripts/ci/maintenance_issue.sh with a stub gh on PATH; no GitHub or network.

Run from the repo root with `python -m tests.infra`.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
NEW, OLD = "b" * 40, "a" * 40
MAINTENANCE = json.dumps({"release": NEW, "reason": "the Docker runtime changes (installed: docker-ce 5:29.9.3-1~ubuntu.24.04~noble)", "services": "web, scheduler, phpMyAdmin, MySQL",
                          "downtime": "about 2-5 minutes", "maintenance_page": "yes: visitors see the maintenance page",
                          "backup": "taken automatically before MySQL changes"})
# The stand-in answers what the script asks with the fixture: the open issue, its body and GitHub's compare status; every call is logged with its stdin.
FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
fixture = json.load(open(os.environ['GH_FIXTURE']))
args = sys.argv[1:]
stdin = sys.stdin.read() if '-' in args else ''
with open(os.environ['GH_LOG'], 'a') as log:
    log.write(json.dumps({'args': args, 'stdin': stdin}) + '\n')
if fixture.get('fail'):
    sys.exit(1)
if args[:2] == ['issue', 'list']:
    assert os.environ['TITLE'] == 'Planned maintenance: staging' and 'map(select(.title == env.TITLE))' in args[-1]
    print(fixture.get('open') or '')
elif args[:2] == ['issue', 'view']:
    print(fixture['body'])
elif args[0] == 'api':
    print(fixture['compare'][args[1].rsplit('/', 1)[1]])
"""


class MaintenanceIssueCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="maintenance-issue-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        (self.temp / "bin").mkdir()
        (self.temp / "bin/gh").write_text(FAKE_GH)
        (self.temp / "bin/gh").chmod(0o755)
        self.log = self.temp / "log"
        self.log.touch()

    def run_script(self, fixture, revision=NEW, result="success", deferred=""):
        (self.temp / "fixture.json").write_text(json.dumps(fixture))
        return subprocess.run(["bash", str(ROOT / "scripts/ci/maintenance_issue.sh")], capture_output=True, text=True, env=dict(
            os.environ, PATH=f"{self.temp / 'bin'}:{os.environ['PATH']}", GH_FIXTURE=str(self.temp / "fixture.json"), GH_LOG=str(self.log),
            GH_TOKEN="token", GITHUB_REPOSITORY="owner/repo", ENVIRONMENT="staging", REVISION=revision, RESULT=result, DEFERRED=deferred,
            MAINTENANCE=MAINTENANCE if deferred else "", ASSIGNEE="owner", RUN_URL="https://github.com/owner/repo/actions/runs/9"))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def writes(self):
        return [call for call in self.calls() if call["args"][:2] in (["issue", "create"], ["issue", "edit"], ["issue", "close"], ["issue", "comment"])]

    @staticmethod
    def body_for(revision):
        return f"text\n\n<!-- bmh-pending-revision: {revision} -->\n"

    def test_a_deferral_with_no_open_issue_creates_one_assigned_to_the_owner_with_every_fact(self):
        result = self.run_script({"open": None}, deferred="true")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        [create] = self.writes()
        self.assertEqual(create["args"][:6], ["issue", "create", "--title", "Planned maintenance: staging", "--body-file", "-"])
        self.assertEqual(create["args"][6:], ["--assignee", "owner"])
        # A ~ is escaped: two of them would render the text between them as strikethrough.
        self.assertIn("docker-ce 5:29.9.3-1\\~ubuntu.24.04\\~noble)", create["stdin"])
        for fact in ("the Docker runtime changes", "web, scheduler, phpMyAdmin, MySQL", "about 2-5 minutes", "yes: visitors see the maintenance page",
                     "taken automatically before MySQL changes", "actions/runs/9", "Allow planned downtime", f"<!-- bmh-pending-revision: {NEW} -->"):
            self.assertIn(fact, create["stdin"])

    def test_a_deferral_of_the_same_or_a_later_release_updates_the_open_issue_and_comments_without_a_duplicate(self):
        for status in ("identical", "ahead"):
            with self.subTest(status=status):
                self.log.write_text("")
                self.run_script({"open": 7, "body": self.body_for(OLD), "compare": {f"{OLD}...{NEW}": status}}, deferred="true")
                edit, comment = self.writes()
                self.assertEqual(edit["args"][:3], ["issue", "edit", "7"])
                self.assertIn(f"<!-- bmh-pending-revision: {NEW} -->", edit["stdin"])
                self.assertEqual(comment["args"][:3], ["issue", "comment", "7"])
                self.assertIn("Deferred again", comment["args"][-1])

    def test_a_deferral_of_an_older_release_only_comments_and_keeps_the_newer_requirement(self):
        self.run_script({"open": 7, "body": self.body_for(NEW), "compare": {f"{NEW}...{OLD}": "behind"}}, revision=OLD, deferred="true")
        [comment] = self.writes()
        self.assertEqual(comment["args"][:3], ["issue", "comment", "7"])
        self.assertIn("older than the one this issue names", comment["args"][-1])

    def test_a_verified_deploy_of_the_pending_or_a_later_release_closes_the_issue(self):
        for status in ("identical", "ahead"):
            with self.subTest(status=status):
                self.log.write_text("")
                self.run_script({"open": 7, "body": self.body_for(OLD), "compare": {f"{OLD}...{NEW}": status}})
                [close] = self.writes()
                self.assertEqual(close["args"][:3], ["issue", "close", "7"])

    def test_a_verified_deploy_of_an_older_or_diverged_release_leaves_the_issue_open(self):
        for status in ("behind", "diverged"):
            with self.subTest(status=status):
                self.log.write_text("")
                result = self.run_script({"open": 7, "body": self.body_for(NEW), "compare": {f"{NEW}...{OLD}": status}}, revision=OLD)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.writes(), [])

    def test_an_issue_without_a_recorded_release_is_never_closed(self):
        self.run_script({"open": 7, "body": "edited by hand", "compare": {}})
        self.assertEqual(self.writes(), [])

    def test_a_failed_deploy_comments_and_keeps_the_issue_open_and_nothing_happens_without_an_issue(self):
        self.run_script({"open": 7, "body": self.body_for(NEW), "compare": {}}, result="failure")
        [comment] = self.writes()
        self.assertEqual(comment["args"][:3], ["issue", "comment", "7"])
        self.assertIn("still pending", comment["args"][-1])
        self.log.write_text("")
        for result in ("success", "failure"):
            self.run_script({"open": None}, result=result)
        self.assertEqual(self.writes(), [])

    def test_a_github_error_is_reported_as_a_warning(self):
        result = self.run_script({"open": None, "fail": True}, deferred="true")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::warning::The planned maintenance issue for staging could not be updated", result.stdout)


if __name__ == "__main__":
    unittest.main()
