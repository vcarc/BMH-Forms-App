"""scripts/ci/record_release.sh with a fake `gh` on PATH; no network and no GitHub token.

Run from the repo root with `python -m unittest discover -s tests/infra -t .`.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
REVISION = "a" * 40


class TestRecordRelease(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="record-release-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)
        self.calls = self.temp / "calls"
        self.summary = self.temp / "summary"
        (self.temp / "bin").mkdir()

    def fake_gh(self, tag_exists=True, fail_writes=False):
        """Records every call; the read of the tag succeeds only when it exists, the PATCH and POST fail when fail_writes."""
        script = ('#!/usr/bin/env bash\n'
                  f'printf "%s\\n" "$*" >> "{self.calls}"\n'
                  'case "$*" in\n'
                  f'  *"--method"*) {"exit 1" if fail_writes else "exit 0"} ;;\n'
                  f'  *) {"exit 0" if tag_exists else "exit 1"} ;;\n'
                  'esac\n')
        fake = self.temp / "bin/gh"
        fake.write_text(script)
        fake.chmod(0o755)

    def run_script(self, revision=REVISION, environment="prod"):
        env = {**os.environ, "PATH": f"{self.temp / 'bin'}{os.pathsep}{os.environ['PATH']}", "GH_REPO": "owner/name", "GH_TOKEN": "x",
               "ENVIRONMENT": environment, "REVISION": revision, "GITHUB_STEP_SUMMARY": str(self.summary)}
        return subprocess.run(["bash", str(ROOT / "scripts/ci/record_release.sh")], capture_output=True, text=True, env=env)

    def calls_made(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_an_existing_tag_is_moved_with_a_forced_patch(self):
        self.fake_gh(tag_exists=True)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls_made()
        self.assertEqual(len(calls), 2)
        self.assertIn("repos/owner/name/git/ref/tags/deployed/prod", calls[0])
        self.assertIn("--method PATCH repos/owner/name/git/refs/tags/deployed/prod", calls[1])
        self.assertIn(f"sha={REVISION}", calls[1])
        self.assertIn("force=true", calls[1])
        self.assertIn(f"Recorded prod as deployed at {REVISION}", self.summary.read_text())

    def test_a_missing_tag_is_created_with_a_post(self):
        self.fake_gh(tag_exists=False)
        result = self.run_script(environment="staging")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls_made()
        self.assertEqual(len(calls), 2)
        self.assertIn("--method POST repos/owner/name/git/refs", calls[1])
        self.assertIn("ref=refs/tags/deployed/staging", calls[1])
        self.assertIn(f"sha={REVISION}", calls[1])
        self.assertNotIn("PATCH", calls[1])

    def test_an_invalid_revision_fails_before_gh_is_called(self):
        self.fake_gh()
        for revision in ("", "abc123", "A" * 40, "a" * 39, "a" * 41, "main", f"{REVISION} "):
            with self.subTest(revision=revision):
                result = self.run_script(revision=revision)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("40-character", result.stdout)
        self.assertEqual(self.calls_made(), [])
        self.assertFalse(self.summary.exists())

    def test_a_failing_gh_fails_the_script_and_writes_no_summary(self):
        for tag_exists in (True, False):
            with self.subTest(tag_exists=tag_exists):
                self.fake_gh(tag_exists=tag_exists, fail_writes=True)
                self.assertNotEqual(self.run_script().returncode, 0)
        self.assertFalse(self.summary.exists())


if __name__ == "__main__":
    unittest.main()
