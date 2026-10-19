"""Test-only secret-provider adapter. Never copied into the production image.

Runs the real factory with ProductionConfig, MySQL, Redis, secure cookies and
CSRF. Only AWS/reCAPTCHA/SMTP endpoints and synthetic credentials differ.
"""

import os


def configure_test_secrets():
    if os.environ.get("BMH_DISPOSABLE_STACK") != "1":
        raise RuntimeError("Only for the disposable verification stack")
    import app.parameter_store as parameters

    parameters.load_secrets = lambda: {
        "SECRET_KEY": "synthetic-browser-secret",
        "DB_USER": "bmh_test",
        "DB_PASSWORD": "synthetic-test-user",
        "REDIS_PASSWORD": "synthetic-test-redis",
        "RECAPTCHA_SITE_KEY": "",
        "RECAPTCHA_SECRET_KEY": "",
        "MAIL_SERVER": "mail",
        "MAIL_PORT": 1025,
        "MAIL_USERNAME": "synthetic",
        "MAIL_PASSWORD": "synthetic",
        "MAIL_DEFAULT_SENDER": "sender@example.test",
    }


def create_stack_migration_app():
    configure_test_secrets()
    from app.database import create_migration_app

    return create_migration_app()


def create_stack_app():
    configure_test_secrets()
    from app import create_app

    return create_app()
