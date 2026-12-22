"""Runtime permissions of the containers, read from the real Compose files and the seccomp profile; no Docker.

Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt.
The application side (the browser's launch flags and the development switch) is in tests/unit/ops/test_chromium_sandbox.py.
"""
import json
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]


def services(name):
    return yaml.safe_load((ROOT / name).read_text())["services"]


class ComposeHardeningTests(unittest.TestCase):
    def test_web_gets_what_the_browser_sandbox_needs_and_nothing_more(self):
        for name in ("docker-compose.prod.yml", "docker-compose.test.yml"):
            web = services(name)["web"]
            self.assertEqual(web["cap_drop"], ["ALL"], name)
            self.assertEqual(web["cap_add"], ["SYS_CHROOT"], name)
            self.assertIn("no-new-privileges=true", web["security_opt"], name)
            # The production file takes the profile from the release folder (BMH_RELEASE_DIR, set by scripts/lib.sh); the test stack runs from the checkout.
            profile = "seccomp=${BMH_RELEASE_DIR:?" if name == "docker-compose.prod.yml" else "seccomp=./deploy/seccomp/chromium.json"
            self.assertTrue(any(option.startswith(profile) for option in web["security_opt"]), name)
            if name == "docker-compose.prod.yml":
                self.assertTrue(any(option.endswith("}/deploy/seccomp/chromium.json") for option in web["security_opt"]))
            self.assertFalse(web.get("privileged"), name)
            self.assertNotIn("ipc", web, name)

    def test_the_scheduler_gets_no_capability_and_no_browser_profile(self):
        scheduler = services("docker-compose.prod.yml")["scheduler"]
        self.assertEqual(scheduler["cap_drop"], ["ALL"])
        self.assertNotIn("cap_add", scheduler)
        self.assertEqual(scheduler["security_opt"], ["no-new-privileges=true"])

    def test_the_data_services_run_unprivileged_with_the_capabilities_that_were_measured(self):
        compose = services("docker-compose.prod.yml")
        for name, user in (("db", "mysql"), ("redis", "redis")):
            self.assertEqual(compose[name]["user"], user, name)
            self.assertEqual(compose[name]["cap_drop"], ["ALL"], name)
            self.assertNotIn("cap_add", compose[name], name)
            self.assertEqual(compose[name]["security_opt"], ["no-new-privileges=true"], name)
        self.assertTrue(compose["redis"]["read_only"])
        phpmyadmin = compose["phpmyadmin"]
        self.assertEqual(phpmyadmin["cap_drop"], ["ALL"])
        self.assertEqual(sorted(phpmyadmin["cap_add"]), sorted(["SETUID", "SETGID", "NET_BIND_SERVICE", "CHOWN", "DAC_OVERRIDE"]))
        self.assertEqual(phpmyadmin["security_opt"], ["no-new-privileges=true"])
        self.assertEqual(phpmyadmin["ports"], ["127.0.0.1:${PHPMYADMIN_PORT:-8081}:80"], "phpMyAdmin is published on the host's loopback only")
        for name in ("db", "redis", "web", "scheduler"):
            self.assertFalse(compose[name].get("ports"), f"{name} publishes no port")
        self.assertEqual(compose["db"]["environment"]["MYSQL_ROOT_HOST"], "localhost")

    def test_nginx_and_certbot_run_read_only_with_the_capabilities_that_were_measured(self):
        compose = services("docker-compose.prod.yml")
        nginx = compose["nginx"]
        self.assertTrue(nginx["read_only"])
        self.assertEqual(nginx["cap_drop"], ["ALL"])
        self.assertEqual(sorted(nginx["cap_add"]), ["CHOWN", "NET_BIND_SERVICE", "SETGID", "SETUID"])
        self.assertEqual(nginx["security_opt"], ["no-new-privileges=true"])
        self.assertIn("/etc/nginx/conf.d", nginx["tmpfs"])
        self.assertEqual(list(nginx["environment"]), ["DOMAIN"])
        self.assertIn("./nginx/tls:/etc/nginx/tls:ro", nginx["volumes"])
        certbot = compose["certbot"]
        self.assertEqual(certbot["profiles"], ["certificates"])
        self.assertTrue(certbot["read_only"])
        self.assertEqual(certbot["cap_drop"], ["ALL"])
        self.assertNotIn("restart", certbot)
        self.assertNotIn("command", certbot)

    def test_the_seccomp_profile_denies_by_default(self):
        profile = json.loads((ROOT / "deploy/seccomp/chromium.json").read_text())
        self.assertEqual(profile["defaultAction"], "SCMP_ACT_ERRNO")
        self.assertTrue(profile["syscalls"])



if __name__ == "__main__":
    unittest.main()
