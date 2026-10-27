"""Production secret loading with synthetic AWS responses only."""

import os
import traceback
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError, EndpointConnectionError
from flask import Flask

from app.parameter_store import load_secrets
from config import configure_app

NAMES = (
    "secret-key",
    "recaptcha-site-key",
    "recaptcha-secret-key",
    "aws-access-key",
    "aws-secret-key",
    "mail-server",
    "mail-username",
    "mail-password",
    "mail-sender",
    "db-user",
    "db-password",
    "redis-password",
)


class TestParameterStore(unittest.TestCase):
    def setUp(self):
        self.values = {f"/bmh/prod/{name}": "synthetic-value" for name in NAMES}
        self.client = Mock()
        self.client.get_parameter.side_effect = self.response
        self.factory_patch = patch("boto3.client", return_value=self.client)
        self.factory = self.factory_patch.start()
        self.addCleanup(self.factory_patch.stop)

    def response(self, *, Name, WithDecryption):
        if Name not in self.values:
            raise ClientError({"Error": {"Code": "ParameterNotFound"}}, "GetParameter")
        return {"Parameter": {"Value": self.values[Name]}}

    def test_exact_application_parameters_key_mapping_and_decryption_flags(self):
        # Different values expose swapped config keys that a shared placeholder
        # would hide. Keep this contract independent of the loader's PARAMETERS.
        parameter_keys = {
            "secret-key": "SECRET_KEY",
            "recaptcha-site-key": "RECAPTCHA_SITE_KEY",
            "recaptcha-secret-key": "RECAPTCHA_SECRET_KEY",
            "aws-access-key": "AWS_ACCESS_KEY",
            "aws-secret-key": "AWS_SECRET_KEY",
            "mail-server": "MAIL_SERVER",
            "mail-username": "MAIL_USERNAME",
            "mail-password": "MAIL_PASSWORD",
            "mail-sender": "MAIL_DEFAULT_SENDER",
            "db-user": "DB_USER",
            "db-password": "DB_PASSWORD",
            "redis-password": "REDIS_PASSWORD",
        }
        self.values = {
            f"/bmh/prod/{name}": f"synthetic-{name}" for name in parameter_keys
        }
        expected = {key: f"synthetic-{name}" for name, key in parameter_keys.items()}
        values = load_secrets()
        self.assertEqual(values, expected)
        calls = self.client.get_parameter.call_args_list
        self.assertEqual(len(calls), 12)
        self.assertEqual({c.kwargs["Name"] for c in calls}, set(self.values))
        plain = {"recaptcha-site-key", "mail-server", "mail-sender", "db-user"}
        for call in calls:
            name = call.kwargs["Name"].removeprefix("/bmh/prod/")
            self.assertEqual(call.kwargs["WithDecryption"], name not in plain)

    def test_one_client_uses_existing_credential_chain_and_bounded_requests(self):
        with patch.dict(os.environ, {"AWS_REGION": "eu-west-1"}, clear=True):
            load_secrets()
        self.factory.assert_called_once()
        self.assertEqual(self.factory.call_args.args, ("ssm",))
        kwargs = self.factory.call_args.kwargs
        self.assertEqual(set(kwargs), {"region_name", "config"})
        self.assertEqual(kwargs["region_name"], "eu-west-1")
        config = kwargs["config"]
        self.assertEqual(config.connect_timeout, 2)
        self.assertEqual(config.read_timeout, 5)
        self.assertEqual(config.retries, {"mode": "standard", "total_max_attempts": 3})

    def test_no_region_override_uses_sdk_profile_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            load_secrets()
        self.assertIsNone(self.factory.call_args.kwargs["region_name"])

    def test_aws_default_region_is_used_without_an_aws_region_override(self):
        with patch.dict(os.environ, {"AWS_DEFAULT_REGION": "ap-southeast-2"}, clear=True):
            load_secrets()
        self.assertEqual(self.factory.call_args.kwargs["region_name"], "ap-southeast-2")

    def test_missing_staging_mail_server_does_not_fall_back_to_production(self):
        self.values = {f"/bmh/staging/{name}": "synthetic-value" for name in NAMES}
        del self.values["/bmh/staging/mail-server"]
        with patch.dict(os.environ, {"BMH_ENVIRONMENT": "staging"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "/bmh/staging/mail-server"):
                load_secrets()
        self.assertTrue(all(call.kwargs["Name"].startswith("/bmh/staging/")
                            for call in self.client.get_parameter.call_args_list))

    def test_missing_mail_server_and_database_user_never_use_embedded_defaults(self):
        del self.values["/bmh/prod/mail-server"]
        del self.values["/bmh/prod/db-user"]
        with self.assertRaises(RuntimeError) as caught:
            load_secrets()
        self.assertIn("/bmh/prod/mail-server", str(caught.exception))
        self.assertIn("/bmh/prod/db-user", str(caught.exception))

    def test_each_required_parameter_is_validated(self):
        for name in NAMES:
            path = f"/bmh/prod/{name}"
            with self.subTest(name=name):
                saved = self.values.pop(path)
                try:
                    with self.assertRaisesRegex(RuntimeError, path):
                        load_secrets()
                finally:
                    self.values[path] = saved

    def test_empty_or_invalid_values_fail_including_optional_parameters(self):
        for name in (
            "secret-key",
            "db-password",
            "redis-password",
            "mail-server",
            "db-user",
        ):
            for value in ("", " \t", None, 123):
                path = f"/bmh/prod/{name}"
                with self.subTest(name=name, value=value), patch.dict(
                    self.values, {path: value}
                ):
                    with self.assertRaisesRegex(RuntimeError, path):
                        load_secrets()

    def test_multiple_missing_parameters_are_reported_without_values(self):
        del self.values["/bmh/prod/secret-key"]
        del self.values["/bmh/prod/db-password"]
        with self.assertRaises(RuntimeError) as caught:
            load_secrets()
        message = str(caught.exception)
        self.assertIn("/bmh/prod/secret-key", message)
        self.assertIn("/bmh/prod/db-password", message)
        self.assertNotIn("synthetic-value", message)

    def test_whitespace_and_special_characters_in_password_are_preserved(self):
        password = "  @:/#%+密碼  "
        self.values["/bmh/prod/db-password"] = password
        self.values["/bmh/prod/redis-password"] = password
        values = load_secrets()
        self.assertEqual(values["DB_PASSWORD"], password)
        self.assertEqual(values["REDIS_PASSWORD"], password)

    def test_access_denied_and_connection_errors_do_not_expose_sdk_details(self):
        sentinel = "secret-must-never-appear"
        errors = (
            ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": sentinel}},
                "GetParameter",
            ),
            EndpointConnectionError(endpoint_url=sentinel),
            RuntimeError(sentinel),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                self.client.get_parameter.side_effect = error
                try:
                    load_secrets()
                except RuntimeError as caught:
                    rendered = "".join(traceback.format_exception(caught))
                    self.assertIn("/bmh/prod/secret-key", rendered)
                    self.assertNotIn(sentinel, rendered)
                else:
                    self.fail("AWS failure must prevent startup")

    def test_client_initialization_failure_is_sanitized(self):
        self.factory.side_effect = RuntimeError("secret-must-never-appear")
        try:
            load_secrets()
        except RuntimeError as caught:
            rendered = "".join(traceback.format_exception(caught))
            self.assertIn("Unable to initialize Parameter Store client", rendered)
            self.assertNotIn("secret-must-never-appear", rendered)
        else:
            self.fail("Client failure must prevent startup")

    def test_failed_load_does_not_partially_apply_secrets(self):
        del self.values["/bmh/prod/redis-password"]
        app = Flask(__name__)
        with self.assertRaisesRegex(RuntimeError, "redis-password"):
            configure_app(app, env="production")
        self.assertIsNone(app.config["SECRET_KEY"])
        self.assertNotIn("DB_PASSWORD", app.config)
        self.assertNotIn("SQLALCHEMY_DATABASE_URI", app.config)

    def test_new_application_load_reads_current_values_without_stale_global_cache(self):
        first = load_secrets()
        self.values["/bmh/prod/secret-key"] = "rotated-synthetic-value"
        second = load_secrets()
        self.assertEqual(first["SECRET_KEY"], "synthetic-value")
        self.assertEqual(second["SECRET_KEY"], "rotated-synthetic-value")

    def test_staging_selects_only_its_parameters_using_production_config(self):
        self.values = {f"/bmh/staging/{name}": f"synthetic-{name}" for name in NAMES}
        with patch.dict(os.environ, {"BMH_ENVIRONMENT": "staging"}, clear=True):
            app = Flask(__name__)
            configure_app(app, env="production")
        self.assertEqual(app.config["DB_PASSWORD"], "synthetic-db-password")
        self.assertEqual({c.kwargs["Name"] for c in self.client.get_parameter.call_args_list}, set(self.values))

    def test_explicit_staging_prefix_and_missing_secret_never_fall_back_to_prod(self):
        with patch.dict(os.environ, {"SSM_PARAMETER_PREFIX": "/bmh/staging"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "/bmh/staging/secret-key"):
                load_secrets()
        self.assertTrue(self.client.get_parameter.called)
        self.assertTrue(all(c.kwargs["Name"].startswith("/bmh/staging/")
                            for c in self.client.get_parameter.call_args_list))

    def test_mismatched_environment_is_rejected_before_contacting_aws(self):
        for settings in ({"BMH_ENVIRONMENT": "staging", "SSM_PARAMETER_PREFIX": "/bmh/prod"},
                         {"SSM_PARAMETER_PREFIX": "/bmh/prod/../staging"},
                         {"BMH_ENVIRONMENT": "development"}):
            with self.subTest(settings=settings), patch.dict(os.environ, settings, clear=True):
                with self.assertRaisesRegex(RuntimeError, "parameter path"):
                    load_secrets()
        self.factory.assert_not_called()
