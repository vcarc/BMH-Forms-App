"""Run every infrastructure test and fail on any skipped or expected-failure outcome: `python -m tests.infra -v`, from the repository root.

`unittest discover` reports a skipped test as a pass; here the run's real outcomes decide the exit code, so a missing tool or privilege can only be an error.
"""
import sys
import unittest

suite = unittest.defaultTestLoader.discover("tests/infra", top_level_dir=".")
result = unittest.TextTestRunner(verbosity=2 if "-v" in sys.argv[1:] else 1).run(suite)
if result.testsRun == 0:
    print("No infrastructure tests were found in tests/infra: run this from the repository root.", file=sys.stderr)
    sys.exit(1)
required = not (result.skipped or result.expectedFailures or result.unexpectedSuccesses)
if not required:
    print(f"Required checks were not all run: {len(result.skipped)} skipped, {len(result.expectedFailures)} expected failures, "
          f"{len(result.unexpectedSuccesses)} unexpected successes.", file=sys.stderr)
sys.exit(0 if result.wasSuccessful() and required else 1)
