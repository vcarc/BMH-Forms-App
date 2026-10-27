"""Restore a production-style dump into a separate disposable MySQL schema.

CI integration: real MySQL and backup/restore commands, with a fake S3 CLI.
Run explicitly on the Docker host; never accepts production container names/URLs.
"""

import os
import hashlib
import json
import sys
import tempfile
from pathlib import Path
import subprocess
import time
import unittest
import uuid

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_docker
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[3]


@unittest.skipUnless(os.getenv("BMH_TEST_BACKUP_RESTORE") == "1", "Requires explicit disposable Docker check")
class TestBackupRestore(unittest.TestCase):
    def docker(self, *args, input=None, check=True, binary=False):
        result = subprocess.run(
            ["docker", *args], input=input, capture_output=True, text=not (binary or isinstance(input, bytes)),
            check=False, timeout=90,
        )
        if check and result.returncode:
            stderr = result.stderr.decode(errors="replace") if isinstance(result.stderr, bytes) else result.stderr
            self.fail(f"Docker command failed (exit {result.returncode}):\n{stderr}")
        return result

    def sql(self, schema, sql):
        return self.docker("exec", "-i", self.container, "mysql", "-uroot",
                           "-psynthetic-test-root", "--batch", "--skip-column-names", schema,
                           input=sql).stdout

    def test_dump_restores_schema_data_sessions_and_database_objects(self):
        versions = dict(line.split('=', 1) for line in (ROOT / 'versions.env').read_text().splitlines() if line and not line.startswith('#'))
        self.container = "bmh-restore-test-" + uuid.uuid4().hex[:12]
        self.docker("run", "-d", "--name", self.container, "--network", "none",
                    "--label", "com.docker.compose.project=" + self.container,
                    "--label", "com.docker.compose.service=db",
                    "--tmpfs", "/var/lib/mysql", "-e", "MYSQL_ROOT_PASSWORD=synthetic-test-root",
                    "-e", "MYSQL_DATABASE=bmh_db", "-e", "MYSQL_USER=bmh_test",
                    "-e", "MYSQL_PASSWORD=synthetic-test-user", "mysql:" + versions["DB_VERSION"])
        self.addCleanup(self.docker, "rm", "-f", self.container)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            ready = self.docker("exec", self.container, "mysql", "-ubmh_test",
                                "-psynthetic-test-user", "bmh_db", "-e", "SELECT 1", check=False)
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            self.fail("Disposable MySQL did not become ready")

        # A fresh install has nothing to recover: establish emptiness using MySQL,
        # without pretending an empty SQL header is a usable restore point.
        with tempfile.TemporaryDirectory(prefix="bmh-empty-backup-") as empty_work:
            empty_result = subprocess.run([
                sys.executable, str(ROOT / "scripts/backup_database.py"),
                "--container", self.container, "--local-directory", str(Path(empty_work) / "backups"),
                "--state-dir", str(Path(empty_work) / "state"), "--allow-empty-database",
            ], capture_output=True, text=True, timeout=30)
            self.assertEqual(empty_result.returncode, 0, empty_result.stderr)
            self.assertEqual(json.loads(empty_result.stdout)["skipped"], "empty-database")
            self.assertFalse(list((Path(empty_work) / "backups").iterdir()))

        # The actual Alembic chain creates the source schema, not a SQL fixture.
        initialize = '''
import json
from alembic.script import ScriptDirectory
from flask import Flask
from flask_migrate import Migrate
from config import configure_app
from app.database import initialize_database, MIGRATIONS
from app.extensions import db
app = Flask("restore-test")
configure_app(app, env="testing", overrides={"SQLALCHEMY_DATABASE_URI":
    "mysql+pymysql://bmh_test:synthetic-test-user@127.0.0.1/bmh_db"})
db.init_app(app)
from app import models
Migrate(app, db, directory=MIGRATIONS)
initialize_database(app)
print("MIGRATION_HEADS=" + json.dumps(sorted(ScriptDirectory(MIGRATIONS).get_heads())))
'''
        # Recovery CI builds runtime images only and supplies the app image ID.
        # Keep the tools image as the fallback for standalone development runs.
        app_image = os.getenv("BMH_TEST_APP_IMAGE", "bmh-verify-tools:test")
        initialized = self.docker("run", "--rm", "--network", "container:" + self.container,
                    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/workspace",
                    "-v", str(ROOT) + ":/workspace:ro", "-w", "/workspace",
                    app_image, "python", "-c", initialize)
        expected_heads = json.loads(next(line.removeprefix("MIGRATION_HEADS=")
            for line in initialized.stdout.splitlines() if line.startswith("MIGRATION_HEADS=")))
        self.sql("bmh_db", """
INSERT INTO user (id, email, cpf, full_name, password_hash) VALUES
(1, 'restore@example.test', '529.982.247-25', 'Synthetic José', 'synthetic-hash');
INSERT INTO patient (id, name, email, professional_id) VALUES
(1, 'Synthetic Patient', 'patient@example.test', 1);
INSERT INTO form_result (id, form_name, form_data, result_data, user_identifier, short_id, patient_id)
VALUES (1, 'form1', '{"answer":"synthetic"}', '{"score":1}', 'patient@example.test', 'rest0001', 1);
INSERT INTO flask_sessions (session_id, data, expiry)
VALUES ('synthetic-session', UNHEX('00FF102000'), '2030-01-01');
CREATE TABLE restore_audit (marker VARCHAR(50));
CREATE TRIGGER restore_user_audit AFTER INSERT ON user FOR EACH ROW
INSERT INTO restore_audit VALUES ('trigger-fired');
CREATE PROCEDURE restore_probe() SELECT 'routine-restored';
CREATE EVENT restore_disabled_event ON SCHEDULE EVERY 1 DAY DISABLE
DO INSERT INTO restore_audit VALUES ('event-fired');
""")
        # Compare every table definition and row, including Alembic and binary sessions.
        source_snapshot = self.docker("exec", self.container, "mysqldump", "-uroot",
            "-psynthetic-test-root", "--skip-comments", "--hex-blob",
            "--skip-triggers", "bmh_db").stdout

        # Exercise the new host command end-to-end: real Docker/MySQL/gzip,
        # mocked S3 upload with server checksum confirmation, then real restore.
        with tempfile.TemporaryDirectory(prefix="bmh-s3-restore-") as temporary:
            work = Path(temporary)
            bin_dir = work / "bin"
            bin_dir.mkdir()
            aws = bin_dir / "aws"
            aws.write_text(f"#!{sys.executable}\n" +
                           (ROOT / "tests/support/fake_aws.py").read_text())
            aws.chmod(0o755)
            remote = work / "s3"
            environment = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
                               BMH_FAKE_S3=str(remote), PYTHONDONTWRITEBYTECODE="1")
            command = [
                sys.executable, str(ROOT / "scripts/backup_database.py"),
                "--compose-project", self.container, "--kind", "daily", "--bucket", "synthetic-backups",
                "--region", "us-east-1", "--profile", "synthetic-backup",
                "--state-dir", str(work / "state"), "--temporary-dir", str(work),
            ]
            result = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)
            self.assertTrue(output["backup_key"].startswith("mysql/daily/"))
            compressed = (remote / output["backup_key"]).read_bytes()
            manifest = json.loads((remote / output["manifest_key"]).read_text())
            self.assertEqual(hashlib.sha256(compressed).hexdigest(), manifest["sha256"])
            self.assertEqual(sorted(manifest["alembic_revisions"]), expected_heads)
            self.sql("bmh_db", "CREATE DATABASE bmh_s3_restore_test;")
            restore_command = [
                sys.executable, str(ROOT / "scripts/restore_database.py"),
                "--container", self.container, "--database", "bmh_s3_restore_test",
                "--confirm-target", self.container + "/bmh_s3_restore_test",
                "--bucket", "synthetic-backups", "--manifest-key", output["manifest_key"],
                "--region", "us-east-1", "--profile", "synthetic-restore",
                "--state-dir", str(work / "state"), "--temporary-dir", str(work),
            ]
            restore_result = subprocess.run(restore_command, env=environment, capture_output=True,
                                            text=True, timeout=90)
            self.assertEqual(restore_result.returncode, 0, restore_result.stderr)
            self.assertEqual(json.loads(restore_result.stdout)["status"], "restored")
            second_restore = subprocess.run(restore_command, env=environment, capture_output=True,
                                            text=True, timeout=90)
            self.assertEqual(second_restore.returncode, 1)
            self.assertIn("not empty", second_restore.stderr)
            restored = self.docker("exec", self.container, "mysqldump", "-uroot",
                                  "-psynthetic-test-root", "--skip-comments", "--hex-blob",
                                  "--skip-triggers", "bmh_s3_restore_test").stdout
            self.assertEqual(source_snapshot, restored)
            self.assertEqual(self.sql("bmh_s3_restore_test", "CALL restore_probe();").strip(),
                             "routine-restored")
            self.sql("bmh_s3_restore_test", "INSERT INTO user (email, cpf, full_name) VALUES ('third@example.test', '111.444.777-35', 'Third synthetic user');")
            self.assertEqual(self.sql("bmh_s3_restore_test", "SELECT marker FROM restore_audit;").strip(),
                             "trigger-fired")
            self.assertFalse(list(work.glob("bmh-backup-*")))
            self.assertFalse((work / "state/lock").exists())
            local_result = subprocess.run([
                sys.executable, str(ROOT / "scripts/backup_database.py"),
                "--container", self.container, "--local-directory", str(work / "local"),
                "--state-dir", str(work / "state"), "--kind", "pre-migration",
                "--allow-empty-database",
            ], env=environment, capture_output=True, text=True, timeout=90)
            self.assertEqual(local_result.returncode, 0, local_result.stderr)
            local_backup = json.loads(local_result.stdout)
            local_data = Path(local_backup["backup_file"]).read_bytes()
            local_manifest = json.loads(Path(local_backup["manifest_file"]).read_text())
            self.assertEqual(hashlib.sha256(local_data).hexdigest(), local_manifest["sha256"])
            self.sql("bmh_db", "CREATE DATABASE bmh_local_restore_test;")
            local_restore_command = [
                sys.executable, str(ROOT / "scripts/restore_database.py"),
                "--container", self.container, "--database", "bmh_local_restore_test",
                "--confirm-target", self.container + "/bmh_local_restore_test",
                "--backup-file", local_backup["backup_file"],
                "--manifest-file", local_backup["manifest_file"],
                "--state-dir", str(work / "state"), "--temporary-dir", str(work),
            ]
            local_restore_result = subprocess.run(local_restore_command, env=environment,
                                                  capture_output=True, text=True, timeout=90)
            self.assertEqual(local_restore_result.returncode, 0, local_restore_result.stderr)
            local_restored = self.docker("exec", self.container, "mysqldump", "-uroot",
                                        "-psynthetic-test-root", "--skip-comments", "--hex-blob",
                                        "--skip-triggers", "bmh_local_restore_test").stdout
            self.assertEqual(source_snapshot, local_restored)


            self.assertEqual(self.sql("bmh_s3_restore_test",
                "SELECT STATUS FROM information_schema.EVENTS WHERE EVENT_SCHEMA=DATABASE() AND EVENT_NAME='restore_disabled_event';").strip(), "DISABLED")
            self.assertEqual(self.sql("bmh_db", "SELECT COUNT(*) FROM user;").strip(), "1")
            requests_before = (remote / "requests.jsonl").read_text()

            # A consistent transaction snapshot does not cover MyISAM tables.
            self.sql("bmh_db", "CREATE TABLE unsafe_backup_fixture (id INT) ENGINE=MyISAM;")
            rejected = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=30)
            self.assertEqual(rejected.returncode, 1)
            self.assertIn("Non-InnoDB", rejected.stderr)
            self.assertEqual((remote / "requests.jsonl").read_text(), requests_before)
            self.sql("bmh_db", "DROP TABLE unsafe_backup_fixture;")

            # A client disconnect must not leave an import running remotely.
            self.sql("bmh_db", "CREATE DATABASE bmh_restore_timeout;")
            mysql_wrapper = ('#!/bin/sh\ncase " $* " in *" --binary-mode=1 "*) '
                             'echo $$ > /tmp/bmh-held-restore.pid; exec sleep 60;; esac\n'
                             'exec /usr/bin/mysql "$@"\n')
            self.docker("exec", "-i", self.container, "sh", "-ec",
                        "cat > /usr/local/bin/mysql; chmod +x /usr/local/bin/mysql", input=mysql_wrapper)
            timeout_restore = list(local_restore_command)
            timeout_restore[timeout_restore.index("--database") + 1] = "bmh_restore_timeout"
            timeout_restore[timeout_restore.index("--confirm-target") + 1] = self.container + "/bmh_restore_timeout"
            timed_import = subprocess.run(timeout_restore + ["--timeout", "2"], env=environment,
                                          capture_output=True, text=True, timeout=30)
            self.assertEqual(timed_import.returncode, 1)
            self.assertIn("timed out", timed_import.stderr)
            remote_stopped = self.docker("exec", self.container, "sh", "-ec",
                'pid=$(cat /tmp/bmh-held-restore.pid); ! kill -0 "$pid" 2>/dev/null', check=False)
            self.assertEqual(remote_stopped.returncode, 0, remote_stopped.stderr)
            self.assertFalse((work / "state/lock").exists())
            self.assertFalse(list(work.glob("bmh-restore-*")))
            self.docker("exec", self.container, "rm", "/usr/local/bin/mysql")
            # Timeout must also stop the dump inside this disposable container.
            held_dump = work / "held-dump"
            held_dump.write_text('#!/bin/sh\nprintf "%s\\n" "$$" > /tmp/bmh-held-dump.pid\nexec sleep 60\n')
            held_dump.chmod(0o755)
            self.docker("cp", str(held_dump), self.container + ":/usr/local/bin/mysqldump")
            timed_out = subprocess.run(command + ["--timeout", "2"], env=environment,
                                       capture_output=True, text=True, timeout=30)
            self.assertEqual(timed_out.returncode, 1)
            self.assertIn("timed out", timed_out.stderr)
            self.assertEqual((remote / "requests.jsonl").read_text(), requests_before)
            self.assertFalse((work / "state/lock").exists())
            self.assertFalse(list(work.glob("bmh-backup-*")))
            stopped = self.docker("exec", self.container, "sh", "-ec",
                'pid=$(cat /tmp/bmh-held-dump.pid); ! kill -0 "$pid" 2>/dev/null', check=False)
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            tracking = self.docker("exec", self.container, "sh", "-ec",
                'find /tmp -maxdepth 1 -type d -name "bmh-backup-*"').stdout
            self.assertEqual(tracking.strip(), "")
