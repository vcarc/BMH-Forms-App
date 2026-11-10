"""scripts/ci/select_checks.sh decides which CI check groups a change needs, without git history or GitHub."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/ci/select_checks.sh"


def outputs(result):
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


def classify(*paths):
    result = subprocess.run(["bash", str(SCRIPT), "classify"], input="\n".join(paths) + "\n",
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return outputs(result)


class TestClassify(unittest.TestCase):
    def test_decision_table(self):
        table = [
            (["docs/TESTING.md", "README.md"], "false", "false"),
            ([], "false", "false"),
            (["app/models.py"], "true", "false"),
            (["tests/unit/test_backup_health.py"], "true", "false"),
            (["Dockerfile"], "true", "false"),
            (["infra/modules/environment/main.tf"], "false", "true"),
            (["scripts/ci/host.sh"], "false", "true"),
            (["versions.env"], "false", "true"),
            (["tests/unit/test_select_checks.py"], "false", "true"),
            (["tests/unit/test_require_checks.py"], "false", "true"),
            (["tests/unit/test_publish_images.py"], "false", "true"),
            (["tests/unit/test_deploy_scripts.py"], "false", "true"),
            (["tests/unit/test_check_syntax.py"], "false", "true"),
            (["tests/unit/test_update_references.py"], "false", "true"),
            (["scripts/ci/check_syntax.py"], "false", "true"),
            (["scripts/ci/update_references.py"], "false", "true"),
            (["scripts/setup_credentials.py"], "true", "true"),
            (["scripts/runner_access.py"], "true", "true"),
            (["tests/staging/acceptance.py"], "true", "true"),
            (["requirements/base.txt"], "false", "true"),
            (["infra/README.md"], "true", "true"),
            (["docs/AWS_SETUP.md"], "false", "false"),
            (["infra/environments/staging/README.md"], "false", "true"),
            ([".github/workflows/ci.yml"], "true", "true"),
            ([".github/workflows/infra.yml"], "false", "true"),
            (["docker-bake.hcl"], "true", "true"),
            ([".github/actions/bake/action.yml"], "true", "true"),
            (["app/models.py", "infra/README.md"], "true", "true"),
        ]
        for paths, app, infra in table:
            with self.subTest(paths=paths):
                self.assertEqual(classify(*paths), {"app_checks": app, "infra_checks": infra})


class TestSelect(unittest.TestCase):
    def run_script(self, **env):
        base = {key: value for key, value in os.environ.items() if key not in ("EVENT_NAME", "BASE_SHA", "HEAD_SHA")}
        return subprocess.run(["bash", str(SCRIPT)], env=dict(base, **env), capture_output=True, text=True)

    def test_manual_runs_and_unknown_bases_select_everything(self):
        everything = {"app_checks": "true", "infra_checks": "true"}
        for env in ({"EVENT_NAME": "workflow_dispatch", "HEAD_SHA": "abc"},
                    {"EVENT_NAME": "pull_request", "BASE_SHA": "", "HEAD_SHA": "abc"}):
            with self.subTest(env=env):
                self.assertEqual(outputs(self.run_script(**env)), everything)

    def test_changed_files_come_from_git(self):
        with tempfile.TemporaryDirectory(prefix="bmh-select-checks-") as temporary:
            def git(*args):
                return subprocess.run(["git", "-C", temporary, "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                                      capture_output=True, text=True, check=True).stdout.strip()
            git("init", "-q")
            (Path(temporary) / "docs").mkdir()
            (Path(temporary) / "docs/a.md").write_text("one")
            git("add", "."); git("commit", "-q", "-m", "base")
            base = git("rev-parse", "HEAD")
            (Path(temporary) / "docs/a.md").write_text("two")
            git("commit", "-q", "-am", "docs")
            docs_head = git("rev-parse", "HEAD")
            (Path(temporary) / "infra").mkdir()
            (Path(temporary) / "infra/main.tf").write_text("x")
            git("add", "."); git("commit", "-q", "-m", "infra")
            infra_head = git("rev-parse", "HEAD")
            for head, expected in ((docs_head, "false"), (infra_head, "true")):
                with self.subTest(head=head[:7]):
                    result = subprocess.run(["bash", str(SCRIPT)], cwd=temporary, capture_output=True, text=True,
                                            env=dict(os.environ, EVENT_NAME="pull_request", BASE_SHA=base, HEAD_SHA=head))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(outputs(result), {"app_checks": "false", "infra_checks": expected})

    def test_unknown_command_is_rejected(self):
        result = subprocess.run(["bash", str(SCRIPT), "other"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
