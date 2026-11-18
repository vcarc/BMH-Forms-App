"""Run shell entrypoints with recording stubs, never real Docker or AWS."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestStartupScripts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bmh-script-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.root / "scripts/lib").mkdir(parents=True)
        self.log = self.root / "commands.jsonl"
        self.environment = dict(
            os.environ,
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            BMH_COMMAND_LOG=str(self.log),
        )
        shutil.copy(ROOT / "scripts/lib/environment.sh", self.root / "scripts/lib/environment.sh")
        self.stub("curl", "pass\n")
        (self.root / ".env").write_text("")
        (self.root / "versions.env").write_text("")
        (self.root / "docker-compose.prod.yml").write_text("services: {}\n")
        self.stub(
            "docker",
            """import json, os, sys
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd(), 'image': os.getenv('BMH_APP_IMAGE')}) + '\\n')
if os.getenv('BMH_FAIL_BUILD') and 'build' in sys.argv:
    sys.exit(17)
if os.getenv('BMH_FAIL_COMMAND') and os.environ['BMH_FAIL_COMMAND'] in ' '.join(sys.argv):
    sys.exit(19)
if '--password-stdin' in sys.argv and os.getenv('BMH_EXPECT_PASSWORD'):
    assert sys.stdin.readline().rstrip('\\r\\n') == os.environ['BMH_EXPECT_PASSWORD']
if 'bmh-certificates' in sys.argv:
    import subprocess
    from pathlib import Path
    args = sys.argv[sys.argv.index('-ec') + 1:]
    args[2] = str(Path.cwd() / 'nginx/ssl')
    sys.exit(subprocess.run(['sh', '-ec', *args]).returncode)
if 'inspect' in sys.argv and '{{.Image}}' in sys.argv:
    print('sha256:' + 'a' * 64)
if '{{.Config.Image}}' in sys.argv:
    print('bmh-app:release1')
if 'ps' in sys.argv:
    print('synthetic-db' if '-q' in sys.argv else 'Up (healthy)')
if 'list-admins' in sys.argv:
    print('- synthetic-admin')
if 'current' in sys.argv:
    print('synthetic-revision')
""",
        )

    def stub(self, name, source):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n" + source)
        path.chmod(0o755)

    def run_script(self, path, *args, input=None):
        return subprocess.run(
            ["bash", str(path), *args],
            cwd=self.bin,
            env=self.environment,
            text=True,
            input=input,
            capture_output=True,
            timeout=15,
        )

    def certificate_task(self):
        import textwrap
        task = (ROOT / 'infra/ansible/tasks/https.yml').read_text()
        program = textwrap.dedent(task.split('  ansible.builtin.shell: |\n', 1)[1].split('  args:', 1)[0])
        script = self.root / 'certificate-task.sh'
        script.write_text('cd "' + str(self.root) + '"\nDOMAIN=${DOMAIN-synthetic.example.test}\n' + program)
        return script

    def commands(self):
        return (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )

    def copy_script(self, name):
        path = self.root / "scripts" / name
        shutil.copy(ROOT / "scripts" / name, path)
        return path

    def test_development_certificate_has_localhost_subject_alternative_names(self):
        script = self.copy_script("generate_dev_certificate.sh")
        result = self.run_script(script, "dev")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        certificate = self.root / "nginx/ssl/cert.pem"
        details = subprocess.check_output(
            [
                "openssl",
                "x509",
                "-in",
                str(certificate),
                "-noout",
                "-ext",
                "subjectAltName",
            ],
            text=True,
            timeout=10,
        )
        self.assertIn("DNS:localhost", details)
        self.assertIn("IP Address:127.0.0.1", details)
        self.assertEqual(self.commands(), [])

    def test_admin_command_preserves_arguments_and_failure(self):
        script = self.copy_script("create_admin.sh")
        args = (
            "admin@example.test",
            "Name with spaces",
            "123.456.789-00",
            "synthetic $ password",
            "--skip-confirmation",
        )
        self.environment["BMH_FAIL_COMMAND"] = "create-admin"
        result = self.run_script(script, *args)
        self.assertEqual(result.returncode, 19, result.stderr)
        self.assertIn("Failed to create admin user (exit code: 19)", result.stdout)
        self.assertNotIn(args[3], result.stdout + result.stderr)
        self.assertEqual(
            self.commands()[-1]["args"],
            [
                "compose",
                "--env-file",
                "versions.env",
                "--env-file",
                ".env",
                "-f",
                "docker-compose.prod.yml",
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "-e",
                "APP_ENV=production",
                "-e",
                "FLASK_DEBUG=0",
                "web",
                "flask",
                "create-admin",
                "--email",
                args[0],
                "--name",
                args[1],
                "--cpf",
                args[2],
                "--password",
                args[3],
                args[4],
            ],
        )

    def test_admin_uses_active_image_and_does_not_start_dependencies(self):
        script = self.copy_script("create_admin.sh")
        self.environment["BMH_EXPECT_PASSWORD"] = "Synthetic $ stdin password"
        result = self.run_script(script, "admin@example.test", "Admin Name", "123.456.789-00", "--password-stdin", input="Synthetic $ stdin password\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        call = self.commands()[-1]
        self.assertEqual(call["image"], "bmh-app:release1")
        self.assertIn("--no-deps", call["args"])
        self.assertIn("--password-stdin", call["args"])
        self.assertNotIn("--password", call["args"])
        self.assertIn("Admin user created successfully", result.stdout)

    def test_admin_without_env_file_fails_before_docker(self):
        (self.root / ".env").unlink()
        result = self.run_script(self.copy_script("create_admin.sh"), "a@example.test", "Name", "123.456.789-00")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing .env", result.stderr)
        self.assertEqual(self.commands(), [])

    def test_admin_missing_arguments_does_not_invoke_docker(self):
        result = self.run_script(self.copy_script("create_admin.sh"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Usage:", result.stdout)
        self.assertEqual(self.commands(), [])

    def test_issued_certificate_replaces_the_placeholder_and_renewal_preserves_symlinks(self):
        script = self.certificate_task()
        self.stub(
            "docker",
            """import json, os, sys
from pathlib import Path
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')
if 'bmh-certificates' in sys.argv:
    import subprocess
    args = sys.argv[sys.argv.index('-ec') + 1:]
    args[2] = str(Path.cwd() / 'nginx/ssl')
    sys.exit(subprocess.run(['sh', '-ec', *args]).returncode)
if 'certonly' in sys.argv:
    assert Path('nginx/ssl/cert.pem').is_file()
    assert Path('nginx/ssl/key.pem').is_file()
    target = Path('nginx/ssl/live/synthetic.example.test')
    target.mkdir(parents=True, exist_ok=True)
    for name in ('fullchain.pem', 'privkey.pem'):
        (target / name).write_text('synthetic issued certificate')
""",
        )
        # The deploy playbook leaves the placeholder pair and its marker before Certbot runs.
        (self.root / "nginx/ssl").mkdir(parents=True, exist_ok=True)
        for name in ("cert.pem", "key.pem", ".placeholder"):
            (self.root / "nginx/ssl" / name).write_text("")
        for _ in range(2):
            result = self.run_script(script, "synthetic.example.test")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for name, target in (
                ("cert.pem", "fullchain.pem"),
                ("key.pem", "privkey.pem"),
            ):
                path = self.root / "nginx/ssl" / name
                self.assertEqual(
                    os.readlink(path), "live/synthetic.example.test/" + target
                )
                self.assertEqual(path.read_text(), "synthetic issued certificate")
        self.assertTrue(all(item["cwd"] == str(self.root) for item in self.commands()))
        calls = [item["args"] for item in self.commands()]
        self.assertFalse(any("up" in args for args in calls))
        self.assertFalse(any("restart" in args for args in calls))
        checks = [i for i, args in enumerate(calls) if args[-3:] == ["nginx", "nginx", "-t"]]
        reloads = [i for i, args in enumerate(calls) if args[-2:] == ["-s", "reload"]]
        self.assertEqual(len(checks), 2)
        self.assertEqual(len(reloads), 2)
        self.assertTrue(all(check < reload for check, reload in zip(checks, reloads)))
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("/health", result.stdout)
        # Installing the real certificate ends the placeholder state that deploy.sh remembers.
        self.assertFalse((self.root / "nginx/ssl/.placeholder").exists())

    def test_missing_issued_pair_fails_without_reload(self):
        ssl = self.root / "nginx/ssl"
        ssl.mkdir(parents=True)
        for name in ("cert.pem", "key.pem"):
            (ssl / name).write_text("existing bootstrap pair")
        result = self.run_script(self.certificate_task(), "synthetic.example.test")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Certbot returned without", result.stderr)
        self.assertFalse(any("reload" in call["args"] for call in self.commands()))

    def test_invalid_certificate_domain_is_refused_before_docker(self):
        for domain in ("-bad.example.test", "bad..example.test", "bad;touch-x"):
            with self.subTest(domain=domain):
                self.environment["DOMAIN"] = domain
                result = self.run_script(self.certificate_task())
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Invalid certificate domain", result.stderr)
                self.assertEqual(self.commands(), [])

    def test_development_certificate_cannot_overwrite_production_symlinks(self):
        ssl = self.root / "nginx/ssl"
        target = ssl / "live/synthetic.example.test"
        target.mkdir(parents=True)
        for link, name in (("cert.pem", "fullchain.pem"), ("key.pem", "privkey.pem")):
            (target / name).write_text("existing production certificate material")
            (ssl / link).symlink_to("live/synthetic.example.test/" + name)
        result = self.run_script(self.copy_script("generate_dev_certificate.sh"), "dev")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("separate development checkout", result.stderr)
        for path in target.iterdir():
            self.assertEqual(path.read_text(), "existing production certificate material")
        self.assertTrue((ssl / "cert.pem").is_symlink())
        self.assertTrue((ssl / "key.pem").is_symlink())
        self.assertEqual(self.commands(), [])

    def test_invalid_nginx_config_prevents_certificate_reload(self):
        target = self.root / "nginx/ssl/live/synthetic.example.test"
        target.mkdir(parents=True)
        for name in ("fullchain.pem", "privkey.pem"):
            (target / name).write_text("existing synthetic certificate")
        self.environment["BMH_FAIL_COMMAND"] = "exec -T nginx nginx -t"
        result = self.run_script(
            self.certificate_task(), "synthetic.example.test"
        )
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertFalse(any("reload" in item["args"] for item in self.commands()))
        self.assertFalse(any("restart" in item["args"] for item in self.commands()))
        self.assertNotIn("SSL setup completed", result.stdout)

    def test_failed_certificate_request_never_restarts_nginx_or_claims_success(self):
        ssl = self.root / "nginx/ssl"
        ssl.mkdir(parents=True)
        for name in ("cert.pem", "key.pem"):
            (ssl / name).write_text("synthetic existing certificate")
        self.environment["BMH_FAIL_COMMAND"] = "certonly"
        result = self.run_script(
            self.certificate_task(), "synthetic.example.test"
        )
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertFalse(any("restart" in item["args"] for item in self.commands()))
        self.assertFalse(any("reload" in item["args"] for item in self.commands()))
        self.assertNotIn("SSL setup completed", result.stdout)

    def test_host_environment_file_accepts_and_rejects_the_right_entries(self):
        (self.root / '.deploy').mkdir()
        config = self.root / '.deploy/environment'
        shell = self.root / 'environment_contract.sh'
        shell.write_text('source "' + str(self.root / 'scripts/lib/environment.sh') + '"\n'
                         'configure_host_environment "' + str(self.root) + '"\n')
        clean = {key: value for key, value in os.environ.items() if not key.startswith('BMH_')}
        cases = [
            ('BMH_ENVIRONMENT=staging\n', True),
            ('BMH_ENVIRONMENT=prod\n', True),
            ('', True),
            ('BMH_ENVIRONMENT=staging\nBMH_BACKUP_BUCKET=synthetic-backups\nBMH_BACKUP_REGION=sa-east-1\n', True),
            # The server no longer reads Parameter Store or AWS credentials from this file.
            ('BMH_ENVIRONMENT=staging\nAWS_PROFILE=bmh-app-prod\n', False),
            ('SSM_PARAMETER_PREFIX=/bmh/staging\n', False),
            ('AWS_SECRET_ACCESS_KEY=not-allowed\n', False),
            ('BMH_ENVIRONMENT=$(touch forbidden)\n', False),
            ('BMH_ENVIRONMENT=dev\n', False),
            ('UNSUPPORTED=value\n', False),
            ('BMH_ENVIRONMENT=staging\nBMH_ENVIRONMENT=prod\n', False),
            ('#' + 'x' * 16384 + '\n', False),
            ('BMH_ENVIRONMENT=staging\nBMH_BACKUP_PARAMETER_PREFIX=/bmh/backup/staging\n', False),
            ('BMH_ENVIRONMENT=staging\nBMH_BACKUP_EXPECTED_BUCKET_OWNER=123\n', False),
        ]
        for contents, valid in cases:
            with self.subTest(contents=contents[:80]):
                config.write_text(contents)
                result = subprocess.run(['bash', str(shell)], env=clean, capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, valid, result.stderr)
                self.assertFalse((self.root / 'forbidden').exists())

    def test_certificate_creation_has_one_implementation(self):
        # Ansible's release task is the only place that creates a placeholder certificate.
        owners = [path.relative_to(ROOT).as_posix() for folder in ('scripts', 'infra')
                  for path in (ROOT / folder).rglob('*') if path.is_file() and path.suffix in ('.sh', '.yml', '.j2') and 'openssl req -x509' in path.read_text()]
        self.assertEqual(sorted(owners), ['infra/ansible/tasks/release.yml', 'scripts/generate_dev_certificate.sh'])
        self.assertNotIn('openssl', (ROOT / 'scripts/deploy.sh').read_text())
