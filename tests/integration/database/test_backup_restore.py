"""Restore a production-style dump into a separate disposable MySQL schema.

Run explicitly on the Docker host; never accepts production container names/URLs.
"""

import os
from pathlib import Path
import subprocess
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[3]


@unittest.skipUnless(os.getenv("BMH_TEST_BACKUP_RESTORE") == "1", "Requires explicit disposable Docker check")
class TestBackupRestore(unittest.TestCase):
    def docker(self, *args, input=None, check=True, binary=False):
        return subprocess.run(
            ["docker", *args], input=input, capture_output=True, text=not (binary or isinstance(input, bytes)),
            check=check, timeout=90,
        )

    def sql(self, schema, sql):
        return self.docker("exec", "-i", self.container, "mysql", "-uroot",
                           "-psynthetic-test-root", "--batch", "--skip-column-names", schema,
                           input=sql).stdout

    def test_dump_restores_schema_data_sessions_and_database_objects(self):
        self.container = "bmh-restore-test-" + uuid.uuid4().hex[:12]
        self.docker("run", "-d", "--name", self.container, "--network", "none",
                    "--tmpfs", "/var/lib/mysql", "-e", "MYSQL_ROOT_PASSWORD=synthetic-test-root",
                    "-e", "MYSQL_DATABASE=bmh_db", "-e", "MYSQL_USER=bmh_test",
                    "-e", "MYSQL_PASSWORD=synthetic-test-user", "mysql:8.0")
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

        # The actual Alembic chain creates the source schema, not a SQL fixture.
        initialize = '''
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
'''
        self.docker("run", "--rm", "--network", "container:" + self.container,
                    "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/workspace",
                    "-v", str(ROOT) + ":/workspace:ro", "-w", "/workspace",
                    "bmh-verify-tools:test", "python", "-c", initialize)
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
CREATE DATABASE bmh_restore_test;
""")
        # Same dump flags used by run_migrations_safe.sh, including routines/triggers.
        dump = self.docker("exec", self.container, "mysqldump", "-uroot",
                           "-psynthetic-test-root", "--single-transaction", "--routines",
                           "--triggers", "bmh_db", binary=True).stdout
        self.assertIn(b"CREATE TABLE", dump)
        self.sql("bmh_restore_test", dump)

        # Deterministic dumps compare every table definition and stored row,
        # including Alembic's revision and the binary session payload.
        snapshots = []
        for schema in ("bmh_db", "bmh_restore_test"):
            snapshots.append(self.docker("exec", self.container, "mysqldump", "-uroot",
                             "-psynthetic-test-root", "--skip-comments", "--hex-blob",
                             "--skip-triggers", schema).stdout)
        self.assertEqual(*snapshots)
        self.assertEqual(self.sql("bmh_restore_test", "CALL restore_probe();").strip(), "routine-restored")
        self.sql("bmh_restore_test", "INSERT INTO user (email, cpf, full_name) VALUES ('second@example.test', '111.444.777-35', 'Second synthetic user');")
        self.assertEqual(self.sql("bmh_restore_test", "SELECT marker FROM restore_audit;").strip(), "trigger-fired")
        self.assertEqual(self.sql("bmh_db", "SELECT COUNT(*) FROM user;").strip(), "1")
