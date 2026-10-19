"""Unit tests get a lightweight Flask context, without ORM or service startup."""
import pytest
from flask import Flask
from config import configure_app


@pytest.fixture
def app():
    app = Flask('unit-test')
    configure_app(app, env='testing')
    return app


@pytest.fixture(autouse=True)
def unit_app_context(app):
    with app.app_context():
        yield
