"""Exercise Flask CLI dotenv behavior and the legacy development launcher."""

import json
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import click
from click.testing import CliRunner
from flask import Flask
from flask.cli import FlaskGroup
import pytest

from config import configure_app


def test_production_flask_cli_ignores_dotenv_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = Mock()
    client.get_parameter.return_value = {"Parameter": {"Value": "synthetic-value"}}

    def factory():
        app = Flask(__name__)
        configure_app(app)

        @app.cli.command("inspect-environment")
        def inspect_environment():
            click.echo(
                json.dumps(
                    {
                        "environment": app.config["APP_ENV"],
                        "debug": app.debug,
                        "secure": app.config["SESSION_COOKIE_SECURE"],
                        "dotenv_marker": os.getenv("DOTENV_MARKER"),
                    }
                )
            )

        return app

    runner = CliRunner()
    with patch.dict(
        os.environ,
        {"APP_ENV": "production", "FLASK_SKIP_DOTENV": "1", "FLASK_DEBUG": "0"},
        clear=True,
    ), patch("boto3.client", return_value=client):
        for name in (".env", ".flaskenv"):
            Path(name).write_text(
                "APP_ENV=development\nFLASK_DEBUG=1\nDOTENV_MARKER=unexpected\n"
            )
        result = runner.invoke(FlaskGroup(create_app=factory), ["inspect-environment"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "environment": "production",
        "debug": False,
        "secure": True,
        "dotenv_marker": None,
    }


def test_development_loads_dotenv_after_explicit_selection(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with patch.dict(
        os.environ,
        {"APP_ENV": "development", "SECRET_KEY": "explicit-process-key"},
        clear=True,
    ):
        Path(".env").write_text("SECRET_KEY=stable-local-key\nFLASK_DEBUG=1\n")
        app = Flask(__name__)
        with patch("dotenv.main.find_dotenv", return_value=str(Path(".env").resolve())):
            configure_app(app)
    assert app.config["APP_ENV"] == "development"
    assert app.config["SECRET_KEY"] == "explicit-process-key"
    assert app.debug is True


@pytest.mark.parametrize("environment", [None, "production", "testing"])
def test_legacy_launcher_rejects_other_environments_before_loading_app(environment):
    from app.run import main

    with patch.dict(
        os.environ, {} if environment is None else {"APP_ENV": environment}, clear=True
    ), patch("app.run.create_app") as factory:
        with pytest.raises(RuntimeError, match="production uses Gunicorn"):
            main()
    factory.assert_not_called()


def test_legacy_development_launcher_respects_debug_and_startup_order():
    from app.run import main

    for debug in (False, True):
        events = []
        app = Mock(debug=debug)
        app.app_context = Mock(
            return_value=Mock(
                __enter__=Mock(side_effect=lambda: events.append("enter")),
                __exit__=Mock(side_effect=lambda *args: events.append("exit") or False),
            )
        )
        app.run.side_effect = lambda **kwargs: events.append("serve")
        with patch.dict(os.environ, {"APP_ENV": "development"}, clear=True), patch(
            "app.run.create_app", return_value=app
        ), patch("app.run.db") as db:
            db.create_all.side_effect = lambda: events.append("schema")
            main()
        assert events == ["enter", "schema", "exit", "serve"]
        db.create_all.assert_called_once_with()
        app.run.assert_called_once_with(debug=debug, host="0.0.0.0")


def test_module_entrypoint_stops_on_failed_database_setup():
    app = Mock()
    app.app_context = Mock(
        return_value=Mock(__enter__=Mock(), __exit__=Mock(return_value=False))
    )
    with patch.dict(os.environ, {"APP_ENV": "development"}, clear=True), patch(
        "app.create_app", return_value=app
    ), patch("app.db") as db, patch.dict(sys.modules):
        db.create_all.side_effect = RuntimeError("synthetic database failure")
        sys.modules.pop("app.run", None)
        with pytest.raises(RuntimeError, match="synthetic database failure"):
            runpy.run_module("app.run", run_name="__main__")
    app.run.assert_not_called()
