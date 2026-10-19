"""Required verification selections must not silently pass skipped checks."""

import pytest


def pytest_sessionfinish(session, exitstatus):
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter and (reporter.stats.get("skipped") or reporter.stats.get("xfailed")):
        reporter.write_sep("=", "Required verification contains skipped/xfail checks")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
