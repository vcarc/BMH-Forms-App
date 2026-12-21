"""lib.sh's maintenance_page_served and drain_nginx, sourced under deploy.sh's `set -euo pipefail` with their inputs stubbed.

Each input carries 1 MiB after the line that matters, more than a pipe holds: a pipe into a reader that stops at the first match (grep -q)
would kill the writer with SIGPIPE every time, and pipefail would turn that into a wrong answer.
"""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
PADDING = "".join(f"X-Padding-{n}: {'x' * 40}\r\n" for n in range(20000))


class NginxProbeCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="bmh-nginx-probe-")
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name)

    def run_lib(self, script):
        # sleep is counted, not waited for: the count says how long a probe would have waited.
        return subprocess.run(
            ["bash", "-c", f'set -euo pipefail\n. "{ROOT}/scripts/lib.sh"\nSTATE="$TEMP" DOMAIN=example.test\n'
                           f'sleep() {{ echo sleep >> "$TEMP/sleeps"; }}\n{script}'],
            env=dict(os.environ, TEMP=str(self.temp)), capture_output=True, text=True, timeout=60)

    def sleeps(self):
        path = self.temp / "sleeps"
        return len(path.read_text().splitlines()) if path.exists() else 0


class TestMaintenancePageServed(NginxProbeCase):
    def served(self, headers):
        (self.temp / "response").write_bytes(headers.encode())
        return self.run_lib('bmh_probe_public() { cp "$TEMP/response" "$1"; }\nBMH_SMOKE_ATTEMPTS=1 maintenance_page_served').returncode == 0

    def test_nginx_maintenance_page_is_recognised_even_when_retry_after_comes_before_a_long_response(self):
        self.assertTrue(self.served("HTTP/1.1 503 Service Unavailable\r\nRetry-After: 120\r\n" + PADDING))

    def test_a_response_from_the_application_is_never_taken_for_the_maintenance_page(self):
        # X-BMH-Release first, Retry-After last: only the application sends X-BMH-Release, however long the response.
        self.assertFalse(self.served("HTTP/1.1 503 Service Unavailable\r\nX-BMH-Release: abc\r\n" + PADDING + "Retry-After: 120\r\n"))
        self.assertFalse(self.served("HTTP/1.1 200 OK\r\nRetry-After: 120\r\n" + PADDING))
        self.assertFalse(self.served("HTTP/1.1 503 Service Unavailable\r\n" + PADDING))

    def test_a_failed_request_is_not_served(self):
        result = self.run_lib('bmh_probe_public() { echo "connection refused" > "$STATE/probe.error"; return 7; }\n'
                              'BMH_SMOKE_ATTEMPTS=2 maintenance_page_served')
        self.assertEqual(result.returncode, 1)
        self.assertIn("connection refused", result.stderr)


class TestDrainNginx(NginxProbeCase):
    # The old worker (111) is listed first, before many other workers, for the first two reads; then it is gone.
    WORKERS = ('worker_pids() {\n  echo read >> "$TEMP/reads"\n  [ "$(wc -l < "$TEMP/reads")" -gt 2 ] || echo 111\n  seq 200000 400000\n}\n'
               'draining_workers=111\n')

    def test_drain_waits_until_the_old_worker_is_gone_among_many_workers(self):
        result = self.run_lib(self.WORKERS + "drain_nginx")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.sleeps(), 2)

    def test_a_failure_to_list_the_workers_fails_the_drain(self):
        result = self.run_lib("worker_pids() { return 1; }\ndraining_workers=111\ndrain_nginx")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.sleeps(), 0)


class TestRouteWithNginxState(NginxProbeCase):
    """Nginx running, stopped, or its state unknown (Compose fails): only a running Nginx is reloaded, and an unknown state is a failure."""
    STUBS = ('mkdir -p "$STATE/routing"\n'
             'dc() { [ "$*" = "ps -q --status running nginx" ] || return 9; case $NGINX in up) echo nginx-id ;; down) ;; *) return 1 ;; esac; }\n'
             'for step in bmh_route_to_maintenance reload_nginx drain_nginx maintenance_page_served; do\n'
             '  eval "$step() { echo $step >> \\"\\$TEMP/steps\\"; }"\n'
             'done\n')

    def run_with(self, nginx, call):
        result = subprocess.run(
            ["bash", "-c", f'set -euo pipefail\n. "{ROOT}/scripts/lib.sh"\nSTATE="$TEMP"\n{self.STUBS}{call}'],
            env=dict(os.environ, TEMP=str(self.temp), NGINX=nginx), capture_output=True, text=True, timeout=60)
        steps = self.temp / "steps"
        done = steps.read_text().split() if steps.exists() else []
        steps.unlink(missing_ok=True)
        return result.returncode, done

    def test_closing_the_site_reloads_and_proves_only_a_running_nginx_and_fails_when_its_state_is_unknown(self):
        self.assertEqual(self.run_with("up", "bmh_apply_maintenance_route"),
                         (0, ["bmh_route_to_maintenance", "reload_nginx", "drain_nginx", "maintenance_page_served"]))
        self.assertEqual(self.run_with("down", "bmh_apply_maintenance_route"), (0, ["bmh_route_to_maintenance"]))
        self.assertEqual(self.run_with("unknown", "bmh_apply_maintenance_route"), (1, ["bmh_route_to_maintenance"]))

    def test_putting_the_route_back_reloads_only_a_running_nginx_and_fails_when_its_state_is_unknown(self):
        for nginx, expected in [("up", (0, ["reload_nginx", "drain_nginx"])), ("down", (0, [])), ("unknown", (1, []))]:
            with self.subTest(nginx=nginx):
                self.assertEqual(self.run_with(nginx, "bmh_restore_route 'server web-old:5000;'"), expected)
                self.assertEqual((self.temp / "routing/web.conf").read_text(), "server web-old:5000;\n")


if __name__ == "__main__":
    unittest.main()
