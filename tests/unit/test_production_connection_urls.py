"""Production connection URLs must preserve credentials without making network calls."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask
from flask_caching import Cache
from redis.connection import parse_url
from sqlalchemy.engine import make_url

from config import PRODUCTION_SECRETS, ProductionConfig


def secrets(**overrides):
    values = dict.fromkeys(PRODUCTION_SECRETS, "test-placeholder")
    values.update(overrides)
    return values


class TestProductionConnectionURLs(unittest.TestCase):
    def test_credentials_round_trip_through_connection_parsers(self):
        passwords = (
            "simple_password_123",
            "at@colon:slash/hash#percent%plus+ space",
            "already%40encoded",
            "unicode_á_密碼",
        )
        for password in passwords:
            with self.subTest(password_case=passwords.index(password)):
                username = "user@name:/#%+ space"
                app = SimpleNamespace(config={})

                with patch.dict(
                    os.environ,
                    secrets(DB_USER=username, DB_PASSWORD=password, REDIS_PASSWORD=password),
                    clear=True,
                ):
                    ProductionConfig.init_app(app)

                database = make_url(app.config["SQLALCHEMY_DATABASE_URI"])
                self.assertEqual(database.username, username)
                self.assertEqual(database.password, password)
                self.assertEqual(database.host, "db")
                self.assertEqual(database.port, 3306)
                self.assertEqual(database.database, "bmh_db")
                self.assertEqual(app.config["DB_PASSWORD"], password)
                self.assertEqual(app.config["REDIS_PASSWORD"], password)

                for key, index in (
                    ("CACHE_REDIS_URL", 0),
                    ("RATELIMIT_STORAGE_URI", 1),
                ):
                    redis = parse_url(app.config[key])
                    self.assertEqual(redis["username"], "bmh")
                    self.assertEqual(redis["password"], password)
                    self.assertEqual(redis["host"], "redis")
                    self.assertEqual(redis["port"], 6379)
                    self.assertEqual(redis["db"], index)

                # Exercise Flask-Caching's actual factory: CACHE_OPTIONS alone is
                # ignored for the client it creates when CACHE_REDIS_URL is set.
                configured = Flask("production-cache-contract")
                configured.config.from_object(ProductionConfig())
                configured.config.update(app.config)
                backend = Cache(configured)
                with configured.app_context():
                    options = backend.cache._read_client.connection_pool.connection_kwargs
                    self.assertEqual(options["socket_timeout"], 1)
                    self.assertEqual(options["socket_connect_timeout"], 1)

    def test_a_secret_can_come_from_a_mounted_file_which_wins_over_the_variable(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            database = os.path.join(folder, "db")
            redis = os.path.join(folder, "redis")
            with open(database, "w", encoding="utf-8") as handle:
                handle.write("from file:with@odd/chars\n")
            with open(redis, "w", encoding="utf-8") as handle:
                handle.write("redis file secret")
            app = SimpleNamespace(config={})
            environment = secrets(DB_PASSWORD="variable value")
            del environment["REDIS_PASSWORD"]
            environment.update(DB_PASSWORD_FILE=database, REDIS_PASSWORD_FILE=redis)
            with patch.dict(os.environ, environment, clear=True):
                ProductionConfig.init_app(app)
            self.assertEqual(make_url(app.config["SQLALCHEMY_DATABASE_URI"]).password, "from file:with@odd/chars")
            self.assertEqual(app.config["REDIS_PASSWORD"], "redis file secret")

    def test_an_unreadable_or_empty_secret_file_stops_startup_without_printing_a_value(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            empty = os.path.join(folder, "empty")
            open(empty, "w").close()
            for path in (os.path.join(folder, "missing"), empty):
                with self.subTest(path=os.path.basename(path)):
                    environment = secrets(DB_PASSWORD_FILE=path)
                    with patch.dict(os.environ, environment, clear=True):
                        with self.assertRaises(RuntimeError) as raised:
                            ProductionConfig.init_app(SimpleNamespace(config={}))
                    self.assertIn("DB_PASSWORD", str(raised.exception))
                    self.assertNotIn("test-placeholder", str(raised.exception))

    def test_application_configuration_never_loads_database_root_password(self):
        from flask import Flask
        from config import DevelopmentConfig

        development = Flask("development-config-test")
        development.config.from_object(DevelopmentConfig())
        self.assertNotIn("DB_ROOT_PASSWORD", development.config)

        production = Flask("production-config-test")
        production.config.from_object(ProductionConfig)

        # The root password is in .env for MySQL, but the application must never load it.
        with patch.dict(
            os.environ,
            secrets(DB_USER="bmh_user", DB_ROOT_PASSWORD="root-placeholder"),
            clear=True,
        ):
            ProductionConfig.init_app(production)

        self.assertNotIn("DB_ROOT_PASSWORD", production.config)
        self.assertEqual(
            production.config["SQLALCHEMY_DATABASE_URI"].username, "bmh_user"
        )


if __name__ == "__main__":
    unittest.main()
