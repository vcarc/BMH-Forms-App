"""scripts/ci/update_references.py copies captured screenshots into the baseline; no Docker or browser."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ci/update_references.py"
spec = importlib.util.spec_from_file_location("update_references", SCRIPT)
update_references = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update_references)


class TestUpdateReferences(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="bmh-update-references-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.captured, self.baseline = self.root / "captured", self.root / "baseline"
        self.captured.mkdir()
        self.baseline.mkdir()
        (self.captured / "a.png").write_bytes(b"new-a")
        (self.captured / "b.png").write_bytes(b"new-b")
        (self.captured / "unlisted.png").write_bytes(b"unlisted")
        (self.captured / "environment.json").write_text('{"env": 1}')
        (self.captured / "report.json").write_text(json.dumps([{"image": "a.png"}, {"image": "b.png"}]))

    def test_listed_images_and_both_json_files_are_copied(self):
        (self.baseline / "a.png").write_bytes(b"old-a")
        update_references.update(self.captured, self.baseline)
        self.assertEqual((self.baseline / "a.png").read_bytes(), b"new-a")
        self.assertEqual((self.baseline / "b.png").read_bytes(), b"new-b")
        self.assertEqual((self.baseline / "environment.json").read_text(), '{"env": 1}')
        self.assertEqual(json.loads((self.baseline / "report.json").read_text()), [{"image": "a.png"}, {"image": "b.png"}])
        self.assertFalse((self.baseline / "unlisted.png").exists())

    def test_a_missing_report_fails_before_anything_is_copied(self):
        (self.captured / "report.json").unlink()
        with self.assertRaises(FileNotFoundError):
            update_references.update(self.captured, self.baseline)
        self.assertEqual(list(self.baseline.iterdir()), [])

    def test_the_script_reads_its_directories_from_the_environment(self):
        env = dict(os.environ, CAPTURED_DIR=str(self.captured), BASELINE_DIR=str(self.baseline))
        result = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.baseline / "b.png").exists())
        env.pop("CAPTURED_DIR")
        self.assertNotEqual(subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
