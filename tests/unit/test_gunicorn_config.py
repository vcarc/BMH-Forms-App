"""Keep the production server defaults and their environment overrides stable."""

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

    def test_defaults(self):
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

    def test_environment_overrides_and_empty_values_fall_back_to_defaults(self):
        config = self.load_config(
            GUNICORN_WORKERS="3",
            GUNICORN_THREADS="4",
            GUNICORN_WORKER_CLASS="gthread",
            GUNICORN_TIMEOUT="180",
        )
        self.assertEqual(
            (config["workers"], config["threads"], config["worker_class"], config["timeout"]),
            (3, 4, "gthread", 180),
        )

        # An empty value, such as `GUNICORN_WORKERS=` in an env file, also means the default.
        config = self.load_config(
            GUNICORN_WORKERS="",
            GUNICORN_THREADS="",
            GUNICORN_WORKER_CLASS="",
            GUNICORN_TIMEOUT="",
        )
        self.assertEqual(
            (config["workers"], config["threads"], config["worker_class"], config["timeout"]),
            (2, 2, "sync", 120),
        )


if __name__ == "__main__":
    unittest.main()
