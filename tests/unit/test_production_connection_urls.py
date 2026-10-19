"""Production connection URLs must preserve credentials without making network calls."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flask import Flask
from flask_caching import Cache
from redis.connection import parse_url
from sqlalchemy.engine import make_url

from config import ProductionConfig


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
                parameters = {
                    "/bmh/prod/db-user": username,
                    "/bmh/prod/db-password": password,
                    "/bmh/prod/redis-password": password,
                }
                app = SimpleNamespace(config={})

                def get_parameter(name, **kwargs):
                    return parameters.get(name, "test-placeholder")

                # Exercise the real initializer without contacting SSM.
                client = Mock()
                client.get_parameter.side_effect = lambda **kwargs: {
                    "Parameter": {"Value": get_parameter(kwargs["Name"])}
                }
                with patch("boto3.client", return_value=client):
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

    def test_application_configuration_never_loads_database_root_password(self):
        from flask import Flask
        from config import DevelopmentConfig

        development = Flask("development-config-test")
        development.config.from_object(DevelopmentConfig())
        self.assertNotIn("DB_ROOT_PASSWORD", development.config)

        production = Flask("production-config-test")
        production.config.from_object(ProductionConfig)

        def get_parameter(name, **kwargs):
            self.assertNotEqual(name, "/bmh/prod/db-root-password")
            if name == "/bmh/prod/db-user":
                return "bmh_user"
            return "test-placeholder"

        client = Mock()
        client.get_parameter.side_effect = lambda **kwargs: {
            "Parameter": {"Value": get_parameter(kwargs["Name"])}
        }
        with patch("boto3.client", return_value=client):
            ProductionConfig.init_app(production)

        self.assertNotIn("DB_ROOT_PASSWORD", production.config)
        self.assertEqual(
            production.config["SQLALCHEMY_DATABASE_URI"].username, "bmh_user"
        )


if __name__ == "__main__":
    unittest.main()
