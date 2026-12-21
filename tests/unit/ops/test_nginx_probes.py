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


class TestRoutingFileWrites(NginxProbeCase):
    """A routing file that cannot be written, made readable or moved into place: nothing is reloaded, no success is reported, the old file stays whole.

    The failures do not depend on file permissions (tests may run as root): the new file's name is taken by a folder, or chmod and mv fail as shell functions.
    """
    FAILURES = {
        "write": 'mkdir -p "$STATE/routing/web.conf.new"\n',
        "chmod": 'chmod() { return 1; }\n',
        "mv": 'mv() { return 1; }\n',
    }

    def run_with(self, failure, call):
        routing = self.temp / "routing"
        routing.mkdir(exist_ok=True)
        (routing / "web.conf").write_text("server before:5000;\n")
        stubs = ('dc() { echo nginx-id; }\n'
                 'for step in reload_nginx drain_nginx maintenance_page_served; do eval "$step() { echo $step >> \\"\\$TEMP/steps\\"; }"; done\n')
        result = subprocess.run(
            ["bash", "-c", f'set -euo pipefail\n. "{ROOT}/scripts/lib.sh"\nSTATE="$TEMP"\n{stubs}{self.FAILURES[failure]}'
                           f'if {call}; then echo REPORTED-SUCCESS; else echo REPORTED-FAILURE; fi'],
            env=dict(os.environ, TEMP=str(self.temp)), capture_output=True, text=True, timeout=60)
        steps = self.temp / "steps"
        return result.stdout.strip(), steps.exists(), (routing / "web.conf").read_text()

    def test_a_failed_write_never_reloads_or_reports_the_route_as_applied_or_put_back(self):
        for failure in self.FAILURES:
            for call in ("bmh_apply_maintenance_route", "bmh_restore_route 'server web-old:5000;'"):
                with self.subTest(failure=failure, call=call):
                    self.setUp()
                    self.assertEqual(self.run_with(failure, call), ("REPORTED-FAILURE", False, "server before:5000;\n"))

    def test_deploy_sh_write_upstream_fails_on_each_failed_step_and_leaves_the_old_file(self):
        # write_upstream is what select_upstream returns: a route back in a rollback (`select_upstream && reload_nginx`) never reloads after a failed write.
        upstream = subprocess.run(["sed", "-n", "/^write_upstream() {/,/^}/p", str(ROOT / "scripts/deploy.sh")], capture_output=True, text=True, check=True).stdout
        self.assertIn("write_upstream()", upstream)
        for failure in self.FAILURES:
            with self.subTest(failure=failure):
                self.setUp()
                (self.temp / "upstream.sh").write_text(upstream)
                self.assertEqual(self.run_with(failure, '{ . "$TEMP/upstream.sh" && write_upstream "server web-old:5000;" && reload_nginx; }'),
                                 ("REPORTED-FAILURE", False, "server before:5000;\n"))
        # The same function writes the route whole when nothing fails.
        self.setUp()
        (self.temp / "upstream.sh").write_text(upstream)
        self.FAILURES = {"none": ""}
        reported, reloaded, route = self.run_with("none", '{ . "$TEMP/upstream.sh" && write_upstream "server web-old:5000;" && reload_nginx; }')
        self.assertEqual((reported, reloaded), ("REPORTED-SUCCESS", True))
        self.assertTrue(route.endswith("server web-old:5000;\n"))

    def test_the_routes_are_written_whole_when_nothing_fails(self):
        for call, route in (("bmh_apply_maintenance_route", "server 127.0.0.1:5000;\n"), ("bmh_restore_route 'server web-old:5000;'", "server web-old:5000;\n")):
            with self.subTest(call=call):
                self.setUp()
                self.FAILURES = {"none": ""}
                self.assertEqual(self.run_with("none", call), ("REPORTED-SUCCESS", True, route))
                self.assertFalse((self.temp / "routing/web.conf.new").exists())


if __name__ == "__main__":
    unittest.main()
