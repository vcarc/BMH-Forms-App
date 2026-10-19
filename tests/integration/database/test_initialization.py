"""The production migration chain on empty, current and invalid schemas."""

from pathlib import Path
import os
import runpy
from unittest.mock import Mock

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from flask import Flask
from flask_migrate import Migrate, downgrade
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.engine import URL
from config import ProductionConfig

from app import database
from app.extensions import db
from config import configure_app

pytestmark = pytest.mark.skipif(
    not os.getenv("BMH_TEST_MYSQL_PORT"), reason="Requires disposable MySQL test port"
)


@pytest.fixture
def migration_app():
    # Fixed synthetic database/credentials; never accepts a production URL.
    app = Flask("schema-test")
    configure_app(
        app,
        env="testing",
        overrides={
            "SQLALCHEMY_DATABASE_URI": URL.create(
                "mysql+pymysql",
                username="bmh_test",
                password="synthetic-test-user",
                host="127.0.0.1",
                port=int(os.environ["BMH_TEST_MYSQL_PORT"]),
                database="bmh_migration_test",
            ),
            "SQLALCHEMY_ENGINE_OPTIONS": ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS,
        },
    )
    db.init_app(app)
    Migrate(app, db, directory=database.MIGRATIONS)
    with app.app_context(), db.engine.connect() as connection:
        assert (
            inspect(connection).get_table_names() == []
        ), "Refusing a nonempty test schema"
    yield app
    with app.app_context():
        db.session.remove()
        # This schema exists only in the disposable MySQL service. Remove even
        # partially migrated tables so failure tests cannot leak into other cases.
        with db.engine.begin() as connection:
            names = inspect(connection).get_table_names()
            quote = connection.dialect.identifier_preparer.quote
            connection.execute(text("SET FOREIGN_KEY_CHECKS=0"))
            for name in names:
                connection.execute(text("DROP TABLE " + quote(name)))
            connection.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        db.engine.dispose()


def test_fresh_migrations_create_all_application_columns_without_sample_data(
    migration_app,
):
    with migration_app.app_context(), db.engine.connect() as connection:
        assert inspect(connection).get_table_names() == []
    database.initialize_database(migration_app)
    with migration_app.app_context(), db.engine.connect() as connection:
        database.validate_schema(connection)
        inspector = inspect(connection)
        assert {"id", "session_id", "data", "expiry"} == {
            column["name"] for column in inspector.get_columns("flask_sessions")
        }
        assert set(database.application_tables()) <= set(inspector.get_table_names())
        for name, table in database.application_tables().items():
            assert set(table.columns.keys()) == {
                c["name"] for c in inspector.get_columns(name)
            }
            assert (
                connection.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar() == 0
            )


def test_repeat_upgrade_and_validation_preserve_existing_user_and_revision(
    migration_app,
):
    from app.models import User

    database.initialize_database(migration_app)
    with migration_app.app_context():
        user = User(
            email="preserve@example.test", full_name="Existing user", cpf="12345678901"
        )
        user.set_password("SyntheticPass123!")
        db.session.add(user)
        db.session.commit()
        expected = (user.id, user.email, user.password_hash)
        # Attribute refresh after commit opens a read transaction. Release it
        # before DDL, just as deployment stops workers before schema maintenance.
        db.session.remove()
        # Exercise a real versioned older schema, not just a no-op repeat.
        downgrade(directory=database.MIGRATIONS, revision="25bbdd55ead1")
    database.initialize_database(migration_app)
    database.initialize_database(migration_app)
    database.initialize_database(migration_app, validate_only=True)
    with migration_app.app_context():
        user = User.query.one()
        assert (user.id, user.email, user.password_hash) == expected
        with db.engine.connect() as connection:
            assert set(
                MigrationContext.configure(connection).get_current_heads()
            ) == set(ScriptDirectory(database.MIGRATIONS).get_heads())


def test_validation_of_empty_schema_does_not_create_tables(migration_app):
    with pytest.raises(database.SchemaValidationError, match="revision"):
        database.initialize_database(migration_app, validate_only=True)
    with migration_app.app_context(), db.engine.connect() as connection:
        # Alembic revision inspection itself does not bootstrap its version table.
        assert inspect(connection).get_table_names() == []


def test_existing_unversioned_tables_are_rejected_without_automatic_stamp(
    migration_app,
):
    with migration_app.app_context(), db.engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE user (id INTEGER PRIMARY KEY, marker TEXT)")
        )
        connection.execute(text("INSERT INTO user VALUES (1, 'preserve')"))
    with pytest.raises(database.SchemaValidationError, match="baseline manually"):
        database.initialize_database(migration_app)
    with migration_app.app_context(), db.engine.connect() as connection:
        assert (
            connection.execute(text("SELECT marker FROM user")).scalar() == "preserve"
        )
        assert inspect(connection).get_table_names() == ["user"]


def test_missing_application_table_fails_validation(migration_app):
    database.initialize_database(migration_app)
    with migration_app.app_context(), db.engine.begin() as connection:
        connection.execute(text("DROP TABLE result_email_log"))
    with pytest.raises(
        database.SchemaValidationError,
        match="Missing application table: result_email_log",
    ):
        database.initialize_database(migration_app, validate_only=True)


def test_missing_column_fails_validation(migration_app):
    database.initialize_database(migration_app)
    with migration_app.app_context(), db.engine.begin() as connection:
        connection.execute(text("ALTER TABLE user DROP COLUMN full_name"))
    with pytest.raises(
        database.SchemaValidationError, match="Missing columns in user: full_name"
    ):
        database.initialize_database(migration_app, validate_only=True)


@pytest.mark.parametrize("damage", ["missing-table", "missing-column"])
def test_validation_rejects_damaged_session_storage_without_recreating_it(
    migration_app, damage
):
    database.initialize_database(migration_app)
    with migration_app.app_context(), db.engine.begin() as connection:
        if damage == "missing-table":
            connection.execute(text("DROP TABLE flask_sessions"))
        else:
            connection.execute(text("ALTER TABLE flask_sessions DROP COLUMN data"))
    with pytest.raises(database.SchemaValidationError, match="flask_sessions"):
        database.initialize_database(migration_app, validate_only=True)
    with migration_app.app_context(), db.engine.connect() as connection:
        inspector = inspect(connection)
        if damage == "missing-table":
            assert not inspector.has_table("flask_sessions")
        else:
            assert "data" not in {c["name"] for c in inspector.get_columns("flask_sessions")}


def test_failed_upgrade_is_not_reported_as_success_or_repaired(
    migration_app, monkeypatch, capsys
):
    def fail(**kwargs):
        raise RuntimeError("mysql://synthetic-secret@example.test")

    monkeypatch.setattr(database, "create_migration_app", lambda: migration_app)
    monkeypatch.setattr(database, "upgrade", fail)
    assert database.main([]) == 1
    output = capsys.readouterr()
    assert "RuntimeError" in output.err
    assert "synthetic-secret" not in output.err
    assert "schema validated" not in output.out
    with migration_app.app_context(), db.engine.connect() as connection:
        assert inspect(connection).get_table_names() == []


def test_command_validate_only_has_nonzero_status_and_useful_diagnostic(
    migration_app, monkeypatch, capsys
):
    monkeypatch.setattr(database, "create_migration_app", lambda: migration_app)
    assert database.main(["--validate-only"]) == 1
    assert "revision does not match" in capsys.readouterr().err


def test_command_success(migration_app, monkeypatch, capsys):
    monkeypatch.setattr(database, "create_migration_app", lambda: migration_app)
    assert database.main([]) == 0
    assert "schema validated" in capsys.readouterr().out


def test_manual_development_command_uses_environment_configuration(
    migration_app, monkeypatch
):
    monkeypatch.setenv("APP_ENV", "development")
    # The same fixed disposable service URL, through the real development config.
    monkeypatch.setenv(
        "SQLALCHEMY_DATABASE_URI",
        migration_app.config["SQLALCHEMY_DATABASE_URI"].render_as_string(
            hide_password=False
        ),
    )
    assert database.main([]) == 0
    database.initialize_database(migration_app, validate_only=True)


def test_factory_loads_normal_configuration_without_creating_tables_or_workers(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv(
        "SQLALCHEMY_DATABASE_URI", f"sqlite:///{tmp_path / 'factory.sqlite'}"
    )
    app = database.create_migration_app()
    assert app.config["APP_ENV"] == "development"
    assert set(app.extensions) == {"sqlalchemy", "migrate"}
    with app.app_context(), db.engine.connect() as connection:
        assert inspect(connection).get_table_names() == []
    with app.app_context():
        db.engine.dispose()


def test_factory_failure_is_sanitized(monkeypatch, capsys):
    factory = Mock(side_effect=RuntimeError("synthetic-sensitive-URL"))
    monkeypatch.setattr(database, "create_migration_app", factory)
    assert database.main([]) == 1
    assert "synthetic-sensitive" not in capsys.readouterr().err


def test_unsafe_legacy_flags_are_rejected_before_initialization(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(database, "create_migration_app", factory)
    for args in (["--clear-data", "--force"], ["--force"]):
        with pytest.raises(SystemExit) as error:
            database.main(args)
        assert error.value.code == 2
    factory.assert_not_called()


def test_script_entrypoint_delegates_and_propagates_status(monkeypatch):
    root = Path(__file__).resolve().parents[3]
    command = Mock(return_value=7)
    monkeypatch.setattr(database, "main", command)
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(root / "scripts/init_database.py"), run_name="__main__")
    assert error.value.code == 7
    command.assert_called_once_with()


def test_session_storage_exists_before_workers_and_preserves_previous_sessions(
    migration_app,
):
    """A fresh release avoids worker DDL races; upgrades retain old session data."""
    revision = "7f8e9a0b1c2d"
    from flask_migrate import upgrade

    with migration_app.app_context():
        upgrade(directory=database.MIGRATIONS, revision=revision)
        with db.engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE flask_sessions (id INTEGER PRIMARY KEY AUTO_INCREMENT, session_id VARCHAR(255) UNIQUE, data BLOB, expiry DATETIME)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO flask_sessions (session_id, data) VALUES ('synthetic-existing-session', :data)"
                ),
                {"data": b"synthetic-session-data"},
            )
    database.initialize_database(migration_app)
    database.initialize_database(migration_app)
    with migration_app.app_context(), db.engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT data FROM flask_sessions WHERE session_id='synthetic-existing-session'"
                )
            ).scalar()
            == b"synthetic-session-data"
        )
