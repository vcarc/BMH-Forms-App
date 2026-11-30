"""Back up a production-style database with scripts/backup.sh and restore it with scripts/restore.sh.

CI integration: real MySQL, Docker and gzip; only `aws` is a double (tests/support/fake_backup_cli.py).
Run explicitly on the Docker host; the containers it starts are disposable.
"""

import os
import json
import shutil
import tempfile
from pathlib import Path
import subprocess
import time
import unittest
import uuid

from tests.support import fake_backup_cli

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
        return self.docker("exec", "-i", self.container, "mysql", "--defaults-extra-file=/run/secrets/mysql_root_cnf",
                           "--batch", "--skip-column-names", schema, input=sql).stdout

    def start_database_like_production(self, versions):
        """MySQL as docker-compose.prod.yml runs it: its own user, no capabilities, passwords as mounted files owned by that user."""
        image = "mysql:" + versions["DB_VERSION"]
        volume = self.container + "-secrets"
        self.docker("volume", "create", volume)
        self.addCleanup(self.docker, "volume", "rm", "-f", volume)
        files = {
            "db_root_password": "synthetic-test-root", "db_password": "synthetic-test-user",
            "mysql_root_cnf": '[client]\nuser=root\npassword="synthetic-test-root"\n',
            "mysql_app_cnf": '[client]\nuser=bmh_test\npassword="synthetic-test-user"\n',
            "mysql_backup_cnf": '[client]\nuser=bmh_backup\npassword="syntheticbackuppassword0123"\n',
        }
        script = "cd /s && " + " && ".join(f"printf '%b' '{content}' > {name}" for name, content in files.items()) + \
            " && chown 999:999 * && chmod 400 *"
        self.docker("run", "--rm", "--user", "root", "--entrypoint", "sh", "-v", volume + ":/s", image, "-c", script)
        self.docker("run", "-d", "--name", self.container, "--network", "none", "--user", "mysql", "--cap-drop", "ALL",
                    "--security-opt", "no-new-privileges:true",
                    "--label", "com.docker.compose.project=" + self.container,
                    "--label", "com.docker.compose.service=db",
                    "--tmpfs", "/var/lib/mysql:uid=999,gid=999", "-v", volume + ":/run/secrets:ro",
                    "-e", "MYSQL_ROOT_PASSWORD_FILE=/run/secrets/db_root_password",
                    "-e", "MYSQL_DATABASE=bmh_db", "-e", "MYSQL_USER=bmh_test",
                    "-e", "MYSQL_PASSWORD_FILE=/run/secrets/db_password", image)
        self.addCleanup(self.docker, "rm", "-fv", self.container)

    def test_dump_restores_schema_data_sessions_and_database_objects(self):
        versions = dict(line.split('=', 1) for line in (ROOT / 'versions.env').read_text().splitlines() if line and not line.startswith('#'))
        self.container = "bmh-restore-test-" + uuid.uuid4().hex[:12]
        self.start_database_like_production(versions)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            ready = self.docker("exec", self.container, "mysql", "--defaults-extra-file=/run/secrets/mysql_app_cnf",
                                "--protocol=TCP", "-h127.0.0.1", "bmh_db", "-e", "SELECT 1", check=False)
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            self.fail("Disposable MySQL did not become ready")

        # The backup account does not exist yet in a database that was initialized without it: the deploy creates it, and a second run changes nothing.
        secrets = tempfile.TemporaryDirectory(prefix="bmh-secrets-")
        self.addCleanup(secrets.cleanup)
        (Path(secrets.name) / "db-backup-password").write_text("syntheticbackuppassword0123")
        for _ in range(2):
            accounts = subprocess.run(["bash", str(ROOT / "scripts/database-accounts.sh")], capture_output=True, text=True, timeout=60,
                                      env=dict(os.environ, BMH_DB_CONTAINER=self.container, BMH_SECRETS_DIR=secrets.name))
            self.assertEqual(accounts.returncode, 0, accounts.stderr)

        # The scripts find their state folder (.deploy) next to themselves, so they run from a throwaway copy: the restore marker and everything else
        # they write stay in a temporary folder and never touch a checkout's own .deploy. The host lock is a temporary file (the server's is made by Ansible).
        host = Path(secrets.name) / "host"
        (host / "scripts").mkdir(parents=True)
        (host / ".deploy").mkdir()
        for name in ("backup.sh", "restore.sh", "lib.sh"):
            shutil.copy(ROOT / "scripts" / name, host / "scripts" / name)
        lock = host / "host.lock"
        lock.touch()
        marker = host / ".deploy/restore-in-progress"  # what `restore.sh maintenance-on` writes; that command needs the server's Compose files and is covered by tests/unit/ops/test_backup_scripts.py

        # A fresh install has nothing to protect: a pre-migration backup of a database without tables does nothing.
        skipped = subprocess.run(["bash", str(host / "scripts/backup.sh"), "pre-migration"],
                                 env=dict(os.environ, COMPOSE_PROJECT_NAME=self.container, BMH_ENVIRONMENT="staging",
                                          BMH_BACKUP_BUCKET="unused", BMH_BACKUP_REGION="us-east-1", BMH_LOCK_FILE=str(lock)),
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(skipped.returncode, 0, skipped.stderr)
        self.assertIn("no tables", skipped.stdout)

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
        # Compare every table definition and row, including Alembic and binary sessions. As backup.sh does, leave out the GTID counter: it grows with every transaction.
        source_snapshot = self.docker("exec", self.container, "mysqldump", "--defaults-extra-file=/run/secrets/mysql_root_cnf",
            "--skip-comments", "--hex-blob", "--skip-masking-policies",
            "--skip-triggers", "--set-gtid-purged=OFF", "bmh_db").stdout

        with tempfile.TemporaryDirectory(prefix="bmh-backup-") as temporary:
            work = Path(temporary)
            (work / "bin").mkdir()
            (work / "s3").mkdir()
            fake_backup_cli.install(work / "bin", "aws")
            log = work / "log"
            base = dict(os.environ, PATH=str(work / "bin") + os.pathsep + os.environ["PATH"],
                        FAKE_LOG=str(log), FAKE_S3=str(work / "s3"), TMPDIR=str(work),
                        COMPOSE_PROJECT_NAME=self.container, BMH_ENVIRONMENT="staging",
                        BMH_BACKUP_BUCKET="synthetic-backups", BMH_BACKUP_REGION="us-east-1",
                        BMH_BACKUP_SERVER="synthetic-server", BMH_BACKUP_METRIC_REGION="us-east-1", BMH_LOCK_FILE=str(lock))

            def script(name, *args, **extra):
                return subprocess.run(["bash", str(host / "scripts" / name), *args], env={**base, **extra},
                                      capture_output=True, text=True, timeout=120)

            # Real Docker, MySQL and gzip; only S3 and CloudWatch are doubles.
            backup = script("backup.sh", "daily")
            self.assertEqual(backup.returncode, 0, backup.stderr)
            [key] = [p.relative_to(work / "s3") for p in (work / "s3").rglob("*.sql.gz")]
            self.assertRegex(str(key), r"^mysql/daily/bmh-staging-\d{4}(-\d{2}){4}-[a-f0-9]{8}\.sql\.gz$")
            calls = [json.loads(line)["args"] for line in log.read_text().splitlines()]
            self.assertEqual(len(calls), 2)
            self.assertIn("cloudwatch", calls[1])
            self.assertEqual(list(work.glob("bmh-*")), [])

            # The dump ran as bmh_backup: it can read what a dump needs and change nothing.
            for statement in ("INSERT INTO user (email, cpf, full_name) VALUES ('x@example.test', '000.000.000-00', 'X')", "DELETE FROM user",
                              "DROP TABLE restore_audit", "CREATE TABLE denied (i INT)", "CREATE USER 'denied'@'localhost'"):
                denied = self.docker("exec", self.container, "mysql", "--defaults-extra-file=/run/secrets/mysql_backup_cnf", "bmh_db", "-e", statement, check=False)
                self.assertNotEqual(denied.returncode, 0, statement)
                self.assertIn("denied", denied.stderr, statement)

            # A database that still has tables is never overwritten.
            marker.touch()
            refused = script("restore.sh", str(key), AWS_PROFILE="synthetic-restore")
            self.assertEqual(refused.returncode, 1)
            self.assertIn("not empty", refused.stderr)

            # Emptied on purpose, as an operator would after a disaster; the restore must then reproduce everything.
            self.sql("mysql", "DROP DATABASE bmh_db; CREATE DATABASE bmh_db;")
            restored = script("restore.sh", str(key), AWS_PROFILE="synthetic-restore")
            self.assertEqual(restored.returncode, 0, restored.stderr)
            after = self.docker("exec", self.container, "mysqldump", "--defaults-extra-file=/run/secrets/mysql_root_cnf",
                                "--skip-comments", "--hex-blob", "--skip-masking-policies",
                                "--skip-triggers", "--set-gtid-purged=OFF", "bmh_db").stdout
            self.assertEqual(source_snapshot, after)
            self.assertEqual(self.sql("bmh_db", "CALL restore_probe();").strip(), "routine-restored")
            self.sql("bmh_db", "INSERT INTO user (email, cpf, full_name) VALUES ('third@example.test', '111.444.777-35', 'Third synthetic user');")
            self.assertEqual(self.sql("bmh_db", "SELECT marker FROM restore_audit;").strip(), "trigger-fired")
            self.assertEqual(self.sql("bmh_db",
                "SELECT STATUS FROM information_schema.EVENTS WHERE EVENT_SCHEMA=DATABASE() AND EVENT_NAME='restore_disabled_event';").strip(), "DISABLED")
            self.assertEqual(self.sql("bmh_db", "SELECT COUNT(*) FROM user;").strip(), "2")
