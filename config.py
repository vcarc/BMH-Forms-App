"""Flask configuration selected explicitly at application startup.

Environment values are read when a configuration instance is created.
Production secrets come from the environment, or from the file named by NAME_FILE (a mounted Docker secret), and are checked before extensions initialize.
"""

import os
from copy import deepcopy
from datetime import timedelta
from urllib.parse import quote

from sqlalchemy.engine import URL

# Deployment renders these into .env from Parameter Store; the app never reads Parameter Store itself.
PRODUCTION_SECRETS = (
    "SECRET_KEY",
    "RECAPTCHA_SITE_KEY",
    "RECAPTCHA_SECRET_KEY",
    "MAIL_SERVER",
    "MAIL_USERNAME",
    "MAIL_PASSWORD",
    "MAIL_DEFAULT_SENDER",
    "DB_USER",
    "DB_PASSWORD",
    "REDIS_PASSWORD",
)


# The Redis user the application logs in as; the server's ACL (infra/ansible/templates/redis.acl.j2) defines it and disables the default user.
REDIS_USER = "bmh"


def read_secret(name):
    """The secret NAME: the content of the file named by NAME_FILE when that is set (a mounted secret), else the variable NAME."""
    path = os.environ.get(name + "_FILE")
    if not path:
        return os.environ.get(name, "")
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().rstrip("\r\n")
    except OSError as error:
        # Name the variable and the kind of failure, never the content.
        raise RuntimeError(f"{name}_FILE cannot be read ({type(error).__name__})") from None


class BaseConfig:
    """Settings shared without changing environment-specific behavior."""

    # Only routes that name a limit are limited. Nginx limits request rates before they reach the application.
    RATELIMIT_ENABLED = True
    RECAPTCHA_VERIFY_URL = "https://www.google.com/recaptcha/api/siteverify"
    RECAPTCHA_BYPASS = False
    MAIL_USE_SSL = False
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Keep bound values (password hashes, personal data) out of exception text and SQL logs.
    SQLALCHEMY_ENGINE_OPTIONS = {"hide_parameters": True}
    SESSION_TYPE = "sqlalchemy"
    SESSION_SQLALCHEMY = None
    SESSION_PERMANENT = True
    SESSION_USE_SIGNER = True
    SESSION_SQLALCHEMY_TABLE = "flask_sessions"
    CACHE_TYPE = "RedisCache"
    FORM_LINK_EXPIRATION_HOURS = 168


class DevelopmentConfig(BaseConfig):
    RATELIMIT_STORAGE_URI = "memory://"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=24)
    CACHE_DEFAULT_TIMEOUT = 300
    CACHE_KEY_PREFIX = "bmh_dev_cache:"
    CACHE_TIMEOUT_DATABASE_MANAGER = 180
    CACHE_TIMEOUT_PATIENTS = 60
    CACHE_TIMEOUT_FORM_RESULTS = 30
    DEFAULT_RATE_LIMIT_CONFIGS = {
        "login": {
            "free_attempts": 4,
            "delay_schedule": {5: 1, 6: 3, 7: 10},
            "captcha_threshold": 5,
            "session_key": "login_attempts",
        },
        "forgot_password": {
            "free_attempts": 0,
            "delay_schedule": {1: 1, 2: 3, 3: 10},
            "captcha_threshold": 2,
            "session_key": "reset_attempts",
        },
    }

    DEFAULT_PASSWORD_POLICY = {
        "min_length": 8,
        "max_length": 128,
        "requires_uppercase": True,
        "requires_lowercase": True,
        "requires_number": True,
        "requires_special": True,
    }

    def __init__(self):
        self.SECRET_KEY = os.environ.get("SECRET_KEY") or os.urandom(32).hex()
        self.DEBUG = os.getenv("FLASK_DEBUG", "0") == "1"
        self.RECAPTCHA_SITE_KEY = os.getenv("RECAPTCHA_SITE_KEY")
        self.RECAPTCHA_SECRET_KEY = os.getenv("RECAPTCHA_SECRET_KEY")
        self.RECAPTCHA_BYPASS = os.getenv("RECAPTCHA_BYPASS", "true").lower() in (
            "true", "yes", "1",
        )
        self.RECAPTCHA_MINIMUM_SCORE = float(
            os.getenv("RECAPTCHA_MINIMUM_SCORE", "0.5")
        )
        self.MAIL_SERVER = os.getenv("MAIL_SERVER")
        self.MAIL_PORT = int(os.getenv("MAIL_PORT", 587))
        self.MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "True").lower() in (
            "true",
            "yes",
            "1",
        )
        self.MAIL_USERNAME = os.getenv("MAIL_USERNAME")
        self.MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
        self.MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER")
        self.DB_USER = os.environ.get("DB_USER")
        self.DB_PASSWORD = os.environ.get("DB_PASSWORD")
        self.SQLALCHEMY_DATABASE_URI = os.environ.get("SQLALCHEMY_DATABASE_URI")
        self.CACHE_REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")


class TestingConfig(BaseConfig):
    """Isolated defaults; real-service tests can supply connection overrides."""

    TESTING = True
    DEBUG = False
    SECRET_KEY = "synthetic-test-key"
    SESSION_COOKIE_SECURE = False
    CACHE_TYPE = "NullCache"
    RATELIMIT_STORAGE_URI = "memory://"
    WTF_CSRF_ENABLED = False


class ProductionConfig(BaseConfig):
    """Production defaults; the secrets come from the container environment."""

    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    RECAPTCHA_MINIMUM_SCORE = 0.6
    MAIL_PORT = 587
    MAIL_USE_TLS = True
    SQLALCHEMY_ENGINE_OPTIONS = {
        "hide_parameters": True,
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "pool_size": 20,
        "max_overflow": 30,
        "pool_timeout": 20,
        "connect_args": {"charset": "utf8mb4", "connect_timeout": 3, "read_timeout": 5, "write_timeout": 5},
    }

    CACHE_DEFAULT_TIMEOUT = 600
    CACHE_KEY_PREFIX = "bmh_prod_cache:"
    CACHE_TIMEOUT_DATABASE_MANAGER = 300
    CACHE_TIMEOUT_PATIENTS = 120
    CACHE_TIMEOUT_FORM_RESULTS = 60
    RATELIMIT_HEADERS_ENABLED = True
    RATELIMIT_IN_MEMORY_FALLBACK_ENABLED = True
    RATELIMIT_SWALLOW_ERRORS = True
    RATELIMIT_STORAGE_OPTIONS = {"socket_connect_timeout": 1, "socket_timeout": 1}
    DEBUG = False
    TESTING = False

    @staticmethod
    def init_app(app):
        """Apply validated production secrets before initializing extensions."""
        values = {name: read_secret(name) for name in PRODUCTION_SECRETS}
        missing = [name for name, value in values.items() if not value.strip()]
        if missing:
            raise RuntimeError("Missing or empty environment variables: " + ", ".join(missing))
        database_url = URL.create(
            "mysql+pymysql",
            username=values["DB_USER"],
            password=values["DB_PASSWORD"],
            host="db",
            port=3306,
            database="bmh_db",
        )
        encoded_redis_password = quote(values["REDIS_PASSWORD"], safe="")
        app.config.update(values)
        app.config.update(
            SQLALCHEMY_DATABASE_URI=database_url,
            # Flask-Caching 2.1 constructs its Redis client directly from this URL;
            # CACHE_OPTIONS does not reach that client's socket settings.
            CACHE_REDIS_URL=(f"redis://{REDIS_USER}:{encoded_redis_password}@redis:6379/0"
                             "?socket_connect_timeout=1&socket_timeout=1"),
            RATELIMIT_STORAGE_URI=f"redis://{REDIS_USER}:{encoded_redis_password}@redis:6379/1",
        )

    def __init__(self):
        self.USE_HTTPS = os.getenv("USE_HTTPS", "true").lower() == "true"
        self.SESSION_COOKIE_SECURE = self.USE_HTTPS
        self.LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
        self.LOG_MAX_BYTES = int(os.getenv("LOG_MAX_BYTES", "10485760"))
        self.LOG_BACKUP_COUNT = int(os.getenv("LOG_BACKUP_COUNT", "10"))
        self.SCHEDULER_API_ENABLED = (
            os.getenv("SCHEDULER_API_ENABLED", "false").lower() == "true"
        )
        self.SCHEDULER_TIMEZONE = os.getenv("SCHEDULER_TIMEZONE", "America/Sao_Paulo")


ENVIRONMENTS = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def configure_app(app, env=None, overrides=None):
    """Load configuration before extensions, preserving explicit test overrides.

    An explicit test mapping selects testing when no environment argument is
    supplied, even if the surrounding process is configured for production.
    """
    if env is None:
        env = "testing" if overrides is not None else os.getenv("APP_ENV")
    if env not in ENVIRONMENTS:
        raise RuntimeError("APP_ENV must be development, testing, or production")

    if env == "development":
        from dotenv import load_dotenv

        load_dotenv()

    config = ENVIRONMENTS[env]()
    app.config.from_mapping(
        {
            name: deepcopy(getattr(config, name))
            for name in dir(config)
            if name.isupper()
        }
    )
    app.config["APP_ENV"] = env
    if env == "production":
        config.init_app(app)
    if overrides is not None:
        app.config.update(overrides)
