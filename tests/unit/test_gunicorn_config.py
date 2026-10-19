"""Keep production server settings compatible with the previous Docker CMD."""

import os
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch


class TestGunicornConfig(unittest.TestCase):
    def load_config(self, **environment):
        with patch.dict(os.environ, environment, clear=True):
            return runpy.run_path(
                str(Path(__file__).resolve().parents[2] / "gunicorn.conf.py")
            )

    def test_previous_defaults_are_preserved(self):
        config = self.load_config()
        expected = {
            "bind": "0.0.0.0:5000",
            "workers": 2,
            "threads": 2,
            "worker_class": "sync",
            "timeout": 120,
            "keepalive": 2,
            "max_requests": 1000,
            "max_requests_jitter": 100,
            "accesslog": "-",
            "errorlog": "-",
            "loglevel": "info",
        }
        for name, value in expected.items():
            self.assertEqual(config[name], value)

    def test_existing_environment_overrides_are_preserved(self):
        config = self.load_config(
            GUNICORN_WORKERS="3",
            GUNICORN_THREADS="4",
            GUNICORN_WORKER_CLASS="gthread",
            GUNICORN_TIMEOUT="180",
        )
        self.assertEqual(config["workers"], 3)
        self.assertEqual(config["threads"], 4)
        self.assertEqual(config["worker_class"], "gthread")
        self.assertEqual(config["timeout"], 180)

    def test_empty_environment_values_use_previous_shell_defaults(self):
        config = self.load_config(
            GUNICORN_WORKERS="",
            GUNICORN_THREADS="",
            GUNICORN_WORKER_CLASS="",
            GUNICORN_TIMEOUT="",
        )
        self.assertEqual(config["workers"], 2)
        self.assertEqual(config["threads"], 2)
        self.assertEqual(config["worker_class"], "sync")
        self.assertEqual(config["timeout"], 120)


if __name__ == "__main__":
    unittest.main()
