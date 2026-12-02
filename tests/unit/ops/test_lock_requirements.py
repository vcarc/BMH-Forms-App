"""Exercise lock generation with fake package tools; never resolve or download."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class TestLockRequirements(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bmh-lock-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "scripts").mkdir()
        (self.root / "requirements").mkdir()
        (self.root / 'infra/ansible').mkdir(parents=True)
        (self.root / 'infra/ansible/requirements.in').write_text('-c ../../requirements/base.txt\nansible-core==2.22.1\n')
        (self.root / 'infra/ansible/requirements.txt').write_text('original-ansible')
        (self.root / 'infra/ansible/lint.in').write_text('-c requirements.txt\nansible-lint==1\n')
        (self.root / 'infra/ansible/lint.txt').write_text('original-lint')
        self.bin = self.root / "bin"
        self.bin.mkdir()
        shutil.copy(ROOT / "scripts/lock_requirements.sh", self.root / "scripts")
        for target in ("base", "dev", "prod"):
            (self.root / "requirements" / (target + ".in")).write_text("synthetic-input\n")
            (self.root / "requirements" / (target + ".txt")).write_text("original-" + target)
        shutil.copy(ROOT / "versions.env", self.root / "versions.env")
        self.log = self.root / "commands.jsonl"
        versions = dict(line.split("=", 1) for line in (ROOT / "versions.env").read_text().splitlines() if "=" in line)
        self.environment = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                                BMH_LOCK_LOG=str(self.log), TMPDIR=str(self.root),
                                EXPECTED_APP_PYTHON=versions["PYTHON_VERSION"], EXPECTED_INFRA_PYTHON=versions["INFRA_PYTHON_VERSION"])
        self.stub("pip", "pass\n")
        self.stub("pip-compile", '''import json, os, sys
from pathlib import Path
with open(os.environ['BMH_LOCK_LOG'], 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
output = sys.argv[sys.argv.index('-o') + 1]
# The application locks resolve on the application's Python, the Ansible locks on the infrastructure tooling's Python.
expected = os.environ['EXPECTED_INFRA_PYTHON'] if output in ('requirements.txt', 'lint.txt') else os.environ['EXPECTED_APP_PYTHON']
assert os.environ['BMH_IMAGE'] == 'python:' + expected, (output, os.environ['BMH_IMAGE'])
if output == 'requirements.txt':
    assert '-c ../../requirements/base.txt' in Path('requirements.in').read_text()
    assert Path('../../requirements/base.txt').read_text() == 'generated-base.txt'
if output == 'lint.txt':
    assert Path('requirements.txt').read_text() == 'generated-requirements.txt'
Path(output).write_text('generated-' + output)
if os.getenv('BMH_FAIL_LOCK') == output:
    sys.exit(17)
''')
        # Execute the actual embedded shell with fake pip/pip-compile commands.
        self.stub("docker", '''import os, subprocess, sys
args = sys.argv[1:]
image = next(arg for arg in args if arg.startswith('python:'))
assert image in ('python:' + os.environ['EXPECTED_APP_PYTHON'], 'python:' + os.environ['EXPECTED_INFRA_PYTHON']), image
mount = args[args.index('--mount') + 1]
directory = mount.split('source=', 1)[1].split(',target=', 1)[0]
environment = os.environ.copy()
environment['BMH_IMAGE'] = image
for i, arg in enumerate(args):
    if arg == '--env':
        key, value = args[i+1].split('=', 1)
        environment[key] = value
sys.exit(subprocess.run(args[args.index('sh'):], cwd=directory, env=environment).returncode)
''')

    def stub(self, name, code):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n" + code)
        path.chmod(0o755)

    def run_script(self, *args):
        return subprocess.run(["bash", str(self.root / "scripts/lock_requirements.sh"), *args],
                              cwd=self.bin, env=self.environment, capture_output=True,
                              text=True, timeout=15)

    def test_success_generates_all_hashed_locks_and_preserves_inputs(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(len(calls), 5)
        for i, target in enumerate(("base", "dev", "prod")):
            self.assertNotIn("--upgrade", calls[i])
            self.assertIn("--generate-hashes", calls[i])
            if target != "base":
                self.assertEqual(calls[i][calls[i].index('-c') + 1], 'base.txt')
            self.assertEqual((self.root / "requirements" / (target + ".txt")).read_text(), "generated-" + target + ".txt")
            self.assertEqual((self.root / "requirements" / (target + ".in")).read_text(), "synthetic-input\n")
        self.assertEqual((self.root / 'infra/ansible/requirements.txt').read_text(), 'generated-requirements.txt')
        self.assertEqual((self.root / 'infra/ansible/lint.txt').read_text(), 'generated-lint.txt')
        self.assertEqual(list(self.root.glob("bmh-locks.*")), [])

    def test_upgrade_is_explicit_for_all_five_locks(self):
        result = self.run_script("--upgrade")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(all("--upgrade" in args for args in calls))

    def test_resolution_failure_preserves_all_original_locks_and_cleans_staging(self):
        for target in ("base", "dev", "prod", "requirements", "lint"):
            with self.subTest(target=target):
                self.environment["BMH_FAIL_LOCK"] = target + ".txt"
                result = self.run_script()
                self.assertEqual(result.returncode, 17, result.stderr)
                for name in ("base", "dev", "prod"):
                    self.assertEqual((self.root / "requirements" / (name + ".txt")).read_text(), "original-" + name)
                self.assertEqual((self.root / 'infra/ansible/requirements.txt').read_text(), 'original-ansible')
                self.assertEqual((self.root / 'infra/ansible/lint.txt').read_text(), 'original-lint')
                self.assertEqual(list(self.root.glob("bmh-locks.*")), [])

    def test_help_and_invalid_arguments_do_not_generate_locks(self):
        for args, status in ((["--help"], 0), (["--unknown"], 2), (["--upgrade", "extra"], 2)):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertIn("Usage:", result.stdout + result.stderr)
                self.assertFalse(self.log.exists())
