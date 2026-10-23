#!/usr/bin/env python3
"""Restore a verified BMH backup into an explicitly selected, existing empty MySQL database.

S3 downloads use an operator's named AWS profile, never backup credentials from
Parameter Store. No database is created, dropped, or overwritten by this command.
A failed SQL import may leave partial data: inspect the target before retrying.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from backup_database import (
    AUTH_SHELL, BUCKET_PATTERN, CLEANUP_SHELL, MAX_PUT_BYTES, REGION_PATTERN, ROOT,
    TRACKED_AUTH_SHELL, BackupCleanupError, BackupError, checked_run, checksum,
    deployment_lock, ensure_disk_space, stop_process, validate_dump,
)

MANIFEST_LIMIT = 64 * 1024
KEY_PATTERN = r'mysql/(?:manual|daily|pre-migration)/\d{8}T\d{6}Z-[a-f0-9]{32}\.json'


def download(args, key, destination, limit):
    # Range caps downloaded bytes, including one extra byte to detect oversize.
    command = ['aws', '--profile', args.profile, '--region', args.region, 's3api',
               'get-object', '--bucket', args.bucket, '--key', key,
               '--range', f'bytes=0-{limit}', '--cli-connect-timeout', '10',
               '--cli-read-timeout', '60', '--output', 'json']
    if args.expected_bucket_owner:
        command += ['--expected-bucket-owner', args.expected_bucket_owner]
    command.append(str(destination))
    checked_run(command, 'S3 restore download', args.timeout)
    if not destination.is_file() or destination.stat().st_size > limit:
        raise BackupError('Downloaded backup object is missing or exceeds its declared size')


def read_manifest(path):
    with path.open('rb') as source:
        raw = source.read(MANIFEST_LIMIT + 1)
    if len(raw) > MANIFEST_LIMIT:
        raise BackupError('Backup manifest exceeds the supported size')
    try:
        manifest = json.loads(raw)
        if (manifest['format_version'] != 1
                or not re.fullmatch(r'[a-f0-9]{64}', manifest['sha256'])
                or type(manifest['compressed_bytes']) is not int
                or not 0 < manifest['compressed_bytes'] <= MAX_PUT_BYTES
                or not re.fullmatch(r'[A-Za-z0-9_]+', manifest['database'])
                or not re.fullmatch(r'\d+\.\d+\.\d+(?:[-+][A-Za-z0-9_.+-]+)?', manifest['mysql_version'])
                or not isinstance(manifest['alembic_revisions'], list)
                or not manifest['alembic_revisions']
                or not all(isinstance(revision, str) and re.fullmatch(r'[A-Za-z0-9_]+', revision)
                           for revision in manifest['alembic_revisions'])
                or not isinstance(manifest['backup_key'], str)
                or not re.fullmatch(KEY_PATTERN, manifest['backup_key'].removesuffix('.sql.gz') + '.json')):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise BackupError('Backup manifest is missing or invalid') from None
    return manifest


def target_query(args, query, label):
    return checked_run(['docker', 'exec', args.container, 'sh', '-ec', AUTH_SHELL,
                        'restore-inspect', 'mysql', '--user=root', '--batch',
                        '--skip-column-names', args.database, '--execute', query], label, args.timeout)


def inspect_empty_target(args, manifest):
    rows = target_query(args, 'SELECT VERSION(); '
        'SELECT (SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()) '
        '+ (SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema=DATABASE()) '
        '+ (SELECT COUNT(*) FROM information_schema.events WHERE event_schema=DATABASE());',
        'Restore target inspection').splitlines()
    if len(rows) != 2 or not re.fullmatch(r'\d+\.\d+\.\d+(?:[-+][A-Za-z0-9_.+-]+)?', rows[0]):
        raise BackupError('Could not establish the target MySQL version and emptiness')
    if rows[1] != '0':
        raise BackupError('Restore target is not empty; no data was imported')
    if rows[0].split('.')[:2] != manifest['mysql_version'].split('.')[:2]:
        raise BackupError('Target MySQL major/minor version differs from the backup')


def import_dump(args, dump):
    identity = uuid4().hex
    job = '/tmp/bmh-restore-' + identity
    checked_run(['docker', 'exec', args.container, 'mkdir', '-m', '700', job],
                'Container restore tracking setup', min(args.timeout, 15))
    # Reuse the tracked-process protocol used for dumps. Its identity environment
    # distinguishes our mysql client from unrelated processes, even after PID reuse.
    command = ['docker', 'exec', '-i', '--env', 'BMH_BACKUP_JOB_ID=' + identity,
               args.container, 'sh', '-ec', TRACKED_AUTH_SHELL, 'restore-import', job,
               'mysql', '--user=root', '--binary-mode=1', '--local-infile=0', args.database]
    decompressor = client = None
    started = time.monotonic()
    try:
        with tempfile.TemporaryFile() as errors:
            decompressor = subprocess.Popen(['gzip', '-dc', str(dump)], stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=errors)
            client = subprocess.Popen(command, stdin=decompressor.stdout,
                                      stdout=subprocess.DEVNULL, stderr=errors)
            decompressor.stdout.close()
            status = client.wait(timeout=args.timeout)
            gzip_status = decompressor.wait(timeout=max(0.1, args.timeout - (time.monotonic() - started)))
            if status or gzip_status:
                raise BackupError('Restore import failed; target may contain partial data. Inspect before retrying')
    except subprocess.TimeoutExpired:
        raise BackupError('Restore import timed out; target may contain partial data. Inspect before retrying') from None
    finally:
        try:
            stop_process(client)
            stop_process(decompressor)
        finally:
            try:
                checked_run(['docker', 'exec', args.container, 'sh', '-ec', CLEANUP_SHELL,
                             'restore-cleanup', job, identity], 'Container restore cleanup', 15)
            except (BackupError, OSError):
                raise BackupCleanupError('Container restore cleanup is uncertain. Lock retained; '
                                         'inspect the target and lock before retrying') from None


def restore(args):
    for executable in (('docker', 'gzip', 'aws') if args.bucket else ('docker', 'gzip')):
        if shutil.which(executable) is None:
            raise BackupError(f'Required command is unavailable: {executable}')
    with deployment_lock(args.state_dir), tempfile.TemporaryDirectory(
            prefix='bmh-restore-', dir=args.temporary_dir) as temporary:
        work = Path(temporary)
        manifest_path, dump = work / 'manifest.json', work / 'database.sql.gz'
        if args.bucket:
            download(args, args.manifest_key, manifest_path, MANIFEST_LIMIT)
        else:
            if args.manifest_file.is_symlink() or args.backup_file.is_symlink():
                raise BackupError('Local restore inputs must not be symlinks')
            # Snapshot inputs privately before validation, so import uses the same bytes.
            with args.manifest_file.open('rb') as source:
                manifest_path.write_bytes(source.read(MANIFEST_LIMIT + 1))
        manifest = read_manifest(manifest_path)
        ensure_disk_space(work, manifest['compressed_bytes'])
        if args.bucket:
            expected_key = args.manifest_key.removesuffix('.json') + '.sql.gz'
            if manifest['backup_key'] != expected_key:
                raise BackupError('Manifest does not identify the selected S3 backup')
            download(args, expected_key, dump, manifest['compressed_bytes'])
        else:
            if args.backup_file.stat().st_size != manifest['compressed_bytes']:
                raise BackupError('Local backup size does not match its manifest')
            shutil.copyfile(args.backup_file, dump)
        if (dump.stat().st_size != manifest['compressed_bytes']
                or checksum(dump)[0] != manifest['sha256']):
            raise BackupError('Backup size or SHA-256 checksum does not match its manifest')
        validate_dump(dump)
        inspect_empty_target(args, manifest)
        import_dump(args, dump)
        rows = target_query(args, 'SELECT version_num FROM alembic_version; '
                            'SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE();',
                            'Restored schema inspection').splitlines()
        if (len(rows) < 2 or sorted(rows[:-1]) != sorted(manifest['alembic_revisions'])
                or not rows[-1].isdigit() or int(rows[-1]) == 0):
            raise BackupError('Restored schema validation failed; inspect the target before using it')
        return {'container': args.container, 'database': args.database,
                'sha256': manifest['sha256'], 'alembic_revisions': manifest['alembic_revisions'],
                'status': 'restored'}


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--container', required=True)
    parser.add_argument('--database', required=True, help='Existing empty target database')
    parser.add_argument('--confirm-target', required=True, help='Repeat the exact container/database target')
    parser.add_argument('--backup-file', type=Path, help='Local compressed backup')
    parser.add_argument('--manifest-file', type=Path, help='Matching local backup manifest')
    parser.add_argument('--bucket', help='S3 source bucket')
    parser.add_argument('--manifest-key', help='Explicit S3 backup manifest key; never selects latest automatically')
    parser.add_argument('--region', help='S3 bucket region')
    parser.add_argument('--profile', help='Operator AWS profile with GetObject access, required for S3')
    parser.add_argument('--expected-bucket-owner')
    parser.add_argument('--state-dir', type=Path, default=ROOT / '.deploy')
    parser.add_argument('--temporary-dir', type=Path)
    parser.add_argument('--timeout', type=int, default=900)
    args = parser.parse_args(argv)
    if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', args.container)
            or not re.fullmatch(r'[A-Za-z0-9_]+', args.database)
            or args.database.lower() in ('mysql', 'sys', 'information_schema', 'performance_schema')
            or args.confirm_target != args.container + '/' + args.database or args.timeout < 1):
        parser.error('Invalid target, confirmation or timeout')
    if args.bucket:
        if (args.backup_file or args.manifest_file or not args.profile
                or not args.region or not re.fullmatch(REGION_PATTERN, args.region)
                or not re.fullmatch(BUCKET_PATTERN, args.bucket)
                or not args.manifest_key or not re.fullmatch(KEY_PATTERN, args.manifest_key)):
            parser.error('S3 restore requires a valid bucket, manifest key, region and operator profile')
    elif (not args.backup_file or not args.manifest_file or args.manifest_key or args.region
          or args.profile or args.expected_bucket_owner):
        parser.error('Local restore requires --backup-file and --manifest-file without S3 options')
    if args.expected_bucket_owner and not re.fullmatch(r'\d{12}', args.expected_bucket_owner):
        parser.error('Invalid expected bucket owner')
    return args


def main(argv=None):
    args = arguments(argv)
    previous_umask = os.umask(0o077)
    def terminate(signum, frame):
        raise SystemExit(128 + signum)
    previous_signal = signal.signal(signal.SIGTERM, terminate)
    try:
        print(json.dumps(restore(args)))
        return 0
    except KeyboardInterrupt:
        print('Restore interrupted; inspect the target before retrying.', file=sys.stderr)
        return 130
    except BackupError as error:
        print(f'Restore failed: {error}', file=sys.stderr)
        return 1
    except (OSError, ValueError, UnicodeError):
        print('Restore failed: command or file operation failed; inspect the target before retrying.', file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous_signal)
        os.umask(previous_umask)


if __name__ == '__main__':
    raise SystemExit(main())
