"""The PDF browser keeps its sandbox: what the application launches Chromium with, and where the dev switch lives; no Docker."""
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]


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


if __name__ == "__main__":
    unittest.main()
