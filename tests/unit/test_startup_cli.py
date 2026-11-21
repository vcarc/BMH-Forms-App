"""Exercise Flask CLI dotenv behavior."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import click
from click.testing import CliRunner
from flask import Flask
from flask.cli import FlaskGroup

from config import PRODUCTION_SECRETS, configure_app


def test_production_flask_cli_ignores_dotenv_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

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
        {
            "APP_ENV": "production",
            "FLASK_SKIP_DOTENV": "1",
            "FLASK_DEBUG": "0",
            **dict.fromkeys(PRODUCTION_SECRETS, "synthetic-value"),
        },
        clear=True,
    ):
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
