"""Test-only secret adapter. Never copied into the production image.

Runs the real factory with ProductionConfig, MySQL, Redis, secure cookies and
CSRF. Only reCAPTCHA/SMTP endpoints and synthetic credentials differ.

reCAPTCHA has synthetic keys and verifies against a stand-in route below; the seed stores it as disabled, so
only a test that enables it (in the security settings) meets it.
"""

import os


def configure_test_secrets():
    if os.environ.get("BMH_DISPOSABLE_STACK") != "1":
        raise RuntimeError("Only for the disposable verification stack")
    from config import ProductionConfig

    secrets = {
        "SECRET_KEY": "synthetic-browser-secret",
        "DB_USER": "bmh_test",
        "DB_PASSWORD": "synthetic-test-user",
        "REDIS_PASSWORD": "synthetic-test-redis",
        "RECAPTCHA_SITE_KEY": "synthetic-site-key",
        "RECAPTCHA_SECRET_KEY": "synthetic-secret",
        "MAIL_SERVER": "mail",
        "MAIL_USERNAME": "synthetic",
        "MAIL_PASSWORD": "synthetic",
        "MAIL_DEFAULT_SENDER": "sender@example.test",
    }
    production_init_app = ProductionConfig.init_app

    def init_app(app):
        # Keep values the stack already passed in; fill only what is missing.
        for name, value in secrets.items():
            os.environ.setdefault(name, value)
        production_init_app(app)
        app.config.update(RECAPTCHA_VERIFY_URL="http://127.0.0.1:5000/__test__/recaptcha/siteverify", MAIL_PORT=1025)

    ProductionConfig.init_app = staticmethod(init_app)


def create_stack_migration_app():
    configure_test_secrets()
    from app.database import create_migration_app

    return create_migration_app()


def add_recaptcha_stand_in(app):
    """Answers like Google's siteverify. A token "pass:<score>:<action>:<unique>" passes with that score and action;
    any other token is invalid, and a token is accepted once (Google's timeout-or-duplicate)."""
    from flask import request
    from app.extensions import csrf

    used = set()

    @app.post("/__test__/recaptcha/siteverify")
    @csrf.exempt
    def recaptcha_siteverify():
        token = request.form.get("response", "")
        if token in used:
            return {"success": False, "error-codes": ["timeout-or-duplicate"]}
        used.add(token)
        if token.startswith("pass:"):
            _, score, action, _ = token.split(":")
            return {"success": True, "score": float(score), "action": action}
        return {"success": False, "error-codes": ["invalid-input-response"]}


def create_stack_app():
    configure_test_secrets()
    from app import create_app

    app = create_app()
    add_recaptcha_stand_in(app)
    return app
