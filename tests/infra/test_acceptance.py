"""scripts/ci/acceptance.py argument parsing and the Chromium address and certificate settings; no browser needed.

Run from the repo root with `python -m unittest discover -s tests/infra -t .`.
"""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location("acceptance", Path(__file__).resolve().parents[2] / "scripts/ci/acceptance.py")
acceptance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acceptance)

REVISION = "a" * 40
ARGS = ["--url", "https://forms.example.test", "--revision", REVISION, "--address", "203.0.113.20", "--trusted-https", "true"]


def replace(arguments, name, value):
    arguments = list(arguments)
    arguments[arguments.index(name) + 1] = value
    return arguments


class TestAcceptanceArguments(unittest.TestCase):
    def test_every_option_is_read(self):
        args = acceptance.parse_args(ARGS)
        self.assertEqual((args.url, args.revision, args.address, args.trusted_https), ("https://forms.example.test", REVISION, "203.0.113.20", True))
        self.assertIs(acceptance.parse_args(replace(ARGS, "--trusted-https", "false")).trusted_https, False)

    def test_the_address_and_the_trusted_flag_are_required_and_checked(self):
        for arguments in (ARGS[:4] + ARGS[6:], ARGS[:6],
                          replace(ARGS, "--trusted-https", "yes"), replace(ARGS, "--address", "forms.example.test"),
                          replace(ARGS, "--address", "1.2.3.4,MAP x 5.6.7.8")):
            with self.subTest(arguments=arguments), mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                acceptance.parse_args(arguments)

    def test_chromium_is_told_to_connect_to_the_address_for_the_hostname(self):
        self.assertEqual(acceptance.host_resolver_rule("forms.example.test", "203.0.113.20"), "MAP forms.example.test 203.0.113.20")

    def test_only_an_https_origin_and_a_full_revision_are_accepted(self):
        self.assertEqual(acceptance.check_target("https://forms.example.test", REVISION).hostname, "forms.example.test")
        for url, revision in (("http://forms.example.test", REVISION), ("https://forms.example.test/login", REVISION),
                              ("https://forms.example.test", "abc")):
            with self.subTest(url=url, revision=revision), self.assertRaises(ValueError):
                acceptance.check_target(url, revision)

    def test_results_go_to_the_runner_temp_folder_or_a_temporary_one(self):
        with tempfile.TemporaryDirectory() as runner_temp:
            self.assertEqual(acceptance.output_directory({"RUNNER_TEMP": runner_temp}), Path(runner_temp) / "acceptance")
        fallback = acceptance.output_directory({})
        self.addCleanup(lambda: fallback.rmdir() or fallback.parent.rmdir())
        self.assertTrue(fallback.is_dir())


class TestAcceptanceCleanup(unittest.TestCase):
    def test_a_failing_screenshot_does_not_hide_the_original_error_and_the_trace_is_still_saved(self):
        page = mock.MagicMock()
        page.goto.return_value.status = 500
        page.screenshot.side_effect = RuntimeError("screenshot failed")
        context = mock.MagicMock()
        context.new_page.return_value = page
        playwright = mock.MagicMock()
        playwright.chromium.launch.return_value.new_context.return_value = context
        sync_api = mock.MagicMock()
        sync_api.sync_playwright.return_value.__enter__.return_value = playwright
        with tempfile.TemporaryDirectory() as output, mock.patch.dict(
                "sys.modules", {"playwright": mock.MagicMock(sync_api=sync_api), "playwright.sync_api": sync_api}), \
                mock.patch("sys.stderr"):
            with self.assertRaisesRegex(AssertionError, "Login did not return 200"):
                acceptance.accept("https://forms.example.test", REVISION, "203.0.113.20", True, Path(output))
        context.tracing.stop.assert_called_once()
        self.assertIn("trace.zip", str(context.tracing.stop.call_args))
        context.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
