"""Keep the production server defaults and their environment overrides stable."""

import os
import runpy
import subprocess
import sys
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
            "threads": 8,
            "raw_env": ["GUNICORN_THREADS=8"],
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
            (2, 8, "sync", 120),
        )

    def test_a_worker_that_has_just_forked_ends_on_sigterm_until_gunicorn_installs_its_own_handlers(self):
        # A new worker inherits the master's handlers, which only queue the signal in the master's bookkeeping: a SIGTERM that arrives before Gunicorn installs the
        # worker's own handlers would be lost. The hook runs in the worker right after the fork, so it is tested in a process of its own.
        code = (
            "import runpy, signal, sys\n"
            "config = runpy.run_path(sys.argv[1])\n"
            "numbers = (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT)\n"
            "for number in numbers: signal.signal(number, lambda *arguments: None)\n"
            "config['post_fork'](None, None)\n"
            "print([signal.getsignal(number) == signal.SIG_DFL for number in numbers])\n"
        )
        result = subprocess.run([sys.executable, "-c", code, str(Path(__file__).resolve().parents[2] / "gunicorn.conf.py")],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "[True, True, True]")


if __name__ == "__main__":
    unittest.main()
