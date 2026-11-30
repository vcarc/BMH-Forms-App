"""Schema check exit codes and the risky-migration scan."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from sqlalchemy import text

from app import database
from app.database import (
    SchemaMissingError,
    check_database,
    main,
    risky_operations,
    validate_schema,
)
from app.extensions import db

VERSIONS = Path(database.MIGRATIONS) / "versions"
FIRST_REVISION = "25bbdd55ead1"


def upgrade_source(body, header=""):
    lines = "\n".join("    " + line for line in body.strip().splitlines())
    return (
        f"{header}\nfrom alembic import op\nimport sqlalchemy as sa\n\n\n"
        f"def upgrade():\n{lines}\n"
    )


class RiskScanTests(unittest.TestCase):
    RISKY = {
        "drop_table": "op.drop_table('a')",
        "drop_column": "op.drop_column('a', 'b')",
        "drop_index": "op.drop_index('i', 'a')",
        "drop_constraint": "op.drop_constraint('c', 'a')",
        "alter_column": "op.alter_column('a', 'b', nullable=False)",
        "rename_table": "op.rename_table('a', 'b')",
        "not_null_add": "op.add_column('a', sa.Column('b', sa.Integer(), nullable=False))",
        "op_execute": "op.execute('UPDATE a SET b = 1')",
        "conn_write": "op.get_bind().execute(text('DELETE FROM a'))",
        "batch": "with op.batch_alter_table('a') as b:\n    b.drop_column('b')",
    }
    SAFE = {
        "create_table": "op.create_table('a', sa.Column('id', sa.Integer()))",
        "create_index": "op.create_index('i', 'a', ['b'])",
        "nullable_add": "op.add_column('a', sa.Column('b', sa.Integer(), nullable=True))",
        "default_add": "op.add_column('a', sa.Column('b', sa.Integer(), nullable=False, server_default='0'))",
        "select_check": "conn = op.get_bind()\nconn.execute(text('SELECT COUNT(*) FROM a'))",
    }

    def test_risky_cases_are_found(self):
        for name, body in self.RISKY.items():
            with self.subTest(name):
                self.assertTrue(risky_operations(upgrade_source(body)))

    def test_safe_cases_pass(self):
        for name, body in self.SAFE.items():
            with self.subTest(name):
                self.assertEqual(risky_operations(upgrade_source(body)), [])

    def test_only_upgrade_is_scanned(self):
        source = upgrade_source("op.create_index('i', 'a', ['b'])")
        source += "\n\ndef downgrade():\n    op.drop_table('a')\n"
        self.assertEqual(risky_operations(source), [])

    def test_safe_reason_allows_risky_file(self):
        header = 'BMH_SAFE_REASON = "old release never reads this column"'
        source = upgrade_source(self.RISKY["drop_column"], header)
        self.assertEqual(risky_operations(source), [])

    def test_empty_reason_does_not_count(self):
        source = upgrade_source(self.RISKY["drop_column"], 'BMH_SAFE_REASON = ""')
        self.assertTrue(risky_operations(source))

    def test_every_real_migration_is_safe(self):
        files = sorted(VERSIONS.glob("*.py"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path.name):
                self.assertEqual(
                    risky_operations(path.read_text(encoding="utf-8")),
                    [],
                    f"{path.name} needs an expand-only rewrite or BMH_SAFE_REASON",
                )


class CheckExitCodeTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask("check-test")
        # A file, because main() disposes the engine and an in-memory DB would vanish.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{folder.name}/t.db"
        db.init_app(self.app)
        from app import models  # noqa: F401

        with self.app.app_context():
            db.create_all()
            db.session.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS flask_sessions (id INTEGER, session_id TEXT, "
                    "data BLOB, expiry DATETIME)"
                )
            )
            db.session.execute(
                text("CREATE TABLE alembic_version (version_num VARCHAR(32))")
            )
            db.session.commit()
        self.head = database.ScriptDirectory(database.MIGRATIONS).get_current_head()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def set_revision(self, revision):
        with self.app.app_context():
            db.session.execute(text("DELETE FROM alembic_version"))
            if revision:
                db.session.execute(
                    text("INSERT INTO alembic_version VALUES (:r)"), {"r": revision}
                )
            db.session.commit()

    def drop_a_table(self):
        with self.app.app_context():
            table = sorted(database.application_tables())[0]
            db.session.execute(text(f"DROP TABLE {table}"))
            db.session.commit()

    def test_0_up_to_date(self):
        self.set_revision(self.head)
        self.assertEqual(check_database(self.app), 0)

    def test_10_safe_pending(self):
        self.set_revision(None)
        self.assertEqual(check_database(self.app), 10)

    def test_11_risky_pending(self):
        self.set_revision(FIRST_REVISION)
        with patch.object(database, "risky_operations", return_value=["op.drop_table"]):
            self.assertEqual(check_database(self.app), 11)

    def test_12_rollback_needs_missing_table(self):
        self.set_revision(self.head)
        self.drop_a_table()
        self.assertEqual(check_database(self.app, rollback=True), 12)

    def test_rollback_accepts_newer_revision(self):
        self.set_revision("ffffffffffff")
        self.assertEqual(check_database(self.app, rollback=True), 0)
        with self.app.app_context(), db.engine.connect() as connection:
            with self.assertRaises(database.SchemaValidationError):
                validate_schema(connection)
            self.assertIsNone(validate_schema(connection, exact_head=False))

    def test_missing_table_is_a_distinct_error(self):
        self.set_revision(self.head)
        self.drop_a_table()
        with self.app.app_context(), db.engine.connect() as connection:
            with self.assertRaises(SchemaMissingError):
                validate_schema(connection, exact_head=False)

    def test_main_returns_the_code_and_1_on_error(self):
        with patch.object(database, "create_migration_app", return_value=self.app):
            self.set_revision(self.head)
            self.assertEqual(main(["--check"]), 0)
            self.set_revision(None)
            self.assertEqual(main(["--check"]), 10)
            self.set_revision("ffffffffffff")
            self.assertEqual(main(["--check"]), 13)
        with patch.object(database, "create_migration_app", side_effect=OSError("secret")):
            self.assertEqual(main(["--check"]), 1)

    def test_13_revision_unknown_is_its_own_code_and_a_plain_error_stays_1(self):
        self.set_revision("ffffffffffff")
        self.assertEqual(check_database(self.app), 13)
        self.set_revision(self.head)
        self.drop_a_table()
        with patch.object(database, "create_migration_app", return_value=self.app):
            self.assertEqual(main(["--check"]), 1)

    def test_empty_database_skips_the_risk_scan(self):
        self.set_revision(None)
        with patch.object(
            database, "risky_operations", return_value=["op.drop_table"]
        ) as scan:
            self.assertEqual(check_database(self.app), 10)
        scan.assert_not_called()

    def test_plain_run_refuses_risky_pending(self):
        self.set_revision(FIRST_REVISION)
        with patch.object(
            database, "create_migration_app", return_value=self.app
        ), patch.object(
            database, "risky_operations", return_value=["op.drop_table"]
        ), patch.object(database, "upgrade") as upgrade:
            self.assertEqual(main([]), 11)
        upgrade.assert_not_called()

    def test_allow_risky_applies_what_the_plain_run_refuses(self):
        self.set_revision(FIRST_REVISION)
        applied = lambda **kwargs: self.set_revision(self.head)
        with patch.object(
            database, "create_migration_app", return_value=self.app
        ), patch.object(
            database, "risky_operations", return_value=["op.drop_table"]
        ), patch.object(database, "upgrade", side_effect=applied) as upgrade:
            self.assertEqual(main([]), 11)
            upgrade.assert_not_called()
            self.assertEqual(main(["--allow-risky"]), 0)
            upgrade.assert_called_once()



class ModuleEntryPointTests(unittest.TestCase):
    """`python -m app.database` is how deploy.sh and the dev stack run the initializer."""

    def run_module(self, *args):
        import os
        import subprocess
        import sys

        environment = dict(os.environ, DB_HOST="127.0.0.1", DB_PORT="1")
        return subprocess.run([sys.executable, "-m", "app.database", *args], cwd=Path(database.MIGRATIONS).parent,
                              env=environment, capture_output=True, text=True, timeout=60)

    def test_a_usage_error_exits_2(self):
        result = self.run_module("--rollback")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--rollback needs --check", result.stderr)

    def test_a_failure_exits_1_without_a_stack_trace(self):
        result = self.run_module("--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Database initialization failed", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
