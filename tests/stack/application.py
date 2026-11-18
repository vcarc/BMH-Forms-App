"""Test-only secret adapter. Never copied into the production image.

Runs the real factory with ProductionConfig, MySQL, Redis, secure cookies and
CSRF. Only reCAPTCHA/SMTP endpoints and synthetic credentials differ.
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
        # Production requires a value; the stack then turns reCAPTCHA off below.
        "RECAPTCHA_SITE_KEY": "synthetic",
        "RECAPTCHA_SECRET_KEY": "synthetic",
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
        app.config.update(RECAPTCHA_SITE_KEY="", RECAPTCHA_SECRET_KEY="", MAIL_PORT=1025)

    ProductionConfig.init_app = staticmethod(init_app)


def create_stack_migration_app():
    configure_test_secrets()
    from app.database import create_migration_app

    return create_migration_app()


def create_stack_app():
    configure_test_secrets()
    from app import create_app

    return create_app()
