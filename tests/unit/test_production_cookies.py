"""Verify production cookie defaults through actual Set-Cookie headers."""

import os
import unittest
from http.cookies import SimpleCookie
from unittest.mock import patch

from flask import Flask, session
from config import ProductionConfig


class TestProductionCookies(unittest.TestCase):
    def cookie_for_environment(self, environment):
        with patch.dict(os.environ, environment, clear=True):
            config = ProductionConfig()

        app = Flask(__name__)
        app.config.from_object(config)
        app.config["SECRET_KEY"] = "cookie-regression-test-only"

        @app.route("/")
        def index():
            session["user_id"] = 1
            return "ok"

        # No init_app call: this test needs no AWS, database, or Redis access.
        response = app.test_client().get("/", base_url="https://example.test")
        self.assertEqual(response.status_code, 200)
        cookies = SimpleCookie()
        cookies.load(response.headers["Set-Cookie"])
        cookie = cookies[app.config["SESSION_COOKIE_NAME"]]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        return cookie

    def test_missing_https_setting_defaults_to_secure_cookie(self):
        self.assertTrue(self.cookie_for_environment({})["secure"])

    def test_explicit_https_keeps_secure_cookie(self):
        for value in ("true", "TRUE"):
            with self.subTest(value=value):
                self.assertTrue(
                    self.cookie_for_environment({"USE_HTTPS": value})["secure"]
                )

    def test_explicit_http_override_is_preserved(self):
        self.assertFalse(self.cookie_for_environment({"USE_HTTPS": "false"})["secure"])


if __name__ == "__main__":
    unittest.main()
