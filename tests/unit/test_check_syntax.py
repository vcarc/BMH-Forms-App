"""scripts/ci/check_syntax.py parses the repository's Python files; no Docker or network."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("check_syntax", Path(__file__).resolve().parents[2] / "scripts/ci/check_syntax.py")
check_syntax = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_syntax)


class TestCheckSyntax(unittest.TestCase):
    def tree(self, files):
        root = Path(tempfile.mkdtemp(prefix="bmh-check-syntax-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
        return root

    def test_valid_files_pass(self):
        root = self.tree({"app/a/b.py": "x = 1\n", "scripts/s.py": "y = 2\n", "tests/t.py": "z = 3\n", "config.py": "C = 4\n"})
        check_syntax.check(root)

    def test_a_syntax_error_in_each_checked_location_fails_with_its_path(self):
        for bad in ("app/deep/bad.py", "scripts/bad.py", "tests/bad.py", "config.py"):
            with self.subTest(bad=bad):
                files = {"app/ok.py": "x = 1\n", "config.py": "C = 4\n", bad: "def broken(:\n"}
                with self.assertRaises(SyntaxError) as raised:
                    check_syntax.check(self.tree(files))
                self.assertEqual(raised.exception.filename, bad)

    def test_other_directories_are_not_checked(self):
        check_syntax.check(self.tree({"config.py": "C = 4\n", "docs/bad.py": "def broken(:\n"}))

    def test_the_repository_itself_parses(self):
        check_syntax.check(Path(__file__).resolve().parents[2])


if __name__ == "__main__":
    unittest.main()
