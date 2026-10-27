"""Exercise the backup command with real gzip and strict Docker/AWS doubles."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestBackupDatabase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='bmh-backup-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.work = self.root / 'work'
        self.work.mkdir()
        self.state = self.root / 'state'
        self.remote = self.root / 's3'
        self.environment = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                                BMH_FAKE_S3=str(self.remote), PYTHONDONTWRITEBYTECODE='1')
        self.stub('aws', (ROOT / 'tests/support/fake_aws.py').read_text())
        self.stub('docker', '''import os, sys, time
args = sys.argv[1:]
assert os.getenv('AWS_SECRET_ACCESS_KEY') != 'syntheticBackupSecret'
if os.getenv('BMH_FORBID_DOCKER'):
    from pathlib import Path
    Path(os.environ['BMH_FORBID_DOCKER']).touch()
    sys.exit(99)
if args[0] == 'ps':
    print(os.getenv('BMH_DISCOVERED_CONTAINERS', 'a' * 12))
elif args[0] == 'inspect':
    print('sha256:' + 'a' * 64)
elif 'mysql' in args:
    print('8.0.44\\n8a9b0c1d2e3f\\n' + ('1' if os.getenv('BMH_NON_TRANSACTIONAL') else '0'))
elif 'mkdir' in args:
    pass
elif 'backup-cleanup' in args:
    if os.getenv('BMH_CLEANUP_FAIL'):
        sys.exit(23)
elif 'mysqldump' in args:
    assert '--single-transaction' in args and '--quick' in args
    assert all(flag in args for flag in ('--routines', '--triggers', '--events', '--hex-blob'))
    assert not any(arg.startswith('-p') for arg in args)
    if os.getenv('BMH_FAKE_DUMP') == 'timeout':
        if os.getenv('BMH_DUMP_STARTED'):
            from pathlib import Path
            Path(os.environ['BMH_DUMP_STARTED']).touch()
        time.sleep(5)
    if os.getenv('BMH_FAKE_DUMP') == 'marker':
        print('-- MySQL dump header only')
        sys.exit(0)
    print('CREATE TABLE synthetic (id INT);')
    print('INSERT INTO synthetic VALUES (1);')
    if os.getenv('BMH_FAKE_DUMP') == 'fail':
        print('SENSITIVE DATABASE diagnostics', file=sys.stderr)
        sys.exit(7)
else:
    raise SystemExit('Unexpected Docker operation')
''')

    def stub(self, name, source):
        path = self.bin / name
        path.write_text(f'#!{sys.executable}\n' + source)
        path.chmod(0o755)

    def command(self, *extra):
        return [sys.executable, str(ROOT / 'scripts/backup_database.py'),
                '--container', 'synthetic-mysql', '--bucket', 'synthetic-backups',
                '--region', 'us-east-1', '--profile', 'synthetic-backup',
                '--state-dir', str(self.state), '--temporary-dir', str(self.work), *extra]

    def run_backup(self, *extra):
        return subprocess.run(self.command(*extra), env=self.environment,
                              text=True, capture_output=True, timeout=12)

    def assert_cleanup(self):
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertFalse((self.state / 'lock').exists())

    def test_success_uploads_valid_dump_then_manifest_and_cleans_private_files(self):
        result = self.run_backup('--expected-bucket-owner', '111122223333')
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        dump = self.remote / output['backup_key']
        manifest = json.loads((self.remote / output['manifest_key']).read_text())
        self.assertIn(b'INSERT INTO synthetic VALUES (1)', gzip.decompress(dump.read_bytes()))
        self.assertEqual(hashlib.sha256(dump.read_bytes()).hexdigest(), manifest['sha256'])
        self.assertEqual(manifest['compressed_bytes'], dump.stat().st_size)
        # Matches the fake Docker stub (line ~43). Update both when adding a migration.
        self.assertEqual(manifest['alembic_revisions'], ['8a9b0c1d2e3f'])
        requests = [json.loads(line) for line in (self.remote / 'requests.jsonl').read_text().splitlines()]
        self.assertEqual([r['key'] for r in requests], [output['backup_key'], output['manifest_key']])
        self.assertTrue(output['backup_key'].startswith('mysql/manual/'))
        self.assert_cleanup()

    def test_unique_backups_and_separate_types_preserve_previous_objects(self):
        keys = []
        for kind in ('daily', 'pre-migration', 'manual', 'manual'):
            result = self.run_backup('--kind', kind)
            self.assertEqual(result.returncode, 0, result.stderr)
            key = json.loads(result.stdout)['backup_key']
            self.assertTrue(key.startswith(f'mysql/{kind}/'))
            keys.append(key)
        self.assertEqual(len(set(keys)), 4)
        self.assertTrue(all((self.remote / key).exists() for key in keys))
        self.assert_cleanup()

    def test_dump_failure_never_uploads_partial_data_or_reveals_diagnostics(self):
        self.environment['BMH_FAKE_DUMP'] = 'fail'
        result = self.run_backup()
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('SENSITIVE', result.stderr)
        self.assertFalse(self.remote.exists())
        self.assert_cleanup()

    def test_empty_dump_is_rejected_before_upload(self):
        self.stub('gzip', 'pass\n')
        result = self.run_backup()
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.remote.exists())
        self.assert_cleanup()

    def test_upload_failures_or_checksum_mismatch_never_report_success(self):
        for mode in ('fail', 'manifest-fail', 'corrupt', 'timeout'):
            with self.subTest(mode=mode):
                self.environment['BMH_FAKE_AWS_MODE'] = mode
                result = self.run_backup('--timeout', '1')
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(result.stdout, '')
                self.assertNotIn('SENSITIVE', result.stderr)
                self.assert_cleanup()
        # Failed completion must not result in a usable completion manifest.
        self.assertEqual(list(self.remote.rglob('*.json')), [])

    def test_dump_timeout_releases_lock_and_temporary_files(self):
        self.environment['BMH_FAKE_DUMP'] = 'timeout'
        result = self.run_backup('--timeout', '1')
        self.assertEqual(result.returncode, 1)
        self.assertIn('timed out', result.stderr)
        self.assertFalse(self.remote.exists())
        self.assert_cleanup()

    def test_deployment_lock_is_preserved_and_blocks_all_backup_work(self):
        lock = self.state / 'lock'
        lock.mkdir(parents=True)
        (lock / 'pid').write_text('existing-owner')
        result = self.run_backup()
        self.assertEqual(result.returncode, 1)
        self.assertEqual((lock / 'pid').read_text(), 'existing-owner')
        self.assertFalse(self.remote.exists())
        self.assertEqual(list(self.work.iterdir()), [])

    def test_interrupt_releases_lock_and_next_run_succeeds(self):
        self.environment['BMH_FAKE_DUMP'] = 'timeout'
        started = self.root / 'dump-started'
        self.environment['BMH_DUMP_STARTED'] = str(started)
        process = subprocess.Popen(self.command(), env=self.environment, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 3
            # Interrupt an active dump, after its temporary-directory context is established.
            while not started.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(started.exists(), 'The dump process did not start')
            self.assertTrue((self.state / 'lock/pid').exists())
            process.send_signal(signal.SIGTERM)
            process.communicate(timeout=8)
            self.assertEqual(process.returncode, 143)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        self.assert_cleanup()
        del self.environment['BMH_FAKE_DUMP']
        result = self.run_backup()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_inputs_fail_before_creating_lock_or_contacting_services(self):
        for extra in (('--database', 'db;DROP'), ('--container', '-unsafe'),
                      ('--region', 'invalid'), ('--timeout', '0'),
                      ('--expected-bucket-owner', 'invalid')):
            with self.subTest(extra=extra):
                result = self.run_backup(*extra)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(self.state.exists())
                self.assertFalse(self.remote.exists())


    def test_non_transactional_tables_are_rejected_before_dump_or_upload(self):
        self.environment['BMH_NON_TRANSACTIONAL'] = '1'
        result = self.run_backup()
        self.assertEqual(result.returncode, 1)
        self.assertIn('Non-InnoDB', result.stderr)
        self.assertFalse(self.remote.exists())
        self.assert_cleanup()

    def test_successful_exit_with_header_only_is_not_a_valid_database_backup(self):
        self.environment['BMH_FAKE_DUMP'] = 'marker'
        result = self.run_backup()
        self.assertEqual(result.returncode, 1)
        self.assertIn('no table definitions', result.stderr)
        self.assertFalse(self.remote.exists())
        self.assert_cleanup()

    def test_uncertain_container_cleanup_retains_lock_and_blocks_retry(self):
        self.environment['BMH_CLEANUP_FAIL'] = '1'
        result = self.run_backup()
        self.assertEqual(result.returncode, 1)
        self.assertIn('lock retained', result.stderr)
        self.assertTrue((self.state / 'lock/pid').exists())
        self.assertFalse(self.remote.exists())
        self.assertEqual(list(self.work.iterdir()), [])
        result = self.run_backup()
        self.assertEqual(result.returncode, 1)
        self.assertIn('owns the lock', result.stderr)

    def test_direct_environment_credentials_work_without_named_profile(self):
        self.environment['AWS_ACCESS_KEY_ID'] = 'synthetic-access-id'
        self.environment['AWS_SECRET_ACCESS_KEY'] = 'synthetic-secret'
        command = self.command()
        index = command.index('--profile')
        del command[index:index + 2]
        result = subprocess.run(command, env=self.environment, text=True,
                                capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('synthetic-secret', result.stdout + result.stderr)
        self.assert_cleanup()

    def parameter_command(self, *extra):
        command = self.command()
        for flag in ('--bucket', '--region', '--profile'):
            index = command.index(flag)
            del command[index:index + 2]
        return command + ['--parameter-prefix', '/bmh/backup/prod',
                          '--parameter-region', 'sa-east-1', *extra]

    def test_parameter_store_uses_separate_bootstrap_and_s3_credentials(self):
        self.environment.update(BMH_EXPECT_BOOTSTRAP='1', AWS_PROFILE='bootstrap',
                                AWS_DEFAULT_PROFILE='bootstrap', AWS_SESSION_TOKEN='bootstrap-token',
                                AWS_SECURITY_TOKEN='bootstrap-token',
                                AWS_ACCESS_KEY_ID='BOOTSTRAPKEY', AWS_SECRET_ACCESS_KEY='bootstrapSecret')
        result = subprocess.run(self.parameter_command('--parameter-profile', 'synthetic-bootstrap'),
                                env=self.environment, text=True, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['bucket'], 'synthetic-backups')
        self.assertNotIn('syntheticBackupSecret', result.stdout + result.stderr)
        for path in self.remote.rglob('*.json'):
            self.assertNotIn('syntheticBackupSecret', path.read_text())
        self.assertEqual(self.environment['AWS_SECRET_ACCESS_KEY'], 'bootstrapSecret')
        self.assert_cleanup()

    def test_parameter_store_errors_stop_before_database_or_s3_without_fallback(self):
        marker = self.root / 'docker-called'
        self.environment['BMH_FORBID_DOCKER'] = str(marker)
        for mode in ('fail', 'timeout', 'empty', 'plaintext', 'malformed',
                     'invalid-region', 'invalid-bucket'):
            with self.subTest(mode=mode):
                self.environment['BMH_FAKE_SSM_MODE'] = mode
                result = subprocess.run(self.parameter_command('--timeout', '1'),
                                        env=self.environment, text=True, capture_output=True, timeout=12)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('syntheticBackupSecret', result.stdout + result.stderr)
                self.assertNotIn('SENSITIVE', result.stderr)
                self.assertFalse(marker.exists())
                self.assertFalse(self.remote.exists())
                self.assert_cleanup()

    def test_parameter_store_cli_rejects_ambiguous_or_incomplete_configuration(self):
        for extra in (('--bucket', 'synthetic-backups'), ('--region', 'us-east-1'),
                      ('--profile', 'wrong-identity'), ('--parameter-prefix', '/bad/../path'),
                      ('--parameter-region', 'invalid')):
            with self.subTest(extra=extra):
                result = subprocess.run(self.parameter_command(*extra), env=self.environment,
                                        text=True, capture_output=True, timeout=12)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(self.state.exists())
                self.assertFalse(self.remote.exists())
        command = self.parameter_command()
        index = command.index('--parameter-region')
        del command[index:index + 2]
        result = subprocess.run(command, env=self.environment, text=True, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_borrowed_lock_requires_the_direct_parent_and_matching_owner(self):
        lock = self.state / 'lock'
        lock.mkdir(parents=True)
        (lock / 'pid').write_text(str(os.getpid()))
        result = self.run_backup('--lock-owner-pid', str(os.getpid()))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((lock / 'pid').exists())
        result = self.run_backup('--lock-owner-pid', str(os.getpid() + 1))
        self.assertEqual(result.returncode, 1)
        self.assertEqual((lock / 'pid').read_text(), str(os.getpid()))
        self.environment['BMH_CLEANUP_FAIL'] = '1'
        result = self.run_backup('--lock-owner-pid', str(os.getpid()))
        self.assertEqual(result.returncode, 1)
        self.assertTrue((lock / 'retain').exists())
        self.environment.pop('BMH_CLEANUP_FAIL')
        result = self.run_backup('--lock-owner-pid', str(os.getpid()))
        self.assertEqual(result.returncode, 1)

    def test_compose_discovery_selects_only_one_running_database(self):
        command = self.command('--kind', 'daily')
        index = command.index('--container')
        command[index:index + 2] = ['--compose-project', 'synthetic-production']
        result = subprocess.run(command, env=self.environment, text=True, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        manifest = json.loads((self.remote / output['manifest_key']).read_text())
        self.assertEqual(manifest['source_container'], 'a' * 12)
        self.assertTrue(output['backup_key'].startswith('mysql/daily/'))
        self.assert_cleanup()

    def test_compose_discovery_rejects_missing_or_ambiguous_database_without_upload(self):
        command = self.command()
        index = command.index('--container')
        command[index:index + 2] = ['--compose-project', 'synthetic-production']
        for discovered in ('', 'a' * 12 + '\n' + 'b' * 12, 'invalid-id'):
            with self.subTest(discovered=discovered):
                self.environment['BMH_DISCOVERED_CONTAINERS'] = discovered
                result = subprocess.run(command, env=self.environment, text=True, capture_output=True, timeout=12)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(self.remote.exists())
                self.assert_cleanup()

    def test_systemd_execstart_uses_the_same_backup_command_and_parameter_store(self):
        import configparser
        import shlex
        unit = configparser.ConfigParser(interpolation=None, strict=False)
        unit.read(ROOT / 'deploy/systemd/bmh-backup@.service')
        command = shlex.split(unit['Service']['ExecStart'])
        command[0:2] = [sys.executable, str(ROOT / 'scripts/backup_database.py')]
        command += ["--state-dir", str(self.state)]
        command += ['--temporary-dir', str(self.work)]
        result = subprocess.run(command, env=self.environment, text=True, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertTrue(output['backup_key'].startswith('mysql/daily/'))
        self.assertNotIn('syntheticBackupSecret', result.stdout + result.stderr)
        self.assertEqual(unit['Service']['User'], '%i')
        self.assertEqual(unit['Service']['EnvironmentFile'], '-/opt/bmh-forms-app/.deploy/environment')
        self.assert_cleanup()

    def test_daily_success_status_requires_both_confirmed_s3_objects(self):
        self.environment['BMH_FAKE_AWS_MODE'] = 'manifest-fail'
        result = self.run_backup('--kind', 'daily')
        self.assertEqual(result.returncode, 1)
        status = self.state / 'backup-status/daily-success.json'
        self.assertFalse(status.exists())
        self.environment.pop('BMH_FAKE_AWS_MODE')
        result = self.run_backup('--kind', 'daily')
        self.assertEqual(result.returncode, 0, result.stderr)
        confirmed = json.loads(status.read_text())
        self.assertEqual(confirmed['kind'], 'daily')
        self.assertEqual(confirmed['manifest_key'], json.loads(result.stdout)['manifest_key'])
        self.assertEqual(status.stat().st_mode & 0o777, 0o600)
        before = status.read_bytes()
        self.environment['BMH_FAKE_AWS_MODE'] = 'fail'
        self.assertEqual(self.run_backup('--kind', 'daily').returncode, 1)
        self.assertEqual(status.read_bytes(), before)
        self.environment.pop('BMH_FAKE_AWS_MODE')
        self.assertEqual(self.run_backup('--kind', 'manual').returncode, 0)
        self.assertEqual(status.read_bytes(), before)


class TestBackupLimits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'scripts'))
        try:
            import backup_database
            cls.backup = backup_database
        finally:
            sys.path.pop(0)

    def test_low_space_and_oversize_are_rejected_before_writing(self):
        import io
        from unittest.mock import patch
        from types import SimpleNamespace
        output = io.BytesIO()
        with patch.object(self.backup.shutil, 'disk_usage',
                          return_value=SimpleNamespace(free=self.backup.MIN_FREE_BYTES)):
            with self.assertRaises(self.backup.BackupError):
                self.backup.write_compressed_chunk(output, b'x', 0, ROOT)
        with self.assertRaises(self.backup.BackupError):
            self.backup.write_compressed_chunk(output, b'x', self.backup.MAX_PUT_BYTES, ROOT)
        self.assertEqual(output.getvalue(), b'')

    def test_disk_exhaustion_during_stream_stops_before_next_write(self):
        import io
        from unittest.mock import patch
        from types import SimpleNamespace
        output = io.BytesIO()
        usage = [SimpleNamespace(free=self.backup.MIN_FREE_BYTES + 1024),
                 SimpleNamespace(free=0)]
        with patch.object(self.backup.shutil, 'disk_usage', side_effect=usage):
            size = self.backup.write_compressed_chunk(output, b'first', 0, ROOT)
            with self.assertRaises(self.backup.BackupError):
                self.backup.write_compressed_chunk(output, b'second', size, ROOT)
        self.assertEqual(output.getvalue(), b'first')

    def test_low_space_preflight_does_not_start_docker(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        with patch.object(self.backup.shutil, 'disk_usage', return_value=SimpleNamespace(free=0)), \
             patch.object(self.backup, 'checked_run') as commands:
            with self.assertRaises(self.backup.BackupError):
                self.backup.dump_database('synthetic', 'bmh_db', ROOT / 'unused.sql.gz', 1)
        commands.assert_not_called()

    def test_default_backup_uses_same_profile_and_prefix_as_alerts(self):
        args = self.backup.arguments([])
        self.assertEqual(args.parameter_profile, 'bmh-app-prod')
        self.assertEqual(args.parameter_prefix, '/bmh/backup/prod')
        self.assertIsNone(args.parameter_region)
        self.assertIsNone(args.local_directory)


    def test_named_profile_uses_its_region_despite_exported_deployment_credentials(self):
        from unittest.mock import patch
        settings = dict(AWS_ACCESS_KEY_ID='synthetic-shell-id',
                        AWS_SECRET_ACCESS_KEY='synthetic-shell-secret',
                        AWS_SESSION_TOKEN='synthetic-shell-token',
                        AWS_SECURITY_TOKEN='synthetic-shell-token',
                        AWS_REGION='us-east-1', AWS_DEFAULT_REGION='us-east-1')
        for region in (None, 'sa-east-1'):
            with self.subTest(region=region), patch.dict(os.environ, settings), \
                 patch.object(self.backup, 'checked_run', return_value=json.dumps(
                     {'Type': 'String', 'Value': 'synthetic-value'})) as run:
                self.backup.get_parameter('/synthetic/setting', region, 60,
                                          profile='synthetic-bootstrap')
                command, _, _, environment = run.call_args.args
                self.assertEqual(command[command.index('--profile') + 1], 'synthetic-bootstrap')
                for name in settings:
                    self.assertNotIn(name, environment)
                if region is None:
                    self.assertNotIn('--region', command)
                else:
                    self.assertEqual(command[command.index('--region') + 1], region)
                self.assertEqual(os.environ['AWS_REGION'], 'us-east-1')

    def test_staging_backup_uses_persisted_prefix_profile_and_ssm_region(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            state = Path(directory)
            (state / 'environment').write_text('BMH_ENVIRONMENT=staging\nBMH_BACKUP_PARAMETER_REGION=sa-east-1\n')
            args = self.backup.arguments(['--state-dir', str(state)])
            self.assertEqual(args.environment, 'staging')
            self.assertEqual(args.parameter_prefix, '/bmh/backup/staging')
            self.assertEqual(args.parameter_profile, 'bmh-app-staging')
            self.assertEqual(args.parameter_region, 'sa-east-1')
            for argv in (['--parameter-prefix', '/bmh/backup/prod'], ['--parameter-profile', 'bmh-app-prod']):
                with self.subTest(argv=argv), patch.object(sys, 'stderr'), self.assertRaises(SystemExit):
                    self.backup.arguments(['--state-dir', str(state), *argv])

    def test_host_settings_reject_symlinks_and_secret_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / 'environment'
            path.write_text('AWS_SECRET_ACCESS_KEY=synthetic\n')
            with self.assertRaisesRegex(ValueError, 'Invalid non-secret'):
                self.backup.deployment_settings(state)
            path.unlink()
            target = state / 'other'
            target.write_text('BMH_ENVIRONMENT=staging\n')
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'regular file'):
                self.backup.deployment_settings(state)


if __name__ == '__main__':
    unittest.main()
