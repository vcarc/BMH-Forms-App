"""Restore safety boundaries with real gzip and isolated Docker/AWS doubles."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
KEY = 'mysql/manual/20300101T000000Z-' + 'a' * 32


class TestRestoreDatabase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='bmh-restore-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.work = self.root / 'work'
        self.work.mkdir()
        self.dump = self.root / 'source.sql.gz'
        self.manifest = self.root / 'source.json'
        self.dump.write_bytes(gzip.compress(b'CREATE TABLE synthetic (id INT);\nINSERT INTO synthetic VALUES (1);\n'))
        self.metadata = dict(format_version=1, database='bmh_db', mysql_version='8.0.44',
                             backup_key=KEY + '.sql.gz', compressed_bytes=self.dump.stat().st_size,
                             sha256=hashlib.sha256(self.dump.read_bytes()).hexdigest(),
                             alembic_revisions=['synthetic_revision'])
        self.manifest.write_text(json.dumps(self.metadata))
        self.environment = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                                BMH_RESTORE_FIXTURE=str(self.root), BMH_FAKE_S3=str(self.root / 's3'),
                                PYTHONDONTWRITEBYTECODE='1')
        self.stub('aws', (ROOT / 'tests/support/backup_fake_aws.py').read_text())
        self.stub('docker', '''import json, os, sys, time
from pathlib import Path
root = Path(os.environ['BMH_RESTORE_FIXTURE'])
args = sys.argv[1:]
with (root / 'docker.jsonl').open('a') as output:
    output.write(json.dumps(args) + '\\n')
if 'restore-import' in args:
    assert '--binary-mode=1' in args and '--local-infile=0' in args
    (root / 'import.sql').write_bytes(sys.stdin.buffer.read())
    if os.getenv('BMH_IMPORT') == 'timeout':
        time.sleep(5)
    if os.getenv('BMH_IMPORT') == 'fail':
        print('SENSITIVE SQL data', file=sys.stderr)
        sys.exit(19)
elif 'restore-cleanup' in args:
    if os.getenv('BMH_CLEANUP_FAIL'):
        sys.exit(23)
elif 'restore-inspect' in args:
    if 'SELECT VERSION()' in args[-1]:
        print(os.getenv('BMH_TARGET_VERSION', '8.0.45'))
        print('1' if os.getenv('BMH_NONEMPTY') or (root / 'import.sql').exists() else '0')
    else:
        print(os.getenv('BMH_RESTORED_REVISION', 'synthetic_revision') + '\\n1')
elif 'mkdir' not in args:
    sys.exit(99)
''')

    def stub(self, name, source):
        path = self.bin / name
        path.write_text(f'#!{sys.executable}\n' + source)
        path.chmod(0o755)

    def command(self, *extra, s3=False):
        source = (['--bucket', 'synthetic-backups', '--manifest-key', KEY + '.json',
                   '--region', 'us-east-1', '--profile', 'synthetic-restore'] if s3 else
                  ['--backup-file', str(self.dump), '--manifest-file', str(self.manifest)])
        return [sys.executable, str(ROOT / 'scripts/restore_database.py'),
                '--container', 'synthetic-target', '--database', 'restored_db',
                '--confirm-target', 'synthetic-target/restored_db',
                '--state-dir', str(self.root / 'state'), '--temporary-dir', str(self.work),
                *source, *extra]

    def run_restore(self, *extra, s3=False):
        return subprocess.run(self.command(*extra, s3=s3), env=self.environment,
                              text=True, capture_output=True, timeout=12)

    def assert_cleanup(self):
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertFalse((self.root / 'state/lock').exists())

    def seed_remote(self):
        prefix = self.root / 's3' / KEY
        prefix.parent.mkdir(parents=True)
        prefix.with_suffix('.json').write_bytes(self.manifest.read_bytes())
        prefix.with_suffix('.sql.gz').write_bytes(self.dump.read_bytes())

    def test_verified_local_restore_preserves_sources_and_validates_revision(self):
        before = (self.dump.read_bytes(), self.manifest.read_bytes())
        result = self.run_restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'restored')
        self.assertEqual((self.root / 'import.sql').read_bytes(), gzip.decompress(before[0]))
        self.assertEqual(before, (self.dump.read_bytes(), self.manifest.read_bytes()))
        self.assertNotIn('INSERT INTO', result.stdout + result.stderr)
        self.assert_cleanup()

    def test_s3_downloads_explicit_manifest_then_dump_using_operator_identity(self):
        self.seed_remote()
        result = self.run_restore(s3=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        downloads = [json.loads(line)['key'] for line in
                     (self.root / 's3/downloads.jsonl').read_text().splitlines()]
        self.assertEqual(downloads, [KEY + '.json', KEY + '.sql.gz'])
        self.assert_cleanup()

    def test_invalid_manifest_fields_rejected_before_target_access(self):
        for field, value in (('format_version', 2), ('sha256', 'wrong'), ('compressed_bytes', -1),
                             ('alembic_revisions', []), ('mysql_version', 'MariaDB'),
                             ('backup_key', '../other.sql.gz')):
            with self.subTest(field=field):
                metadata = dict(self.metadata, **{field: value})
                self.manifest.write_text(json.dumps(metadata))
                result = self.run_restore()
                self.assertEqual(result.returncode, 1)
                self.assertFalse((self.root / 'docker.jsonl').exists())
                self.assert_cleanup()

    def test_missing_oversize_or_malformed_manifest_rejected_without_import(self):
        for raw in (b'not-json', b'null', b'[]', b'x' * 65537):
            with self.subTest(size=len(raw)):
                self.manifest.write_bytes(raw)
                result = self.run_restore()
                self.assertEqual(result.returncode, 1)
                self.assertFalse((self.root / 'docker.jsonl').exists())
                self.assert_cleanup()
        self.manifest.unlink()
        self.assertEqual(self.run_restore().returncode, 1)
        self.assert_cleanup()

    def test_checksum_size_and_gzip_validation_precede_database_access(self):
        for payload, update_manifest in ((b'broken', False),
                                         (b'X' * self.dump.stat().st_size, False),
                                         (b'not a gzip stream', True)):
            with self.subTest(payload=payload[:10]):
                self.dump.write_bytes(payload)
                if update_manifest:
                    self.metadata.update(compressed_bytes=len(payload),
                                         sha256=hashlib.sha256(payload).hexdigest())
                    self.manifest.write_text(json.dumps(self.metadata))
                result = self.run_restore()
                self.assertEqual(result.returncode, 1)
                self.assertFalse((self.root / 'docker.jsonl').exists())
                self.assert_cleanup()

    def test_nonempty_or_incompatible_target_is_never_imported(self):
        for name, value in (('BMH_NONEMPTY', '1'), ('BMH_TARGET_VERSION', '8.4.0')):
            with self.subTest(name=name):
                self.environment[name] = value
                result = self.run_restore()
                self.assertEqual(result.returncode, 1)
                self.assertFalse((self.root / 'import.sql').exists())
                self.environment.pop(name)
                self.assert_cleanup()

    def test_partial_import_failure_or_timeout_is_not_retried_or_cleaned_as_data(self):
        for mode in ('fail', 'timeout'):
            with self.subTest(mode=mode):
                (self.root / 'import.sql').unlink(missing_ok=True)
                self.environment['BMH_IMPORT'] = mode
                result = self.run_restore('--timeout', '1')
                self.assertEqual(result.returncode, 1)
                self.assertIn('partial data', result.stderr)
                self.assertNotIn('SENSITIVE', result.stderr)
                self.assertTrue((self.root / 'import.sql').exists())
                self.assert_cleanup()
                self.environment.pop('BMH_IMPORT')
                retry = self.run_restore()
                self.assertEqual(retry.returncode, 1)
                self.assertIn('not empty', retry.stderr)

    def test_wrong_restored_revision_is_not_reported_as_success(self):
        self.environment['BMH_RESTORED_REVISION'] = 'unexpected_revision'
        result = self.run_restore()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertTrue((self.root / 'import.sql').exists())
        self.assert_cleanup()

    def test_uncertain_remote_cleanup_retains_lock_and_blocks_next_restore(self):
        self.environment['BMH_CLEANUP_FAIL'] = '1'
        result = self.run_restore()
        self.assertEqual(result.returncode, 1)
        self.assertIn('Lock retained', result.stderr)
        self.assertTrue((self.root / 'state/lock').exists())
        calls = (self.root / 'docker.jsonl').read_bytes()
        self.assertEqual(self.run_restore().returncode, 1)
        self.assertEqual((self.root / 'docker.jsonl').read_bytes(), calls)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_download_denial_timeout_missing_or_wrong_pair_never_imports(self):
        self.seed_remote()
        for mode in ('denied', 'timeout'):
            with self.subTest(mode=mode):
                self.environment['BMH_FAKE_GET'] = mode
                result = self.run_restore('--timeout', '1', s3=True)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('SENSITIVE', result.stderr)
                self.assertFalse((self.root / 'docker.jsonl').exists())
                self.assert_cleanup()
        self.environment.pop('BMH_FAKE_GET')
        remote_manifest = self.root / 's3' / (KEY + '.json')
        remote_manifest.write_text(json.dumps(dict(self.metadata,
                                                  backup_key=KEY.replace('manual', 'daily') + '.sql.gz')))
        self.assertEqual(self.run_restore(s3=True).returncode, 1)
        remote_manifest.write_bytes(self.manifest.read_bytes())
        (self.root / 's3' / (KEY + '.sql.gz')).unlink()
        self.assertEqual(self.run_restore(s3=True).returncode, 1)
        self.assertFalse((self.root / 'docker.jsonl').exists())
        self.assert_cleanup()

    def test_cli_requires_exact_target_confirmation_and_protects_system_databases(self):
        for extra in (('--confirm-target', 'wrong/db'), ('--database', 'mysql'),
                      ('--database', 'db;DROP'), ('--timeout', '0'),
                      ('--container', 'wrong-container')):
            with self.subTest(extra=extra):
                result = self.run_restore(*extra)
                self.assertEqual(result.returncode, 2)
                self.assertFalse((self.root / 'state').exists())
        result = self.run_restore('--profile', 'synthetic-backup', s3=True)
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.root / 'import.sql').exists())


if __name__ == '__main__':
    unittest.main()
