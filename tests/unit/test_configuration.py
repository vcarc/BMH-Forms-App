"""Configuration behavior, independent of AWS and database availability."""

import builtins
from datetime import timedelta
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from flask import Flask

from config import DevelopmentConfig, ProductionConfig, configure_app


class TestConfiguration(unittest.TestCase):
    @staticmethod
    def ssm_client(value):
        client = Mock()
        client.get_parameter.return_value = {"Parameter": {"Value": value}}
        return client

    def test_production_stays_production_when_debug_variable_is_enabled(self):
        with patch.dict(
            os.environ, {"APP_ENV": "production", "FLASK_DEBUG": "1"}, clear=True
        ), patch("boto3.client", return_value=self.ssm_client("synthetic-value")):
            app = Flask(__name__)
            configure_app(app)
        self.assertEqual(app.config["APP_ENV"], "production")
        self.assertFalse(app.debug)
        self.assertTrue(app.config["SESSION_COOKIE_SECURE"])
        self.assertEqual(
            app.config["RATELIMIT_STORAGE_URI"], "redis://:synthetic-value@redis:6379/1"
        )

    def test_missing_or_unknown_environment_fails_before_secret_loading(self):
        for environment in (None, "", "prod", "typo"):
            with self.subTest(environment=environment), patch.dict(
                os.environ, {}, clear=True
            ), patch.object(ProductionConfig, "init_app") as load:
                app = Flask(__name__)
                with self.assertRaisesRegex(RuntimeError, "APP_ENV"):
                    configure_app(app, env=environment)
                load.assert_not_called()

    def test_debug_flag_does_not_select_environment(self):
        for debug in ("0", "1"):
            with self.subTest(debug=debug), patch.dict(
                os.environ, {"APP_ENV": "testing", "FLASK_DEBUG": debug}, clear=True
            ), patch.object(ProductionConfig, "init_app") as load:
                app = Flask(__name__)
                configure_app(app)
                self.assertEqual(app.config["APP_ENV"], "testing")
                self.assertTrue(app.testing)
                self.assertFalse(app.debug)
                load.assert_not_called()

    def test_development_and_testing_do_not_import_aws(self):
        original_import = builtins.__import__

        def without_aws(name, *args, **kwargs):
            if name == "app.parameter_store" or name.split(".")[0] in (
                "boto3",
                "botocore",
            ):
                raise AssertionError("AWS import outside production")
            return original_import(name, *args, **kwargs)

        for environment in ("development", "testing"):
            with self.subTest(environment=environment), patch(
                "builtins.__import__", side_effect=without_aws
            ), patch("dotenv.load_dotenv"), patch.object(
                ProductionConfig, "init_app"
            ) as load:
                app = Flask(__name__)
                configure_app(app, env=environment)
                self.assertEqual(app.config["APP_ENV"], environment)
                load.assert_not_called()

    def test_environment_is_read_for_each_configuration_load(self):
        for region, level, enabled, zone in (
            ("eu-west-1", "WARNING", "TRUE", "UTC"),
            ("sa-east-1", "INFO", "false", "America/Sao_Paulo"),
        ):
            with self.subTest(region=region), patch.dict(
                os.environ,
                {
                    "AWS_REGION": region,
                    "LOG_LEVEL": level,
                    "LOG_MAX_BYTES": "4096",
                    "LOG_BACKUP_COUNT": "3",
                    "SCHEDULER_API_ENABLED": enabled,
                    "SCHEDULER_TIMEZONE": zone,
                },
                clear=True,
            ), patch.object(ProductionConfig, "init_app"):
                app = Flask(__name__)
                configure_app(app, env="production")
                self.assertEqual(app.config["AWS_REGION"], region)
                self.assertEqual(app.config["LOG_LEVEL"], level)
                self.assertEqual(app.config["LOG_MAX_BYTES"], 4096)
                self.assertEqual(app.config["LOG_BACKUP_COUNT"], 3)
                self.assertIs(app.config["SCHEDULER_API_ENABLED"], enabled == "TRUE")
                self.assertEqual(app.config["SCHEDULER_TIMEZONE"], zone)

    def test_development_reads_and_parses_environment_at_load_time(self):
        for value, port, tls in (
            ("first-synthetic-key", "2525", "yes"),
            ("second-synthetic-key", "1025", "false"),
        ):
            with self.subTest(value=value), patch.dict(
                os.environ,
                {
                    "SECRET_KEY": value,
                    "MAIL_PORT": port,
                    "MAIL_USE_TLS": tls,
                    "RECAPTCHA_MINIMUM_SCORE": "0.7",
                    "REDIS_URL": "redis://local-test:6379/2",
                },
                clear=True,
            ):
                settings = DevelopmentConfig()
                self.assertEqual(settings.SECRET_KEY, value)
                self.assertEqual(settings.MAIL_PORT, int(port))
                self.assertIs(settings.MAIL_USE_TLS, tls == "yes")
                self.assertEqual(settings.RECAPTCHA_MINIMUM_SCORE, 0.7)
                self.assertEqual(settings.CACHE_REDIS_URL, "redis://local-test:6379/2")

    def test_dotenv_is_loaded_only_for_development(self):
        for environment in ("development", "testing", "production"):
            with self.subTest(environment=environment), patch(
                "dotenv.load_dotenv"
            ) as dotenv, patch.object(ProductionConfig, "init_app"):
                configure_app(Flask(__name__), env=environment)
                self.assertEqual(dotenv.call_count, int(environment == "development"))

    def test_explicit_environment_and_test_override_precedence(self):
        cases = [
            ("production", None, {"SECRET_KEY": "explicit-test-key"}, "testing"),
            ("production", None, {}, "testing"),
            ("production", "testing", {"RATELIMIT_ENABLED": False}, "testing"),
            (
                "testing",
                "production",
                {"SECRET_KEY": "explicit-production-key"},
                "production",
            ),
        ]
        for surrounding, explicit, overrides, expected in cases:
            with self.subTest(
                surrounding=surrounding, explicit=explicit, overrides=overrides
            ), patch.dict(
                os.environ, {"APP_ENV": surrounding}, clear=True
            ), patch.object(
                ProductionConfig, "init_app"
            ) as load:
                app = Flask(__name__)
                configure_app(app, env=explicit, overrides=overrides)
                self.assertEqual(app.config["APP_ENV"], expected)
                self.assertIs(app.testing, expected == "testing")
                for key, value in overrides.items():
                    self.assertEqual(app.config[key], value)
                if expected == "production":
                    load.assert_called_once_with(app)
                else:
                    load.assert_not_called()

    def test_production_defaults_match_snapshot_except_external_aws_region(self):
        fixture = (
            Path(__file__).resolve().parents[1]
            / "fixtures/config/production_defaults.json"
        )
        expected = json.loads(fixture.read_text())
        # Region now comes from deployment/profile configuration, not an app default.
        expected["AWS_REGION"] = None
        with patch.dict(os.environ, {}, clear=True), patch(
            "boto3.client", return_value=self.ssm_client("synthetic-test-value")
        ):
            app = Flask(__name__)
            configure_app(app, env="production")
        actual = {key: app.config[key] for key in expected}
        actual = {
            key: value.total_seconds() if isinstance(value, timedelta) else value
            for key, value in actual.items()
        }
        self.assertEqual(actual, expected)
        # These were development-only; inheritance must not change production fallbacks.
        self.assertNotIn("DEFAULT_RATE_LIMIT_CONFIGS", app.config)
        self.assertNotIn("DEFAULT_PASSWORD_POLICY", app.config)
        # Only routes that name a limit are limited; there is no application-wide daily cap.
        self.assertNotIn("RATELIMIT_DEFAULT", app.config)

    def test_mutable_settings_are_isolated_between_applications(self):
        with patch("dotenv.load_dotenv"):
            first, second = Flask("first"), Flask("second")
            configure_app(first, env="development")
            configure_app(second, env="development")
        first.config["DEFAULT_PASSWORD_POLICY"]["min_length"] = 999
        first.config["DEFAULT_RATE_LIMIT_CONFIGS"]["login"]["delay_schedule"][5] = 999
        self.assertEqual(second.config["DEFAULT_PASSWORD_POLICY"]["min_length"], 8)
        self.assertEqual(
            second.config["DEFAULT_RATE_LIMIT_CONFIGS"]["login"]["delay_schedule"][5], 1
        )
        self.assertEqual(DevelopmentConfig.DEFAULT_PASSWORD_POLICY["min_length"], 8)
        self.assertEqual(
            DevelopmentConfig.DEFAULT_RATE_LIMIT_CONFIGS["login"]["delay_schedule"][5],
            1,
        )
        with patch.object(ProductionConfig, "init_app"):
            first, second = Flask("prod-first"), Flask("prod-second")
            configure_app(first, env="production")
            configure_app(second, env="production")
        first.config["SQLALCHEMY_ENGINE_OPTIONS"]["connect_args"]["read_timeout"] = 999
        self.assertEqual(
            second.config["SQLALCHEMY_ENGINE_OPTIONS"]["connect_args"]["read_timeout"],
            5,
        )
        self.assertEqual(
            ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS["connect_args"]["read_timeout"],
            5,
        )

    def test_factory_preserves_overrides_without_aws(self):
        from app import create_app

        with patch.dict(
            os.environ, {"APP_ENV": "production", "SCHEDULER_ENABLED": "false"}
        ), patch.object(ProductionConfig, "init_app") as load:
            app = create_app(
                {"SQLALCHEMY_DATABASE_URI": "sqlite://", "RATELIMIT_ENABLED": False}
            )
        self.assertTrue(app.testing)
        self.assertEqual(app.test_client().get("/health").status_code, 200)
        load.assert_not_called()

    def test_factory_stops_before_initializing_extensions_when_secrets_fail(self):
        import app as application

        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=True), patch(
            "app.parameter_store.load_secrets",
            side_effect=RuntimeError("Synthetic secrets unavailable"),
        ), patch.object(application.db, "init_app") as database, patch.object(
            application.cache, "init_app"
        ) as cache, patch.object(
            application, "Session"
        ) as sessions, patch.object(
            application.limiter, "init_app"
        ) as limiter, patch.object(
            application.csrf, "init_app"
        ) as csrf:
            with self.assertRaisesRegex(RuntimeError, "Synthetic secrets unavailable"):
                application.create_app()
        for initialize in (database, cache, sessions, limiter, csrf):
            initialize.assert_not_called()


def test_captcha_bypass_environment_flag_is_development_only():
    for flag, expected in (("true", True), ("false", False)):
        with patch.dict(os.environ, {"RECAPTCHA_BYPASS": flag}, clear=True):
            assert DevelopmentConfig().RECAPTCHA_BYPASS is expected
            assert ProductionConfig().RECAPTCHA_BYPASS is False


def test_seed_command_is_registered_only_for_development():
    from app.commands import register_commands

    for environment in ("development", "testing", "production"):
        app = Flask(__name__)
        app.config["APP_ENV"] = environment
        register_commands(app)
        assert ("seed-dev" in app.cli.commands) is (environment == "development")
