"""Verification orchestration contracts, without builds or service connections."""

import json
import fcntl
import signal
import time
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestVerifyScript(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bmh-verify-script-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "scripts").mkdir()
        (self.root / ".git").mkdir()
        (self.root / "tests/visual/baseline").mkdir(parents=True)
        (self.root / "tests/visual/baseline/approved.png").write_bytes(b'approved-fixture')
        (self.root / "tests/support").mkdir(parents=True)
        shutil.copy(ROOT / "tests/support/artifacts.py", self.root / "tests/support")
        shutil.copy(ROOT / "scripts/verify.sh", self.root / "scripts")
        shutil.copy(ROOT / "scripts/check_python.sh", self.root / "scripts")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands.jsonl"
        source = '''import json, os, sys
args = sys.argv[1:]
if args and args[0].endswith('/artifacts.py'):
    import runpy
    sys.argv = args
    runpy.run_path(args[0], run_name='__main__')
    sys.exit(0)
tool = os.path.basename(sys.argv[0])
with open(os.environ['BMH_VERIFY_LOG'], 'a') as log:
    log.write(json.dumps({'tool': tool, 'args': args, 'app_image': os.getenv('BMH_TEST_APP_IMAGE')}) + '\\n')
if tool == 'git':
    if 'rev-parse' in args:
        print('1' * 40)
    else:
        print(os.getenv('BMH_SOURCE_DIRTY' if '--untracked-files=normal' in args else 'BMH_BASELINE_DIRTY', ''), end='')
    sys.exit(0)
if os.getenv('BMH_FAIL_VERIFY') and os.environ['BMH_FAIL_VERIFY'] in ' '.join(args):
    sys.exit(17)
if os.getenv('BMH_FAIL_CLEANUP') and 'down' in args:
    sys.exit(19)
if tool == 'docker' and args[:2] == ['image', 'inspect']:
    from pathlib import Path
    form = args[args.index('--format') + 1]
    if form == '{{.Id}}':
        changed = os.getenv('BMH_SWITCH_IMAGE') and Path('image-switched').exists()
        print('sha256:' + ('b' if changed else 'a') * 64)
    elif 'Config.Env' in form:
        print('STATIC_FILE_VERSION=' + os.getenv('BMH_IMAGE_VERSION', '1' * 40))
    else:
        print(os.getenv('BMH_IMAGE_REVISION', '1' * 40))
    sys.exit(0)
if tool == 'docker' and '--entrypoint' in args and 'sha256sum' in args:
    print(os.getenv('BMH_CSS_HASH', 'c' * 64) + '  /app/app/static/dist/css/output.css')
    sys.exit(0)
if os.getenv('BMH_SWITCH_IMAGE') and 'tests/unit' in args:
    from pathlib import Path
    Path('image-switched').touch()
if os.getenv('BMH_MUTATE_BASELINE') and tool == 'docker':
    from pathlib import Path
    baseline = Path('tests/visual/baseline')
    baseline.mkdir(parents=True, exist_ok=True)
    name = 'approved.png' if os.getenv('BMH_MUTATE_BASELINE') == 'changed' else 'unexpected.png'
    (baseline / name).write_text('changed')
if os.getenv('BMH_PAUSE_CLEANUP') and 'down' in args:
    from pathlib import Path
    import time
    Path(os.environ['BMH_PAUSE_CLEANUP']).touch()
    time.sleep(30)
if 'ps' in args and '-q' in args:
    print('synthetic-' + args[-1])
'''
        for name in ('docker', 'verification-python', 'git'):
            path = self.bin / name
            path.write_text(f"#!{sys.executable}\n" + source)
            path.chmod(0o755)
        self.environment = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                                BMH_HOST_PYTHON=str(self.bin / 'verification-python'), BMH_VERIFY_LOG=str(self.log))

    def run_script(self, *args):
        return subprocess.run(['bash', str(self.root / 'scripts/verify.sh'), *args],
                              cwd=self.root, env=self.environment, capture_output=True, text=True, timeout=15)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_success_selects_restore_separately_and_tears_down_private_stack_first(self):
        image = 'ghcr.io/example/app@sha256:' + 'a' * 64
        result = self.run_script('--no-build', '--image', image)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.calls()
        self.assertFalse(any('build' in call['args'] for call in calls))
        isolated = next(call for call in calls if 'tests/unit' in call['args'])
        self.assertIn('--ignore=tests/integration/database/test_backup_restore.py', isolated['args'])
        self.assertIn('tests.support.verification_plugin', isolated['args'])
        infrastructure = next(call for call in calls if '--no-cov' in call['args'])
        self.assertNotIn('--cov=app', infrastructure['args'])
        self.assertIn('--junitxml=/artifacts/infrastructure-python.xml', infrastructure['args'])
        self.assertIn('--cov=app', isolated['args'])
        self.assertIn('--cov-branch', isolated['args'])
        infrastructure_files = [arg for arg in infrastructure['args']
                                if arg.startswith('tests/unit/') and arg.endswith('.py')]
        self.assertIn('tests/unit/test_deploy.py', infrastructure_files)
        for path in infrastructure_files:
            self.assertIn('--ignore=' + path, isolated['args'])
        restore = next(i for i, call in enumerate(calls) if 'tests.integration.database.test_backup_restore' in call['args'])
        teardown = next(i for i, call in enumerate(calls) if 'down' in call['args'])
        self.assertLess(teardown, restore)
        projects = set()
        for call in calls:
            if 'compose' in call['args']:
                args = call['args']
                project = args[args.index('--project-name') + 1]
                self.assertTrue(project.startswith('bmh-verify-'))
                self.assertIn('docker-compose.test.yml', args)
                self.assertEqual(args[args.index('--env-file') + 1], '/dev/null')
                projects.add(project)
        self.assertEqual(len(projects), 1)
        self.assertIn('Selected verification checks passed', result.stdout)
        manifest = json.loads((self.root / 'test-artifacts/verification/verified-image.json').read_text())
        self.assertEqual(manifest['image'], image)

    def test_build_tags_the_candidate_with_commit_metadata_and_records_verified_content(self):
        image = 'ghcr.io/example/app:sha-' + '1' * 40
        result = self.run_script('--image', image)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        builds = [call['args'] for call in self.calls() if call['args'][:1] == ['build']]
        app_build = next(args for args in builds if '-f' in args and args[args.index('-f') + 1] == 'Dockerfile.prod' and '--target' not in args)
        self.assertEqual(app_build[app_build.index('-t') + 1], image)
        self.assertIn('BMH_VERSION=' + '1' * 40, app_build)
        self.assertEqual(len([args for args in builds if '--target' not in args and args[args.index('-f') + 1] == 'Dockerfile.prod']), 1)
        selected = 'sha256:' + 'a' * 64
        stack = next(call for call in self.calls() if 'compose' in call['args'] and 'up' in call['args'])
        self.assertEqual(stack['app_image'], selected)
        runtime = next(call for call in self.calls() if 'tests.integration.infrastructure.test_container_runtime' in call['args'])
        self.assertEqual(runtime['app_image'], selected)
        manifest = json.loads((self.root / 'test-artifacts/verification/verified-image.json').read_text())
        self.assertEqual(manifest, dict(image=image, image_id=selected, revision='1' * 40, source_clean=True, visual_css_sha256='', checks='all'))

    def test_separate_visual_job_requires_identical_candidate_css(self):
        result = self.run_script('--no-build', '--visual-css-sha256', 'c' * 64)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(any('tests/visual/tailwind_regression.py' in call['args'] for call in self.calls()))
        self.assertTrue(any('bmh-ansible-check:test' in call['args'] for call in self.calls()))
        manifest = json.loads((self.root / 'test-artifacts/verification/verified-image.json').read_text())
        self.assertEqual(manifest['visual_css_sha256'], 'c' * 64)
        self.environment['BMH_CSS_HASH'] = 'd' * 64
        result = self.run_script('--no-build', '--visual-css-sha256', 'c' * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Candidate CSS differs', result.stdout + result.stderr)
        self.assertFalse((self.root / 'test-artifacts/verification/verified-image.json').exists())


    def test_runtime_selection_reports_its_scope_and_omits_python_checks(self):
        result = self.run_script('--no-build', '--runtime-only', '--visual-css-sha256', 'c' * 64)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(any('--cov=app' in call['args'] or '--no-cov' in call['args']
                             or 'bmh-ansible-check:test' in call['args']
                             for call in self.calls()))
        self.assertTrue(any('up' in call['args'] for call in self.calls()))
        report = json.loads((self.root / 'test-artifacts/verification/verified-image.json').read_text())
        self.assertEqual(report['checks'], 'runtime')

    def test_wrong_image_metadata_fails_before_tests_and_writes_no_success_manifest(self):
        for name, value in [('BMH_IMAGE_VERSION', 'dev'), ('BMH_IMAGE_REVISION', '2' * 40)]:
            with self.subTest(field=name):
                self.environment[name] = value
                result = self.run_script('--no-build')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('does not match this Git commit', result.stdout + result.stderr)
                self.assertFalse((self.root / 'test-artifacts/verification/verified-image.json').exists())
                self.environment.pop(name)
        self.assertFalse(any('tests/unit' in call['args'] for call in self.calls()))

    def test_retagging_during_verification_prevents_a_success_manifest(self):
        self.environment['BMH_SWITCH_IMAGE'] = '1'
        result = self.run_script('--no-build')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('candidate image changed', result.stdout + result.stderr)
        self.assertFalse((self.root / 'test-artifacts/verification/verified-image.json').exists())

    def test_local_uncommitted_work_is_recorded_as_ineligible_for_release(self):
        self.environment['BMH_SOURCE_DIRTY'] = ' M app/example.py\n'
        result = self.run_script('--no-build')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads((self.root / 'test-artifacts/verification/verified-image.json').read_text())
        self.assertFalse(manifest['source_clean'])

    def test_failure_stops_later_stages_preserves_status_and_cleans_up(self):
        for failure in ('build', 'tests/unit/test_deploy.py', 'tests/unit', 'tests.integration.database.test_backup_restore'):
            with self.subTest(failure=failure):
                self.log.unlink(missing_ok=True)
                self.environment['BMH_FAIL_VERIFY'] = failure
                result = self.run_script()
                self.assertEqual(result.returncode, 17, result.stdout + result.stderr)
                self.assertTrue(any('down' in c['args'] for c in self.calls()))
                self.assertNotIn('Selected verification checks passed', result.stdout)
                if failure in ('build', 'tests/unit/test_deploy.py', 'tests/unit'):
                    self.assertFalse(any('up' in c['args'] for c in self.calls()))
                if failure == 'tests/unit/test_deploy.py':
                    self.assertFalse(any('--cov=app' in c['args'] for c in self.calls()))

    def test_cleanup_failure_is_visible_and_original_failure_status_is_retained(self):
        self.environment['BMH_FAIL_CLEANUP'] = '1'
        result = self.run_script('--no-build')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('test stack cleanup failed', result.stdout + result.stderr)
        self.assertNotIn('Selected verification checks passed', result.stdout)
        self.environment['BMH_FAIL_VERIFY'] = 'tests/unit'
        result = self.run_script('--no-build')
        self.assertEqual(result.returncode, 17)

    def test_second_run_replaces_output_and_existing_lock_blocks_cleanup(self):
        self.assertEqual(self.run_script('--no-build').returncode, 0)
        output = self.root / 'test-artifacts/verification'
        (output / 'stale.png').write_text('old')
        sibling = self.root / 'test-artifacts/visual'
        sibling.mkdir()
        (sibling / 'keep.png').write_text('keep')
        self.assertEqual(self.run_script('--no-build').returncode, 0)
        self.assertFalse((output / 'stale.png').exists())
        self.assertTrue((sibling / 'keep.png').exists())
        lock = self.root / 'test-artifacts/.verification-lock'
        with lock.open('w') as owner:
            owner.write(json.dumps({'pid': os.getpid(), 'state': 'running', 'started': 0}))
            owner.flush()
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (output / 'active.log').write_text('active')
            self.log.unlink()
            result = self.run_script('--no-build')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Another verifier holds the lock', result.stderr)
            self.assertFalse(any(c['tool'] == 'docker' for c in self.calls()))
            self.assertEqual((output / 'active.log').read_text(), 'active')

    def test_dead_owner_is_recovered_and_normal_run_marks_lock_released(self):
        lock = self.root / 'test-artifacts/.verification-lock'
        lock.parent.mkdir(parents=True)
        lock.write_text(json.dumps({'pid': 99999999, 'state': 'running', 'started': 0}))
        result = self.run_script('--no-build')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Recovered stale verification lock', result.stdout)
        self.assertEqual(json.loads(lock.read_text())['state'], 'released')

    def test_interrupted_cleanup_and_killed_owner_allow_next_run(self):
        for interruption in (signal.SIGINT, signal.SIGKILL):
            with self.subTest(signal=interruption):
                ready = self.root / 'cleanup-ready'
                ready.unlink(missing_ok=True)
                env = dict(self.environment, BMH_FAIL_VERIFY='tests/unit', BMH_PAUSE_CLEANUP=str(ready))
                process = subprocess.Popen(['bash', str(self.root / 'scripts/verify.sh'), '--no-build'],
                                           cwd=self.root, env=env, start_new_session=True,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    deadline = time.monotonic() + 8
                    while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertTrue(ready.exists(), 'Verifier did not reach EXIT cleanup')
                    os.killpg(process.pid, interruption)
                    process.communicate(timeout=5)
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.communicate(timeout=5)
                output = self.root / 'test-artifacts/verification'
                (output / 'interrupted.log').write_text('old')
                result = self.run_script('--no-build')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse((output / 'interrupted.log').exists())
                state = json.loads((self.root / 'test-artifacts/.verification-lock').read_text())
                self.assertEqual(state['state'], 'released')
                self.assertEqual((output / 'baseline-before.json').read_bytes(),
                                 (output / 'baseline-after.json').read_bytes())

    def test_changed_or_new_baseline_fails_verification(self):
        baseline = self.root / 'tests/visual/baseline'
        for mode in ('changed', 'new'):
            with self.subTest(mode=mode):
                (baseline / 'approved.png').write_bytes(b'approved-fixture')
                (baseline / 'unexpected.png').unlink(missing_ok=True)
                self.environment['BMH_MUTATE_BASELINE'] = mode
                result = self.run_script('--no-build')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('baseline files or Git status changed', result.stdout + result.stderr)
                self.assertNotIn('Selected verification checks passed', result.stdout)
                self.assertFalse((self.root / 'test-artifacts/verification/verified-image.json').exists())

    def test_dirty_baseline_blocks_before_output_cleanup_or_docker(self):
        output = self.root / 'test-artifacts/verification'
        output.mkdir(parents=True)
        (output / 'keep.log').write_text('previous result')
        self.environment['BMH_BASELINE_DIRTY'] = '?? tests/visual/baseline/new.png\n'
        result = self.run_script('--no-build')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('uncommitted changes', result.stdout + result.stderr)
        self.assertEqual((output / 'keep.log').read_text(), 'previous result')
        self.assertFalse(any(c['tool'] == 'docker' for c in self.calls()))
        lock = self.root / 'test-artifacts/.verification-lock'
        self.assertEqual(json.loads(lock.read_text())['state'], 'released')

    def test_missing_checkout_or_baselines_fail_before_docker(self):
        shutil.rmtree(self.root / '.git')
        result = self.run_script('--no-build')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('requires a Git checkout', result.stdout + result.stderr)
        (self.root / '.git').mkdir()
        (self.root / 'tests/visual/baseline/approved.png').unlink()
        result = self.run_script('--no-build')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('references are missing', result.stdout + result.stderr)
        self.assertFalse(any(c['tool'] == 'docker' for c in self.calls()))

    def test_invalid_options_do_not_start_docker(self):
        for args, status in ((['--help'], 0), (['--typo'], 2), (['--no-build', 'extra'], 2), (['--image'], 2), (['--image', 'bad ref'], 2), (['--image', 'app@sha256:abc'], 2)):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(result.returncode, status)
                self.assertIn('Usage:', result.stdout + result.stderr)
                self.assertEqual(self.calls(), [])
