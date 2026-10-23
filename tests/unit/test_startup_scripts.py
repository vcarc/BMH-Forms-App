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
            BMH_BACKUP_MODE="local",
        )
        for name in ("compose.sh", "production.sh"):
            shutil.copy(ROOT / "scripts/lib" / name, self.root / "scripts/lib" / name)
        shutil.copy(
            ROOT / "scripts/load_secrets.sh", self.root / "scripts/load_secrets.sh"
        )
        shutil.copy(
            ROOT / "scripts/quick_update.sh", self.root / "scripts/quick_update.sh"
        )
        shutil.copy(
            ROOT / "scripts/deploy_production.sh",
            self.root / "scripts/deploy_production.sh",
        )
        (self.root / "scripts/deploy_release.sh").write_text('rm -f .deploy/lock/pid\nrmdir .deploy/lock\nexit 0\n')
        self.stub("df", 'print("Filesystem MB Used Available Capacity Mounted")\nprint("synthetic 102400 10000 92400 10% /")\n')
        shutil.copy(ROOT / "scripts/backup_database.py", self.root / "scripts/backup_database.py")
        self.stub("python3", "import os, sys\nos.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n")
        self.stub("aws", "pass\n")
        self.stub("curl", "pass\n")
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
if 'mysqldump' in sys.argv:
    print(os.getenv('BMH_DUMP', 'CREATE TABLE synthetic (id INT);'))
if 'mysql' in sys.argv:
    print(('0' if os.getenv('BMH_EMPTY_DATABASE') else '1') if 'SELECT COUNT(*)' in sys.argv[-1] and 'SELECT VERSION()' not in sys.argv[-1] else '8.0.44\\n8a9b0c1d2e3f\\n0')
if 'inspect' in sys.argv and '{{.Image}}' in sys.argv:
    print('sha256:' + 'a' * 64)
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

    def commands(self):
        return (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )

    def test_failed_secret_loader_prevents_build_or_restart(self):
        (self.root / "load_secrets.sh").write_text("return 9\n")
        result = self.run_script(self.root / "scripts/quick_update.sh")
        self.assertEqual(result.returncode, 9)
        self.assertFalse(
            any(
                "build" in item["args"] or "up" in item["args"]
                for item in self.commands()
            )
        )

    def test_failed_build_prevents_restart(self):
        (self.root / "load_secrets.sh").write_text(
            "export DOMAIN=synthetic.example.test\n"
        )
        self.environment["BMH_FAIL_BUILD"] = "1"
        result = self.run_script(self.root / "scripts/quick_update.sh")
        self.assertEqual(result.returncode, 17)
        self.assertFalse(any("up" in item["args"] for item in self.commands()))

    def test_root_entrypoint_delegates_and_preserves_arguments_and_exit_code(self):
        shutil.copy(ROOT / "deploy.sh", self.root / "deploy.sh")
        (self.root / "scripts/deploy_production.sh").write_text(
            '#!/usr/bin/env bash\n[ "$PWD" = "' + str(self.root) + '" ] || exit 99\n'
            '[ "$1" = "argument with spaces" ] || exit 98\nexit 7\n'
        )
        result = self.run_script(self.root / "deploy.sh", "argument with spaces")
        self.assertEqual(result.returncode, 7)

    def test_compose_helper_falls_back_to_legacy_hosts(self):
        self.stub("docker", "import sys\nsys.exit(1)\n")
        self.stub(
            "docker-compose", 'import sys\nprint("legacy " + " ".join(sys.argv[1:]))\n'
        )
        script = self.root / "check.sh"
        script.write_text(
            'source "'
            + str(self.root / "scripts/lib/compose.sh")
            + '"\ncompose version\n'
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "legacy version")

    def copy_script(self, name):
        path = self.root / "scripts" / name
        shutil.copy(ROOT / "scripts" / name, path)
        return path

    def stub_aws(self):
        self.stub(
            "aws",
            """import json, os, sys
if sys.argv[1:4] == ['configure', 'get', 'region']:
    print(os.getenv('BMH_CONFIGURED_REGION', 'sa-east-1'))
    sys.exit(0)
if sys.argv[1:3] == ['sts', 'get-caller-identity']:
    sys.exit(0)
name = sys.argv[sys.argv.index('--name') + 1]
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')
if os.getenv('BMH_EXPECT_SESSION_TOKEN'):
    assert os.environ.get('AWS_SESSION_TOKEN') == os.environ['BMH_EXPECT_SESSION_TOKEN']
if name.endswith(os.getenv('BMH_FAIL_PARAMETER', 'never')):
    sys.exit(23)
if name.endswith(os.getenv('BMH_EMPTY_PARAMETER', 'never')):
    print(os.getenv('BMH_EMPTY_VALUE', ''))
    sys.exit(0)
print('synthetic @:/#%+ $value' if not name.endswith('/domain') else 'synthetic.example.test')
""",
        )

    def test_tracked_loader_loads_all_parameters_without_leaking_values(self):
        self.stub_aws()
        script = self.root / "load-check.sh"
        script.write_text(
            'set -e\nsource "../scripts/load_secrets.sh"\n'
            '[ "$DOMAIN" = "synthetic.example.test" ]\n'
            "for name in DB_USER DB_PASSWORD DB_ROOT_PASSWORD REDIS_PASSWORD AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY; do\n"
            "  [ \"${!name}\" = 'synthetic @:/#%+ $value' ] || exit 99\ndone\n"
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        calls = [item["args"] for item in self.commands()]
        expected = [
            "aws-access-key",
            "aws-secret-key",
            "db-user",
            "db-password",
            "db-root-password",
            "redis-password",
            "domain",
        ]
        self.assertEqual(
            [args[args.index("--name") + 1] for args in calls],
            ["/bmh/prod/" + name for name in expected],
        )
        self.assertEqual(
            ["--with-decryption" in args for args in calls],
            [True, True, False, True, True, True, False],
        )

    def test_tracked_loader_failure_preserves_existing_environment(self):
        self.stub_aws()
        self.environment["BMH_FAIL_PARAMETER"] = "redis-password"
        script = self.root / "load-check.sh"
        script.write_text(
            "export DB_PASSWORD=before AWS_ACCESS_KEY_ID=before DOMAIN=before\n"
            'source "../scripts/load_secrets.sh"\nresult=$?\n'
            '[ "$DB_PASSWORD" = before ] && [ "$AWS_ACCESS_KEY_ID" = before ] && [ "$DOMAIN" = before ] || exit 99\n'
            'exit "$result"\n'
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertNotIn("synthetic @", result.stdout + result.stderr)

    def test_loader_clears_old_session_tokens_only_after_success(self):
        self.stub_aws()
        self.environment.update(AWS_SESSION_TOKEN="old-session", AWS_SECURITY_TOKEN="legacy-session", BMH_EXPECT_SESSION_TOKEN="old-session")
        script = self.root / "token-check.sh"
        script.write_text(
            'source "../scripts/load_secrets.sh" || exit $?\n'
            '[ "${AWS_SESSION_TOKEN+x}" != x ] && [ "${AWS_SECURITY_TOKEN+x}" != x ]\n'
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_loader_failure_or_missing_value_preserves_all_existing_credentials(self):
        self.stub_aws()
        self.environment.update(AWS_ACCESS_KEY_ID="old-access", AWS_SECRET_ACCESS_KEY="old-secret", AWS_SESSION_TOKEN="old-session", AWS_SECURITY_TOKEN="legacy-session", DOMAIN="before")
        script = self.root / "atomic-check.sh"
        script.write_text(
            'source "../scripts/load_secrets.sh"\nresult=$?\n'
            '[ "$AWS_ACCESS_KEY_ID" = old-access ] && [ "$AWS_SECRET_ACCESS_KEY" = old-secret ] && '
            '[ "$AWS_SESSION_TOKEN" = old-session ] && [ "$AWS_SECURITY_TOKEN" = legacy-session ] && [ "$DOMAIN" = before ] || exit 99\n'
            'exit "$result"\n'
        )
        for mode in ("request-error", "empty", "None"):
            with self.subTest(mode=mode):
                self.environment["BMH_FAIL_PARAMETER"] = "domain" if mode == "request-error" else "never"
                self.environment["BMH_EMPTY_PARAMETER"] = "domain" if mode != "request-error" else "never"
                self.environment["BMH_EMPTY_VALUE"] = "None" if mode == "None" else ""
                result = self.run_script(script)
                self.assertEqual(result.returncode, 23 if mode == "request-error" else 1, result.stderr)
                self.assertNotIn("synthetic @", result.stdout + result.stderr)

    def test_loader_bounds_requests_and_restores_caller_cli_settings(self):
        self.stub_aws()
        self.environment.update(AWS_PAGER="original-pager", AWS_MAX_ATTEMPTS="8", AWS_RETRY_MODE="adaptive")
        # Verify options in the AWS subprocess as well as restoration on return.
        aws = self.bin / "aws"
        aws.write_text(aws.read_text().replace("name = sys.argv", "assert os.environ['AWS_PAGER'] == ''\nassert os.environ['AWS_MAX_ATTEMPTS'] == '3'\nassert os.environ['AWS_RETRY_MODE'] == 'standard'\nname = sys.argv", 1))
        script = self.root / "cli-check.sh"
        script.write_text(
            'source "../scripts/load_secrets.sh" || exit $?\n'
            '[ "$AWS_PAGER" = original-pager ] && [ "$AWS_MAX_ATTEMPTS" = 8 ] && [ "$AWS_RETRY_MODE" = adaptive ]\n'
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        for call in self.commands():
            args = call["args"]
            self.assertEqual(args[args.index("--cli-connect-timeout") + 1], "10")
            self.assertEqual(args[args.index("--cli-read-timeout") + 1], "30")

    def test_loader_requires_sourcing_instead_of_silently_discarding_exports(self):
        self.stub_aws()
        result = self.run_script(self.root / "scripts/load_secrets.sh")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Source this script", result.stderr)
        self.assertEqual(self.commands(), [])

    def test_development_certificate_has_localhost_subject_alternative_names(self):
        script = self.copy_script("generate-ssl.sh")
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

    def test_deploy_config_failure_prevents_build(self):
        (self.root / "load_secrets.sh").write_text(
            "export DOMAIN=synthetic.example.test\n"
        )
        self.environment["BMH_FAIL_COMMAND"] = "config --quiet"
        result = self.run_script(self.root / "scripts/quick_update.sh")
        self.assertEqual(result.returncode, 19, result.stderr)
        self.assertFalse(any("build" in item["args"] for item in self.commands()))

    def test_admin_command_preserves_arguments_and_failure(self):
        script = self.copy_script("create_admin_safe.sh")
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
        script = self.copy_script("create_admin_safe.sh")
        (self.root / ".deploy").mkdir()
        (self.root / ".deploy/active").write_text("release1 bmh-app:release1 app-release1\n")
        self.environment["BMH_EXPECT_PASSWORD"] = "Synthetic $ stdin password"
        result = self.run_script(script, "admin@example.test", "Admin Name", "123.456.789-00", "--password-stdin", input="Synthetic $ stdin password\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        call = self.commands()[-1]
        self.assertEqual(call["image"], "bmh-app:release1")
        self.assertIn("--no-deps", call["args"])
        self.assertIn("--password-stdin", call["args"])
        self.assertNotIn("--password", call["args"])
        self.assertIn("Admin user created successfully", result.stdout)

    def test_admin_missing_arguments_does_not_invoke_docker(self):
        result = self.run_script(self.copy_script("create_admin_safe.sh"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Usage:", result.stdout)
        self.assertEqual(self.commands(), [])

    def test_migration_backup_then_upgrade_and_failure_guidance(self):
        script = self.copy_script("run_migrations_safe.sh")
        self.environment.update(
            DB_ROOT_PASSWORD="synthetic-root",
            BMH_FAIL_COMMAND="scripts/init_database.py",
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertIn("Migration failed with exit code 19", result.stdout)
        self.assertIn("Inspect the failed migration", result.stdout)
        calls = [item["args"] for item in self.commands()]
        dump = next(i for i, args in enumerate(calls) if "mysqldump" in args)
        upgrade = next(
            i for i, args in enumerate(calls) if "scripts/init_database.py" in args
        )
        self.assertLess(dump, upgrade)
        self.assertEqual(len(list((self.root / "backups").glob("*.sql.gz"))), 1)
        backup = next((self.root / "backups").glob("*.sql.gz"))
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / "migrations.log").stat().st_mode & 0o777, 0o600)

    def test_invalid_or_failed_backup_never_runs_migrations(self):
        script = self.copy_script("run_migrations_safe.sh")
        self.environment["DB_ROOT_PASSWORD"] = "synthetic-root"
        for failure in ("failed", "empty", "invalid"):
            with self.subTest(failure=failure):
                self.log.unlink(missing_ok=True)
                self.environment["BMH_FAIL_COMMAND"] = (
                    "mysqldump" if failure == "failed" else "never"
                )
                self.environment["BMH_DUMP"] = (
                    "" if failure == "empty" else "not a SQL dump"
                )
                result = self.run_script(script)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse(
                    any(
                        "scripts/init_database.py" in item["args"]
                        for item in self.commands()
                    )
                )
                self.assertEqual(list((self.root / "backups").iterdir()), [])

    def test_migration_success_reports_success(self):
        self.environment["DB_ROOT_PASSWORD"] = "synthetic-root"
        result = self.run_script(self.copy_script("run_migrations_safe.sh"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Migrations completed successfully", result.stdout)

    def test_local_backup_retention_counts_legacy_and_preserves_unrelated_files(self):
        script = self.copy_script("run_migrations_safe.sh")
        directory = self.root / "backups"
        directory.mkdir()
        legacy = directory / "backup_before_migration_20200101_000001.sql"
        legacy.write_text("old restore point")
        preserved = [directory / "manual.sql", directory / "interrupted.sql.partial"]
        for path in preserved:
            path.write_text("preserve me")
        for _ in range(4):
            result = self.run_script(script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(list(directory.glob("*.sql.gz"))), 3)
        self.assertEqual(len(list(directory.glob("*.json"))), 3)
        self.assertTrue(all(path.read_text() == "preserve me" for path in preserved))
        self.assertFalse(legacy.exists())

    def test_failed_migration_retains_the_completed_backup(self):
        self.environment["BMH_FAIL_COMMAND"] = "scripts/init_database.py"
        result = self.run_script(self.copy_script("run_migrations_safe.sh"))
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertEqual(len(list((self.root / "backups").glob("*.sql.gz"))), 1)
        self.assertFalse((self.root / ".deploy/lock").exists())

    def test_empty_database_initializes_without_a_fictitious_backup(self):
        self.environment['BMH_EMPTY_DATABASE'] = '1'
        result = self.run_script(self.copy_script('run_migrations_safe.sh'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('empty-database', result.stdout)
        self.assertFalse(any('mysqldump' in c['args'] for c in self.commands()))
        self.assertTrue(any('scripts/init_database.py' in c['args'] for c in self.commands()))

    def test_s3_backup_failure_stops_migration_without_local_fallback(self):
        self.stub('aws', (ROOT / 'tests/support/backup_fake_aws.py').read_text())
        self.environment.update(BMH_BACKUP_MODE='s3', BMH_BACKUP_PARAMETER_PREFIX='/bmh/backup/prod',
                                BMH_BACKUP_PARAMETER_REGION='sa-east-1',
                                BMH_FAKE_S3=str(self.root / 'fake-s3'))
        script = self.copy_script('run_migrations_safe.sh')
        for mode in ('fail', 'manifest-fail', 'corrupt'):
            with self.subTest(mode=mode):
                self.environment['BMH_FAKE_AWS_MODE'] = mode
                self.log.unlink(missing_ok=True)
                result = self.run_script(script)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any('scripts/init_database.py' in c['args'] for c in self.commands()))
                self.assertFalse((self.root / 'backups').exists())
                self.assertFalse((self.root / '.deploy/lock').exists())
        self.environment.pop('BMH_FAKE_AWS_MODE')
        self.log.unlink(missing_ok=True)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [c['args'] for c in self.commands()]
        self.assertLess(next(i for i, c in enumerate(calls) if 'mysqldump' in c),
                        next(i for i, c in enumerate(calls) if 'scripts/init_database.py' in c))

    def test_existing_lock_blocks_standalone_migrations(self):
        lock = self.root / '.deploy/lock'
        lock.mkdir(parents=True)
        (lock / 'pid').write_text('another-owner')
        result = self.run_script(self.copy_script('run_migrations_safe.sh'))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((lock / 'pid').read_text(), 'another-owner')
        self.assertFalse(any('mysqldump' in c['args'] or 'scripts/init_database.py' in c['args']
                             for c in self.commands()))

    def test_uncertain_dump_cleanup_retains_standalone_lock(self):
        self.environment['BMH_FAIL_COMMAND'] = 'backup-cleanup'
        result = self.run_script(self.copy_script('run_migrations_safe.sh'))
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.root / '.deploy/lock/retain').exists())
        self.assertFalse(any('scripts/init_database.py' in c['args'] for c in self.commands()))

    def test_migration_selects_active_image_but_preserves_candidate_override(self):
        script = self.copy_script("run_migrations_safe.sh")
        self.environment["DB_ROOT_PASSWORD"] = "synthetic-root"
        (self.root / ".deploy").mkdir()
        (self.root / ".deploy/active").write_text("release1 bmh-app:release1 app-release1\n")
        for override in (None, "bmh-app:candidate"):
            with self.subTest(override=override):
                self.log.unlink(missing_ok=True)
                self.environment.pop("BMH_APP_IMAGE", None)
                if override:
                    self.environment["BMH_APP_IMAGE"] = override
                result = self.run_script(script)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                migration = next(c for c in self.commands() if "scripts/init_database.py" in c["args"])
                self.assertEqual(migration["image"], override or "bmh-app:release1")
                self.assertFalse(list((self.root / "backups").glob("*.partial")))

    def test_certificate_bootstrap_and_existing_renewal_preserve_symlinks(self):
        script = self.copy_script("generate-ssl.sh")
        self.stub(
            "openssl",
            """import sys
from pathlib import Path
for flag in ('-keyout', '-out'):
    Path(sys.argv[sys.argv.index(flag) + 1]).write_text('synthetic bootstrap')
""",
        )
        self.stub(
            "docker",
            """import json, os, sys
from pathlib import Path
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')
if 'certonly' in sys.argv:
    assert Path('nginx/ssl/cert.pem').is_file()
    assert Path('nginx/ssl/key.pem').is_file()
    target = Path('nginx/ssl/live/synthetic.example.test')
    target.mkdir(parents=True, exist_ok=True)
    for name in ('fullchain.pem', 'privkey.pem'):
        (target / name).write_text('synthetic issued certificate')
""",
        )
        for initialized in (False, True):
            if initialized:
                (self.root / ".deploy").mkdir()
                (self.root / ".deploy/active").write_text("r1 image:r1 active-r1\n")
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
        starts = [args for args in calls if "up" in args]
        self.assertEqual(len(starts), 2)
        self.assertNotIn("--no-deps", starts[0])
        self.assertIn("--no-deps", starts[1])
        self.assertFalse(any("restart" in args for args in calls))
        checks = [i for i, args in enumerate(calls) if args[-3:] == ["nginx", "nginx", "-t"]]
        reloads = [i for i, args in enumerate(calls) if args[-2:] == ["-s", "reload"]]
        self.assertEqual(len(checks), 2)
        self.assertEqual(len(reloads), 2)
        self.assertTrue(all(check < reload for check, reload in zip(checks, reloads)))
        self.assertIn("curl --fail https://synthetic.example.test/login", result.stdout)
        self.assertNotIn("/health", result.stdout)

    def test_development_certificate_cannot_overwrite_production_symlinks(self):
        ssl = self.root / "nginx/ssl"
        target = ssl / "live/synthetic.example.test"
        target.mkdir(parents=True)
        for link, name in (("cert.pem", "fullchain.pem"), ("key.pem", "privkey.pem")):
            (target / name).write_text("existing production certificate material")
            (ssl / link).symlink_to("live/synthetic.example.test/" + name)
        result = self.run_script(self.copy_script("generate-ssl.sh"), "dev")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("separate development checkout", result.stdout)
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
            self.copy_script("generate-ssl.sh"), "synthetic.example.test"
        )
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertFalse(any("reload" in item["args"] for item in self.commands()))
        self.assertFalse(any("restart" in item["args"] for item in self.commands()))
        self.assertNotIn("SSL setup completed", result.stdout)

    def prepare_full_deployment(self):
        script = self.copy_script("deploy_production.sh")
        self.copy_script("run_migrations_safe.sh")
        self.environment["DB_ROOT_PASSWORD"] = "synthetic-root"
        ssl = self.root / "nginx/ssl"
        ssl.mkdir(parents=True)
        for name in ("cert.pem", "key.pem"):
            (ssl / name).write_text("synthetic existing certificate")
        for name in ("aws", "curl"):
            self.stub(name, "pass\n")
        # The shared host backup command uses standard-library Python only.
        self.environment["TMUX"] = "test"
        return script

    def test_full_deploy_order_and_migration_failure_stop_success(self):
        script = self.prepare_full_deployment()
        (self.root / "load_secrets.sh").write_text(
            "export DOMAIN=synthetic.example.test\n"
        )
        self.environment["BMH_FAIL_COMMAND"] = "scripts/init_database.py"
        result = self.run_script(script)
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        calls = [item["args"] for item in self.commands()]
        calls = [args for args in calls if args[:2] != ["buildx", "stop"]]
        for earlier, later in (
            ("config", "build"),
            ("build", "stop"),
            ("stop", "scripts/init_database.py"),
        ):
            self.assertLess(
                next(i for i, a in enumerate(calls) if earlier in a),
                next(i for i, a in enumerate(calls) if later in a),
            )
        self.assertNotIn("Deployment complete!", result.stdout)
        assert not any("up" in args and "web" in args for args in calls)
        assert not any("exec" in args and "web" in args for args in calls)
        self.log.unlink()

        self.environment.pop("BMH_FAIL_COMMAND")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Deployment complete!", result.stdout)
        calls = [item["args"] for item in self.commands()]
        migration = next(
            i for i, args in enumerate(calls) if "scripts/init_database.py" in args
        )
        start_web = next(
            i for i, args in enumerate(calls) if "up" in args and "web" in args
        )
        assert migration < start_web

    def test_deploy_preserves_lock_when_container_dump_cleanup_is_uncertain(self):
        script = self.prepare_full_deployment()
        (self.root / 'load_secrets.sh').write_text('export DOMAIN=synthetic.example.test\n')
        self.environment['BMH_FAIL_COMMAND'] = 'backup-cleanup'
        result = self.run_script(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.root / '.deploy/lock/retain').exists())
        self.assertFalse(any('scripts/init_database.py' in c['args'] for c in self.commands()))

    def test_full_deploy_fetches_tracked_parameters_before_build(self):
        script = self.prepare_full_deployment()
        self.stub_aws()
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [item["args"] for item in self.commands()]
        self.assertEqual(sum("get-parameter" in args for args in calls), 7)
        last_fetch = max(i for i, args in enumerate(calls) if "get-parameter" in args)
        config = next(i for i, args in enumerate(calls) if "config" in args)
        build = next(i for i, args in enumerate(calls) if "build" in args)
        self.assertLess(last_fetch, config)
        self.assertLess(config, build)

        # Access failure cannot be mistaken for a new environment or trigger
        # parameter provisioning. It must stop before a build or startup.
        self.log.unlink()
        self.environment["BMH_FAIL_PARAMETER"] = "redis-password"
        result = self.run_script(script)
        self.assertEqual(result.returncode, 23, result.stdout + result.stderr)
        self.assertFalse(
            any(
                "build" in item["args"] or "up" in item["args"]
                for item in self.commands()
            )
        )

    def test_failed_certificate_request_never_restarts_nginx_or_claims_success(self):
        ssl = self.root / "nginx/ssl"
        ssl.mkdir(parents=True)
        for name in ("cert.pem", "key.pem"):
            (ssl / name).write_text("synthetic existing certificate")
        self.environment["BMH_FAIL_COMMAND"] = "certonly"
        result = self.run_script(
            self.copy_script("generate-ssl.sh"), "synthetic.example.test"
        )
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertFalse(any("restart" in item["args"] for item in self.commands()))
        self.assertFalse(any("reload" in item["args"] for item in self.commands()))
        self.assertNotIn("SSL setup completed", result.stdout)

    def test_compose_missing_both_commands_fails_with_useful_error(self):
        self.stub("docker", "import sys\nsys.exit(1)\n")
        script = self.root / "check.sh"
        script.write_text('source "../scripts/lib/compose.sh"\n'
                          'command() { if [ "$1" = -v ] && [ "$2" = docker-compose ]; then return 1; fi; builtin command "$@"; }\n'
                          'compose version\n')
        result = self.run_script(script)
        self.assertEqual(result.returncode, 127, result.stderr)
        self.assertIn("Docker Compose is required", result.stderr)

    def test_full_deploy_checks_public_login_without_exposing_private_health(self):
        script = self.prepare_full_deployment()
        (self.root / "load_secrets.sh").write_text(
            "export DOMAIN=synthetic.example.test\n"
        )
        self.stub(
            "curl",
            """import sys
assert sys.argv[-1] == 'https://synthetic.example.test/login', sys.argv
assert '--insecure' not in sys.argv
""",
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Deployment complete!", result.stdout)

    def test_loader_uses_parameter_store_region_from_environment_or_profile(self):
        self.stub_aws()
        script = self.root / "region-check.sh"
        script.write_text('source "../scripts/load_secrets.sh"\n')
        for explicit, default, expected in (
            (None, None, "eu-west-1"),
            (None, "eu-central-1", "eu-central-1"),
            ("us-east-2", "eu-central-1", "us-east-2"),
        ):
            self.environment.pop("AWS_REGION", None)
            self.environment.pop("AWS_DEFAULT_REGION", None)
            self.environment["BMH_CONFIGURED_REGION"] = "eu-west-1"
            if explicit:
                self.environment["AWS_REGION"] = explicit
            if default:
                self.environment["AWS_DEFAULT_REGION"] = default
            if self.log.exists():
                self.log.unlink()
            result = self.run_script(script)
            self.assertEqual(result.returncode, 0, result.stderr)
            for call in self.commands():
                args = call["args"]
                self.assertEqual(args[args.index("--region") + 1], expected)

    def test_loader_requires_region_before_requesting_parameters(self):
        self.stub_aws()
        self.environment.pop("AWS_REGION", None)
        self.environment.pop("AWS_DEFAULT_REGION", None)
        self.environment["BMH_CONFIGURED_REGION"] = ""
        script = self.root / "region-check.sh"
        script.write_text('source "../scripts/load_secrets.sh"\n')
        result = self.run_script(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Set the Parameter Store region", result.stderr)
        self.assertEqual(self.commands(), [])

    def test_update_wrapper_preserves_arguments_and_exit_status(self):
        (self.root / "scripts/deploy_production.sh").write_text(
            '#!/usr/bin/env bash\n[ "$PWD" = "' + str(self.root) + '" ] || exit 98\n'
            '[ "$1" = "argument with spaces" ] || exit 99\nexit 7\n'
        )
        result = self.run_script(
            self.root / "scripts/quick_update.sh", "argument with spaces"
        )
        self.assertEqual(result.returncode, 7)

    def test_deploy_health_or_start_failure_never_reports_success(self):
        self.prepare_full_deployment()
        (self.root / "load_secrets.sh").write_text(
            "export DOMAIN=synthetic.example.test\n"
        )
        for failure in ("up -d", "curl -f http://localhost:5000/health"):
            self.environment["BMH_FAIL_COMMAND"] = failure
            result = self.run_script(self.root / "scripts/quick_update.sh")
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Deployment complete!", result.stdout)
        self.environment.pop("BMH_FAIL_COMMAND")
        self.stub("curl", "import sys\nsys.exit(18)\n")
        result = self.run_script(self.root / "scripts/quick_update.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Deployment complete!", result.stdout)
        self.assertIn("public HTTPS login check failed", result.stderr)

    def test_unknown_deploy_mode_stops_before_any_operation(self):
        result = self.run_script(self.root / "scripts/deploy_production.sh", "--typo")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.commands(), [])

    def run_helper(self, body):
        script = self.root / "helper-check.sh"
        script.write_text(f'PROJECT_ROOT="{self.root}"\nsource "$PROJECT_ROOT/scripts/lib/production.sh"\n' + body)
        return self.run_script(script)

    def test_active_release_metadata_failure_does_not_override_selected_image(self):
        (self.root / ".deploy").mkdir()
        metadata = self.root / ".deploy/active"
        for record in ("", "release1\n", "release1 bmh-app:release1\n", "release1 bmh-app:release1 app1 unexpected\n"):
            with self.subTest(record=record):
                metadata.write_text(record)
                result = self.run_helper('export BMH_APP_IMAGE=before STATIC_FILE_VERSION=before\n'
                    'select_active_release\nstatus=$?\n'
                    '[ "$BMH_APP_IMAGE" = before ] && [ "$STATIC_FILE_VERSION" = before ] || exit 99\nexit "$status"\n')
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('Invalid active release metadata', result.stderr)
        self.assertFalse(self.commands())

    def test_malformed_or_unavailable_memory_is_rejected(self):
        memory = self.root / "memory"
        for contents in ('MemAvailable: invalid kB\n', 'MemFree: 123 kB\n', 'MemAvailable: -1 kB\n'):
            with self.subTest(contents=contents):
                memory.write_text(contents)
                result = self.run_helper(f'assert_release_memory "{memory}"\n')
                self.assertEqual(result.returncode, 1, result.stderr)
        memory.unlink()
        result = self.run_helper(f'assert_release_memory "{memory}"\n')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(self.commands())

    def test_builder_refresh_failure_stops_even_inside_a_conditional(self):
        for failure in ('buildx stop', 'buildx rm'):
            with self.subTest(failure=failure):
                self.log.unlink(missing_ok=True)
                self.environment['BMH_FAIL_COMMAND'] = failure
                result = self.run_helper(f'if prepare_release_builder bmh-synthetic "{self.root / "state"}"; then exit 0; else exit $?; fi\n')
                self.assertEqual(result.returncode, 19, result.stderr)
                self.assertFalse(any('create' in call['args'] for call in self.commands()))

    def test_invalid_disk_output_and_failed_disk_query_are_rejected(self):
        for stub in ('print("Filesystem MB Used Available Capacity Mounted")\nprint("synthetic 100 1 invalid 1% /")\n', 'import sys\nsys.exit(7)\n'):
            self.stub('df', stub)
            result = self.run_helper(f'assert_release_disk "{self.root}"\n')
            self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(self.commands())

    def test_failed_cache_prune_still_stops_only_the_private_builder(self):
        self.environment['BMH_FAIL_COMMAND'] = 'buildx prune'
        result = self.run_helper('finish_release_build bmh-synthetic\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [call['args'] for call in self.commands()]
        self.assertEqual(calls[-1], ['buildx', 'stop', 'bmh-synthetic'])
        self.assertIn('WARNING: builder cache cleanup', result.stdout + result.stderr)
        self.assertFalse(any('system' in args or 'volume' in args for args in calls))

    def test_low_memory_guard_preserves_live_workers(self):
        for available, expected in ((978 * 1024, 0), (600 * 1024, 1)):
            memory = self.root / "memory"
            memory.write_text(f"MemFree: 102400 kB\nMemAvailable: {available} kB\n")
            script = self.root / "memory-check.sh"
            script.write_text(f'PROJECT_ROOT="{self.root}"\nsource scripts/lib/production.sh\nassert_release_memory "{memory}"\n')
            result = subprocess.run(["bash", str(script)], cwd=self.root, env=self.environment, text=True, capture_output=True)
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertFalse(self.commands())

    def test_builder_limits_and_sequential_steps_are_applied(self):
        state = self.root / "state"
        script = self.root / "builder-check.sh"
        script.write_text(f'PROJECT_ROOT="{self.root}"\nsource scripts/lib/production.sh\nprepare_release_builder bmh-synthetic "{state}"\nfinish_release_build bmh-synthetic\n')
        result = subprocess.run(["bash", str(script)], cwd=self.root, env=self.environment, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [item["args"] for item in self.commands()]
        create = next(a for a in calls if a[:2] == ["buildx", "create"])
        self.assertIn("memory=512m,memory-swap=768m,cpu-period=100000,cpu-quota=50000", create)
        self.assertIn("max-parallelism = 1", (state / "buildkitd.toml").read_text())
        self.assertEqual(calls[-1], ["buildx", "stop", "bmh-synthetic"])

    def test_low_disk_stops_before_build_or_worker_changes(self):
        script = self.prepare_full_deployment()
        (self.root / "load_secrets.sh").write_text("export DOMAIN=synthetic.example.test\n")
        self.stub("df", 'print("Filesystem MB Used Available Capacity Mounted")\nprint("synthetic 10000 9999 1 99% /")\n')
        result = self.run_script(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Insufficient free disk", result.stderr)
        self.assertFalse(any("build" in item["args"] or "up" in item["args"] or "stop" in item["args"] for item in self.commands()))

    def test_s3_migration_uses_backup_defaults_without_shell_overrides(self):
        self.stub('aws', "import sys\nif 'ssm' in sys.argv:\n"
                  "    assert sys.argv[sys.argv.index('--profile') + 1] == 'bmh-app-prod'\n"
                  "    assert '--region' not in sys.argv\n" +
                  (ROOT / 'tests/support/backup_fake_aws.py').read_text())
        self.environment.update(BMH_BACKUP_MODE='s3', BMH_FAKE_S3=str(self.root / 'fake-s3'))
        for name in ('BMH_BACKUP_PARAMETER_PREFIX', 'BMH_BACKUP_PARAMETER_PROFILE',
                     'BMH_BACKUP_PARAMETER_REGION', 'BMH_BACKUP_EXPECTED_BUCKET_OWNER'):
            self.environment.pop(name, None)
        result = self.run_script(self.copy_script('run_migrations_safe.sh'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any('scripts/init_database.py' in c['args'] for c in self.commands()))
        self.assertFalse((self.root / 'backups').exists())
