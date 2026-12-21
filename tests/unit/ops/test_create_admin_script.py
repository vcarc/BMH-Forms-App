"""scripts/create_admin.sh and reset_password.sh with a recording docker stub, never real Docker."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
EMAIL, NAME, CPF = "admin@example.test", "Name with spaces", "123.456.789-00"


class ScriptTest(unittest.TestCase):
    name = None

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bmh-script-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.root / "scripts").mkdir()
        self.log = self.root / "commands.jsonl"
        self.environment = dict(
            os.environ,
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            BMH_COMMAND_LOG=str(self.log),
        )
        (self.root / ".env").write_text("")
        (self.root / "versions.env").write_text("")
        (self.root / "docker-compose.prod.yml").write_text("services: {}\n")
        self.script = self.root / "scripts" / self.name
        shutil.copy(ROOT / "scripts" / self.name, self.script)
        shutil.copy(ROOT / "scripts/lib.sh", self.root / "scripts/lib.sh")
        self.stub(
            "docker",
            """import json, os, sys
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd(), 'image': os.getenv('BMH_APP_IMAGE')}) + '\\n')
if os.getenv('BMH_FAIL_COMMAND') and os.environ['BMH_FAIL_COMMAND'] in ' '.join(sys.argv):
    sys.exit(19)
if '--password-stdin' in sys.argv and os.getenv('BMH_EXPECT_PASSWORD'):
    assert sys.stdin.readline().rstrip('\\r\\n') == os.environ['BMH_EXPECT_PASSWORD']
if '{{.Config.Image}}' in sys.argv:
    print('bmh-app:release1')
if 'ps' in sys.argv and not os.getenv('BMH_NO_WEB'):
    print('synthetic-web')
    # During a rolling deploy there are two web containers: 1 MiB after the first, so a reader that stops at the first line gets SIGPIPE every time.
    if os.getenv('BMH_MANY_WEB'):
        print('\\n'.join(f'synthetic-web-{n}' for n in range(60000)))
""",
        )

    def stub(self, name, source):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n" + source)
        path.chmod(0o755)

    def run_script(self, *args, input=None):
        return subprocess.run(
            ["bash", str(self.script), *args],
            cwd=self.bin,
            env=self.environment,
            text=True,
            input=input,
            capture_output=True,
            timeout=15,
        )

    def commands(self):
        return (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )

class TestCreateAdminScript(ScriptTest):
    name = "create_admin.sh"

    def test_admin_command_preserves_arguments_and_failure(self):
        self.environment["BMH_FAIL_COMMAND"] = "create-admin"
        result = self.run_script(EMAIL, NAME, CPF, "--cvs-member")
        self.assertEqual(result.returncode, 19, result.stderr)
        self.assertIn("Failed to create admin user (exit code: 19)", result.stderr)
        self.assertNotIn(CPF, result.stdout + result.stderr)
        self.assertEqual(
            self.commands()[-1]["args"],
            ["compose", "--project-directory", str(self.root), "--env-file", str(self.root / "versions.env"),
             "--env-file", str(self.root / ".env"), "run", "--rm", "--no-deps", "-T", "web",
             "flask", "create-admin", "--email", EMAIL, "--name", NAME, "--cpf", CPF, "--cvs-member"],
        )

    def test_admin_uses_active_image_and_reads_the_password_from_stdin(self):
        self.environment["BMH_EXPECT_PASSWORD"] = "Synthetic $ stdin password"
        result = self.run_script(EMAIL, NAME, CPF, "--password-stdin", input="Synthetic $ stdin password\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        call = self.commands()[-1]
        self.assertEqual(call["image"], "bmh-app:release1")
        self.assertIn("--no-deps", call["args"])
        self.assertIn("--password-stdin", call["args"])
        self.assertNotIn("--password", call["args"])
        self.assertIn("Admin user created successfully", result.stdout)

    def test_a_password_on_the_command_line_is_refused_before_docker(self):
        for extra in (["a password"], ["--password", "a password"], ["--password=a password"]):
            with self.subTest(extra=extra):
                result = self.run_script(EMAIL, NAME, CPF, *extra)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("a password", result.stdout + result.stderr)
        self.assertEqual(self.commands(), [])

    def test_admin_without_a_running_web_container_says_to_deploy_first(self):
        self.environment["BMH_NO_WEB"] = "1"
        result = self.run_script(EMAIL, NAME, CPF)
        self.assertEqual(result.returncode, 1)
        self.assertIn("No web container is running; deploy first.", result.stderr)
        self.assertFalse(any("run" in call["args"] for call in self.commands()))

    def test_admin_with_several_web_containers_uses_the_first(self):
        self.environment["BMH_MANY_WEB"] = "1"
        result = self.run_script(EMAIL, NAME, CPF, "--password-stdin", input="password\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        [inspect] = [call for call in self.commands() if "{{.Config.Image}}" in call["args"]]
        self.assertEqual(inspect["args"][-1], "synthetic-web")
        self.assertEqual(self.commands()[-1]["image"], "bmh-app:release1")

    def test_admin_stops_when_docker_cannot_list_the_containers(self):
        self.environment["BMH_FAIL_COMMAND"] = "ps -q web"
        result = self.run_script(EMAIL, NAME, CPF)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any("run" in call["args"] for call in self.commands()))

    def test_admin_without_env_file_fails_before_docker(self):
        (self.root / ".env").unlink()
        result = self.run_script(EMAIL, NAME, CPF)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing .env", result.stderr)
        self.assertEqual(self.commands(), [])

    def test_admin_missing_arguments_does_not_invoke_docker(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 2)
        self.assertIn("Usage:", result.stderr)
        self.assertEqual(self.commands(), [])


class TestResetPasswordScript(ScriptTest):
    name = "reset_password.sh"

    def test_prompt_keeps_the_terminal_and_stdin_does_not(self):
        for extra, no_tty in (([], False), (["--password-stdin"], True)):
            with self.subTest(extra=extra):
                self.environment["BMH_EXPECT_PASSWORD"] = "Synthetic $ stdin password"
                result = self.run_script(EMAIL, *extra, input="Synthetic $ stdin password\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                call = self.commands()[-1]
                self.assertEqual(call["image"], "bmh-app:release1")
                self.assertEqual("-T" in call["args"], no_tty)
                self.assertEqual(call["args"][call["args"].index("web"):],
                                 ["web", "flask", "reset-password", "--email", EMAIL, *extra])

    def test_a_password_argument_is_refused_before_docker(self):
        for extra in ([], [EMAIL, "a password"], [EMAIL, "--password=a password"], [EMAIL, "--password-stdin", "x"]):
            with self.subTest(extra=extra):
                result = self.run_script(*extra)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("a password", result.stdout + result.stderr)
        self.assertEqual(self.commands(), [])
