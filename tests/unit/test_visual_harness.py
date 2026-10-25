"""Visual comparisons must reject unknown pages and empty captures."""

import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("visual_harness", ROOT / "tests/visual/tailwind_regression.py")
visual = importlib.util.module_from_spec(spec)
spec.loader.exec_module(visual)


class TestVisualHarness(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="bmh-visual-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_page_selection_rejects_unknown_or_empty_sets(self):
        self.assertEqual(visual.select_pages({'login': '/login', 'dashboard': '/dashboard'}, ['login']), ['login'])
        for pages, only in (({}, None), ({'login': '/login'}, ['typo'])):
            with self.assertRaises(ValueError):
                visual.select_pages(pages, only)

    def test_empty_capture_report_cannot_pass_subset_comparison(self):
        output = self.root / 'output'
        baseline = self.root / 'baseline'
        output.mkdir()
        baseline.mkdir()
        (output / 'report.json').write_text('[]')
        (baseline / 'report.json').write_text('[{"image": "login.png"}]')
        with self.assertRaisesRegex(AssertionError, 'No screenshots'):
            visual.compare_captures(output, baseline, allow_subset=True)


    def test_fixture_freezes_utc_and_local_relative_time(self):
        from datetime import datetime, timezone
        from app.services.time_service import TimeService

        with visual.fixed_visual_time():
            expected = datetime(2026, 10, 18, 10, 10, tzinfo=timezone.utc)
            self.assertEqual(TimeService.get_current_utc(), expected)
            self.assertEqual(TimeService.get_current_local(), expected)
            self.assertEqual(
                TimeService.get_relative_time(datetime(2026, 10, 17, 10, 0)),
                'Ontem',
            )


    def test_frozen_clock_preserves_real_timezone_midnight_logic(self):
        from datetime import datetime, timezone
        from flask import Flask
        from app.services.time_service import TimeService

        app = Flask('visual-clock')
        instant = datetime(2026, 10, 18, 1, tzinfo=timezone.utc)
        activity = datetime(2026, 10, 17, 23)
        for zone, label, local_day in [
            ('UTC', 'Ontem', 18), ('America/Sao_Paulo', 'Hoje', 17),
        ]:
            with self.subTest(zone=zone), app.test_request_context(
                headers={'X-Timezone': zone}
            ), visual.fixed_visual_time(instant):
                self.assertEqual(TimeService.get_current_utc(), instant)
                local = TimeService.get_current_local()
                self.assertEqual(str(local.tzinfo), zone)
                self.assertEqual(local.day, local_day)
                self.assertEqual(TimeService.get_relative_time(activity), label)


    def test_shared_menu_selection_keeps_distinct_layout_references(self):
        names = {'login-mobile-menu.png', 'dashboard-mobile-menu.png',
                 'form1-question-mobile-menu.png', 'result1-mobile-menu.png',
                 'admin-settings-mobile-menu.png', 'privacy-mobile-menu.png',
                 'form4-question-mobile-default.png', 'result4-print-mobile-default.png'}
        self.assertEqual(visual.required_baselines(names), names - {'privacy-mobile-menu.png', 'result4-print-mobile-default.png'})

    def test_missing_required_capture_still_fails(self):
        import json
        output, baseline = self.root / 'output', self.root / 'baseline'
        output.mkdir()
        baseline.mkdir()
        (output / 'report.json').write_text(json.dumps([{'image': 'login-mobile-menu.png'}]))
        (baseline / 'report.json').write_text(json.dumps([
            {'image': 'login-mobile-menu.png'}, {'image': 'login-desktop-default.png'},
            {'image': 'privacy-mobile-menu.png'}]))
        with self.assertRaisesRegex(AssertionError, 'Capture sets differ'):
            visual.compare_captures(output, baseline)
