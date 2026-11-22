"""Render Compose with synthetic variables; no daemon, services or AWS access.

BMH_TEST_COMPOSE_CONFIG=1 python3 -m unittest tests.integration.infrastructure.test_compose_startup -v
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[3]
# What Compose must hand the app besides DB_USER, DB_PASSWORD and REDIS_PASSWORD. Kept here, not imported from
# config.py, so this check stays independent of the app and runs without its dependencies.
APP_SECRETS = (
    "SECRET_KEY",
    "RECAPTCHA_SITE_KEY",
    "RECAPTCHA_SECRET_KEY",
    "MAIL_SERVER",
    "MAIL_USERNAME",
    "MAIL_PASSWORD",
    "MAIL_DEFAULT_SENDER",
)


@unittest.skipUnless(
    os.getenv("BMH_TEST_COMPOSE_CONFIG") == "1", "Requires host Compose CLI"
)
class TestComposeStartup(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bmh-compose-config-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("docker-compose.yml", "docker-compose.prod.yml", "versions.env"):
            shutil.copy(ROOT / name, self.root / name)
        shutil.copy(ROOT / ".env.example", self.root / ".env")
        (self.root / "empty.env").write_text("")
        self.environment = dict(os.environ)
        self.environment.update(line.split('=', 1) for line in (ROOT / 'versions.env').read_text().splitlines() if line and not line.startswith('#'))
        for name in (
            "DOMAIN",
            "DB_ROOT_PASSWORD",
            "DB_PASSWORD",
            "DB_USER",
            "REDIS_PASSWORD",
            "COMPOSE_FILE",
            *APP_SECRETS,
        ):
            self.environment.pop(name, None)
        self.environment.update(
            DOMAIN="synthetic.example.test",
            DB_ROOT_PASSWORD="synthetic-root",
            DB_PASSWORD="synthetic-db",
            DB_USER="bmh_user",
            REDIS_PASSWORD="synthetic @:/#%+ $password",
            **dict.fromkeys(APP_SECRETS, "synthetic"),
        )

    def render(self, production=True):
        filename = "docker-compose.prod.yml" if production else "docker-compose.yml"
        envfile = "empty.env" if production else ".env"
        return subprocess.run(
            [
                "docker",
                "compose",
                "--project-directory",
                str(self.root),
                "--env-file",
                str(self.root / envfile),
                "-f",
                str(self.root / filename),
                "config",
                "--format",
                "json",
            ],
            env=self.environment,
            text=True,
            capture_output=True,
        )

    def services(self, production=True):
        result = self.render(production)
        self.assertEqual(result.returncode, 0, result.stderr)
        # `compose config` re-escapes every dollar for a reusable output file.
        # Undo that serialization step before comparing resolved values.
        # https://github.com/docker/compose/blob/main/cmd/compose/config.go
        return json.loads(result.stdout.replace("$$", "$"))["services"]

    def test_production_web_and_scheduler_share_safe_environment(self):
        services = self.services()
        for name in ("web", "scheduler"):
            # Host bind mounts must not hide image-owned runtime permissions.
            self.assertFalse(services[name].get("volumes"))
            environment = services[name]["environment"]
            for secret in APP_SECRETS:
                self.assertEqual(environment[secret], "synthetic")
            self.assertNotIn("DB_ROOT_PASSWORD", environment)
            self.assertNotIn("build", services[name])
        self.assertEqual(services["web"]["environment"]["SCHEDULER_ENABLED"], "false")
        self.assertEqual(
            services["scheduler"]["environment"]["SCHEDULER_ENABLED"], "true"
        )
        self.assertEqual(
            services["scheduler"]["command"], ["python", "run_scheduler.py"]
        )
        for name in ("web", "scheduler", "db", "redis"):
            self.assertFalse(services[name].get("ports"))

    def test_init_process_forwards_stop_signal_for_app_only(self):
        # Without an init process, a container stopped within a second of starting ignores the
        # stop signal and is killed after its whole grace period.
        services = self.services()
        for name in ("web", "scheduler"):
            self.assertIs(services[name].get("init"), True, name)
        for name in ("db", "redis", "nginx", "phpmyadmin", "certbot"):
            self.assertNotIn("init", services[name], name)

    def test_required_host_variables_fail_before_startup(self):
        for name in ("DOMAIN", "DB_USER", "DB_ROOT_PASSWORD", "DB_PASSWORD", "REDIS_PASSWORD", *APP_SECRETS):
            saved = self.environment.pop(name)
            try:
                with self.subTest(name=name):
                    result = self.render()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(name, result.stderr)
            finally:
                self.environment[name] = saved

    def test_redis_password_is_one_argument(self):
        command = self.services()["redis"]["command"]
        self.assertEqual(
            command[command.index("--requirepass") + 1],
            self.environment["REDIS_PASSWORD"],
        )

    def test_local_defaults_initialize_before_web_and_capture_email(self):
        services = self.services(production=False)
        self.assertEqual(
            services["web"]["depends_on"]["init"]["condition"],
            "service_completed_successfully",
        )
        self.assertEqual(
            services["init"]["depends_on"]["db"]["condition"], "service_healthy"
        )
        self.assertEqual(services["web"]["depends_on"]["css"]["condition"], "service_healthy")
        self.assertEqual(services["web"]["environment"]["MAIL_SERVER"], "mailpit")
        self.assertEqual(services["web"]["environment"]["RECAPTCHA_BYPASS"], "true")
        self.assertEqual(services["web"]["environment"]["SCHEDULER_ENABLED"], "false")
        for name in ("nginx", "mailpit", "phpmyadmin"):
            for port in services[name]["ports"]:
                self.assertEqual(port["host_ip"], "127.0.0.1")
