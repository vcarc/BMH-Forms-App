"""Runtime permissions of the containers and the PDF browser's sandbox, read from the real files; no Docker."""
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]


def services(name):
    return yaml.safe_load((ROOT / name).read_text())["services"]


class ChromiumSandboxTests(unittest.TestCase):
    def launch_script(self, **environment):
        from subprocess import CompletedProcess

        from app.blueprints.results import pdf_utils

        captured = {}

        def fake_run(command, **kwargs):
            captured["script"] = Path(command[1]).read_text()
            return CompletedProcess(command, 1, "", "")

        with patch.dict(os.environ, environment), patch.object(subprocess, "run", fake_run):
            with self.assertRaises(Exception):
                pdf_utils.run_playwright_in_process("http://127.0.0.1:1/")
        return captured["script"]

    def test_the_browser_runs_with_its_sandbox_unless_a_dev_container_turns_it_off(self):
        os.environ.pop("BMH_CHROMIUM_SANDBOX", None)
        script = self.launch_script()
        self.assertIn("chromium_sandbox=True", script)
        for flag in ("--no-sandbox", "--disable-setuid-sandbox", "--single-process", "--no-zygote"):
            self.assertNotIn(flag, script)
        self.assertIn("chromium_sandbox=False", self.launch_script(BMH_CHROMIUM_SANDBOX="false"))

    def test_only_the_development_container_turns_the_sandbox_off(self):
        self.assertIn("BMH_CHROMIUM_SANDBOX=false", (ROOT / "docker-compose.yml").read_text())
        for name in ("docker-compose.prod.yml", "docker-compose.test.yml", "Dockerfile"):
            self.assertNotIn("BMH_CHROMIUM_SANDBOX", (ROOT / name).read_text(), name)


class ComposeHardeningTests(unittest.TestCase):
    def test_web_gets_what_the_browser_sandbox_needs_and_nothing_more(self):
        for name in ("docker-compose.prod.yml", "docker-compose.test.yml"):
            web = services(name)["web"]
            self.assertEqual(web["cap_drop"], ["ALL"], name)
            self.assertEqual(web["cap_add"], ["SYS_CHROOT"], name)
            self.assertIn("no-new-privileges:true", web["security_opt"], name)
            self.assertIn("seccomp=./deploy/seccomp/chromium.json", web["security_opt"], name)
            self.assertFalse(web.get("privileged"), name)
            self.assertNotIn("ipc", web, name)

    def test_the_scheduler_gets_no_capability_and_no_browser_profile(self):
        scheduler = services("docker-compose.prod.yml")["scheduler"]
        self.assertEqual(scheduler["cap_drop"], ["ALL"])
        self.assertNotIn("cap_add", scheduler)
        self.assertEqual(scheduler["security_opt"], ["no-new-privileges:true"])

    def test_the_data_services_run_unprivileged_with_the_capabilities_that_were_measured(self):
        compose = services("docker-compose.prod.yml")
        for name, user in (("db", "mysql"), ("redis", "redis")):
            self.assertEqual(compose[name]["user"], user, name)
            self.assertEqual(compose[name]["cap_drop"], ["ALL"], name)
            self.assertNotIn("cap_add", compose[name], name)
            self.assertEqual(compose[name]["security_opt"], ["no-new-privileges:true"], name)
        self.assertTrue(compose["redis"]["read_only"])
        phpmyadmin = compose["phpmyadmin"]
        self.assertEqual(phpmyadmin["cap_drop"], ["ALL"])
        self.assertEqual(sorted(phpmyadmin["cap_add"]), sorted(["SETUID", "SETGID", "NET_BIND_SERVICE", "CHOWN", "DAC_OVERRIDE"]))
        self.assertEqual(phpmyadmin["security_opt"], ["no-new-privileges:true"])
        self.assertFalse(phpmyadmin["ports"] if "ports" in phpmyadmin else False, "phpMyAdmin stays off the host ports")

    def test_the_seccomp_profile_denies_by_default(self):
        profile = json.loads((ROOT / "deploy/seccomp/chromium.json").read_text())
        self.assertEqual(profile["defaultAction"], "SCMP_ACT_ERRNO")
        self.assertTrue(profile["syscalls"])


if __name__ == "__main__":
    unittest.main()
