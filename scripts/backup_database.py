#!/usr/bin/env python3
"""Back up an explicitly selected MySQL container locally or to S3.

Uses Python's standard library only. AWS credentials follow the normal CLI
credential chain; secrets are never accepted as command-line options. The source
container must supply MYSQL_ROOT_PASSWORD, as the existing Compose database does.
Parameter Store is the default; direct S3 and explicit local modes remain available.
No deployments, migrations or scheduling are performed by this command.
"""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
import zlib

ROOT = Path(__file__).resolve().parents[1]
MAX_PUT_BYTES = 5 * 1024 ** 3
MIN_FREE_BYTES = 256 * 1024 ** 2
DEFAULT_PARAMETER_PROFILE = 'bmh-app-prod'
HOST_SETTING_NAMES = frozenset((
    'BMH_ENVIRONMENT', 'SSM_PARAMETER_PREFIX', 'AWS_REGION', 'AWS_PROFILE',
    'BMH_BACKUP_PARAMETER_PREFIX', 'BMH_BACKUP_PARAMETER_PROFILE',
    'BMH_BACKUP_PARAMETER_REGION', 'BMH_BACKUP_SERVER', 'BMH_BACKUP_METRIC_REGION',
    'BMH_BACKUP_EXPECTED_BUCKET_OWNER',
))


def deployment_settings(state_dir):
    """Read non-secret host selection without executing shell or changing os.environ."""
    path = state_dir / 'environment'
    settings = {}
    if path.exists() or path.is_symlink():
        if state_dir.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
            raise ValueError('Host environment must be a regular file owned by the deployment user')
        if path.stat().st_size > 16384:
            raise ValueError('Host environment is too large')
        for line in path.read_text().splitlines():
            if not line or line.startswith('#'):
                continue
            name, separator, value = line.partition('=')
            if name not in HOST_SETTING_NAMES or not separator or not re.fullmatch(r'[A-Za-z0-9_./:@+\-]+', value):
                raise ValueError('Invalid non-secret host environment entry')
            if name in settings:
                raise ValueError('Duplicate host environment entry')
            settings[name] = value
    settings.update({name: os.environ[name] for name in HOST_SETTING_NAMES if name in os.environ})
    prefix = settings.get('SSM_PARAMETER_PREFIX') or ''
    environment = settings.get('BMH_ENVIRONMENT') or prefix.rsplit('/', 1)[-1] or 'prod'
    prefix = prefix or '/bmh/' + environment
    if environment not in ('prod', 'staging') or prefix != '/bmh/' + environment:
        raise ValueError('Application parameter path must match BMH_ENVIRONMENT')
    backup_prefix = settings.get('BMH_BACKUP_PARAMETER_PREFIX') or '/bmh/backup/' + environment
    if backup_prefix != '/bmh/backup/' + environment:
        raise ValueError('Backup parameter path must match BMH_ENVIRONMENT')
    profile = settings.get('BMH_BACKUP_PARAMETER_PROFILE') or 'bmh-app-' + environment
    if environment == 'staging' and (profile == DEFAULT_PARAMETER_PROFILE or settings.get('AWS_PROFILE') == DEFAULT_PARAMETER_PROFILE):
        raise ValueError('Staging must not use the production AWS profile')
    settings.update(BMH_ENVIRONMENT=environment, SSM_PARAMETER_PREFIX=prefix,
                    BMH_BACKUP_PARAMETER_PREFIX=backup_prefix,
                    BMH_BACKUP_PARAMETER_PROFILE=profile)
    return settings


DUMP_OPTIONS = (
    '--single-transaction', '--quick', '--routines', '--triggers', '--events',
    '--hex-blob', '--no-tablespaces', '--set-gtid-purged=OFF',
    '--default-character-set=utf8mb4',
)
AUTH_SHELL = 'export MYSQL_PWD="${MYSQL_ROOT_PASSWORD:?Database root password is unavailable}"; exec "$@"'

# Each dump gets an independent container-side PID marker. A disconnected Docker
# client does not guarantee that its exec process has exited inside the container.
TRACKED_AUTH_SHELL = 'printf "%s\\n" "$$" > "$1/pid"; shift; ' + AUTH_SHELL
CLEANUP_SHELL = r'''set -eu
job=$1
identity=$2
[ -d "$job" ] || exit 0
if [ -f "$job/pid" ]; then
    read -r pid < "$job/pid"
    case "$pid" in ''|*[!0-9]*) exit 1;; esac
    owns_process() {
        [ -r "/proc/$pid/environ" ] &&
        tr '\000' '\n' < "/proc/$pid/environ" 2>/dev/null |
            grep -Fxq "BMH_BACKUP_JOB_ID=$identity"
    }
    if owns_process; then
        kill "$pid" 2>/dev/null || true
        for attempt in 1 2 3 4 5; do
            owns_process || break
            sleep 1
        done
        if owns_process; then
            kill -KILL "$pid" 2>/dev/null || true
            for attempt in 1 2 3; do
                owns_process || break
                sleep 1
            done
            if owns_process; then exit 1; fi
        fi
    fi
fi
rm -f "$job/pid"
rmdir "$job"
'''


class BackupError(RuntimeError):
    """Safe diagnostic without subprocess output or credential values."""


class BackupCleanupError(BackupError):
    """Remote cleanup is uncertain; retain the lock for operator inspection."""


@contextmanager
def deployment_lock(state, owner_pid=None):
    if state.is_symlink():
        raise BackupError('Deployment state must not be a symlink')
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = state / 'lock'
    if owner_pid is not None:
        if (lock.is_symlink() or (lock / 'pid').is_symlink()
                or owner_pid != os.getppid()
                or (lock / 'pid').read_text().strip() != str(owner_pid)
                or (lock / 'retain').exists()):
            raise BackupError('Invalid inherited deployment lock; backup stopped')
        try:
            yield
        except BackupCleanupError:
            (lock / 'retain').write_text('Container dump cleanup requires inspection\n')
            raise
        return
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError:
        raise BackupError('Another backup or deployment owns the lock; nothing was backed up') from None
    release = True
    try:
        (lock / 'pid').write_text(str(os.getpid()) + '\n')
        yield
    except BackupCleanupError:
        release = False
        raise
    finally:
        if release:
            (lock / 'pid').unlink(missing_ok=True)
            lock.rmdir()


def checked_run(command, label, timeout, environment=None):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=timeout, check=False,
                                env=dict(os.environ if environment is None else environment,
                                         AWS_PAGER='', AWS_CLI_AUTO_PROMPT='off',
                                         AWS_MAX_ATTEMPTS='3', AWS_RETRY_MODE='standard'))
    except subprocess.TimeoutExpired:
        raise BackupError(f'{label} timed out') from None
    if result.returncode:
        # Database/SDK diagnostics may contain sensitive details. Never relay them.
        raise BackupError(f'{label} failed (exit {result.returncode})')
    return result.stdout.decode('utf-8').strip()


REGION_PATTERN = r'[a-z]{2}(?:-[a-z]+)+-\d+'
BUCKET_PATTERN = r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]'


def atomic_json(path, value):
    """Replace one small status file atomically; retain no status history."""
    if path.parent.is_symlink():
        raise BackupError('Backup status directory must not be a symlink')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            os.chmod(output.fileno(), 0o600)
            json.dump(value, output)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def profile_environment(profile):
    """Explicit host profiles must not inherit exported application credentials."""
    environment = dict(os.environ)
    if profile:
        for key in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN',
                    'AWS_SECURITY_TOKEN', 'AWS_REGION', 'AWS_DEFAULT_REGION'):
            environment.pop(key, None)
    return environment


def get_parameter(name, region, timeout, profile=None, secure=False):
    command = ['aws']
    if profile:
        command += ['--profile', profile]
    if region:
        command += ['--region', region]
    command += ['ssm', 'get-parameter', '--name', name, '--with-decryption',
                '--query', 'Parameter', '--output', 'json',
                '--cli-connect-timeout', '10', '--cli-read-timeout', '30']
    environment = profile_environment(profile)
    raw = checked_run(command, 'Parameter Store retrieval', min(timeout, 60), environment)
    try:
        parameter = json.loads(raw)
        value = parameter['Value']
        if (parameter['Type'] not in ('String', 'SecureString')
                or (secure and parameter['Type'] != 'SecureString')
                or not isinstance(value, str) or not value.strip()):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise BackupError('Parameter Store returned a missing or invalid setting') from None
    return value


def parameter_store_settings(args):
    """Retrieve with the bootstrap identity; use backup keys only for S3 calls."""
    settings = {}
    for name in ('aws-access-key', 'aws-secret-key', 'bucket', 'region'):
        value = get_parameter(args.parameter_prefix + '/' + name, args.parameter_region,
                              args.timeout, profile=args.parameter_profile,
                              secure=name == 'aws-secret-key')
        if value != value.strip():
            raise BackupError('Parameter Store returned an invalid backup setting')
        settings[name] = value
    if (not re.fullmatch(BUCKET_PATTERN, settings['bucket'])
            or not re.fullmatch(REGION_PATTERN, settings['region'])
            or not re.fullmatch(r'[A-Za-z0-9]+', settings['aws-access-key'])
            or not re.fullmatch(r'[A-Za-z0-9/+=]+', settings['aws-secret-key'])):
        raise BackupError('Parameter Store returned an invalid backup setting')
    environment = dict(os.environ)
    # A bootstrap session token must never be combined with the IAM user's keys.
    for name in ('AWS_PROFILE', 'AWS_DEFAULT_PROFILE', 'AWS_SESSION_TOKEN',
                 'AWS_SECURITY_TOKEN', 'AWS_ROLE_ARN', 'AWS_WEB_IDENTITY_TOKEN_FILE',
                 'AWS_ROLE_SESSION_NAME'):
        environment.pop(name, None)
    environment['AWS_ACCESS_KEY_ID'] = settings['aws-access-key']
    environment['AWS_SECRET_ACCESS_KEY'] = settings['aws-secret-key']
    args.bucket, args.region = settings['bucket'], settings['region']
    return environment


def source_metadata(container, database, timeout):
    image = checked_run(['docker', 'inspect', '--format', '{{.Image}}', container],
                        'Database container inspection', timeout)
    query = (
        'SELECT VERSION(); SELECT version_num FROM alembic_version; '
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
        "AND table_type='BASE TABLE' AND engine <> 'InnoDB';"
    )
    rows = checked_run([
        'docker', 'exec', container, 'sh', '-ec', AUTH_SHELL, 'backup',
        'mysql', '--user=root', '--batch', '--skip-column-names', database,
        '--execute', query,
    ], 'Database revision inspection', timeout).splitlines()
    if len(rows) < 3 or not all(re.fullmatch(r'[A-Za-z0-9_.+-]+', row) for row in rows):
        raise BackupError('Database version or Alembic revision is missing or invalid')
    if rows[-1] != '0':
        raise BackupError('Non-InnoDB tables require a different consistency strategy; backup stopped')
    return {'source_image_id': image, 'mysql_version': rows[0], 'alembic_revisions': rows[1:-1]}


def stop_process(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def ensure_disk_space(directory, required=0):
    """Check headroom; this does not reserve space against unrelated writers."""
    if shutil.disk_usage(directory).free < MIN_FREE_BYTES + required:
        raise BackupError('Insufficient free disk space; backup stopped before filling the filesystem')


def write_compressed_chunk(output, chunk, size, directory):
    if size + len(chunk) > MAX_PUT_BYTES:
        raise BackupError('Backup exceeds the supported 5 GiB compressed limit')
    ensure_disk_space(directory, len(chunk))
    output.write(chunk)
    return size + len(chunk)


def dump_database(container, database, destination, timeout):
    """Stream through gzip; wait for both commands and remove partials on failure."""
    ensure_disk_space(destination.parent)
    identity = uuid4().hex
    remote_job = '/tmp/bmh-backup-' + identity
    checked_run(['docker', 'exec', container, 'mkdir', '-m', '700', remote_job],
                'Container backup tracking setup', min(timeout, 15))
    command = ['docker', 'exec', '--env', 'BMH_BACKUP_JOB_ID=' + identity,
               container, 'sh', '-ec', TRACKED_AUTH_SHELL, 'backup', remote_job,
               'mysqldump', '--user=root', *DUMP_OPTIONS, database]
    dump = compressor = None
    started = time.monotonic()
    try:
        with destination.open('xb') as output, tempfile.TemporaryFile() as errors:
            dump = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=errors)
            compressor = subprocess.Popen(['gzip', '-1', '-c'], stdin=dump.stdout,
                                          stdout=subprocess.PIPE, stderr=errors)
            dump.stdout.close()
            size = 0
            # Read bounded chunks and enforce timeout even when the dump stalls.
            with selectors.DefaultSelector() as selector:
                selector.register(compressor.stdout, selectors.EVENT_READ)
                while True:
                    remaining = timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, timeout)
                    if not selector.select(min(remaining, 0.25)):
                        continue
                    chunk = os.read(compressor.stdout.fileno(), 64 * 1024)
                    if not chunk:
                        break
                    size = write_compressed_chunk(output, chunk, size, destination.parent)
            dump_status = dump.wait(timeout=max(0.1, timeout - (time.monotonic() - started)))
            gzip_status = compressor.wait(timeout=max(0.1, timeout - (time.monotonic() - started)))
            if dump_status or gzip_status:
                raise BackupError('Database dump or compression failed; no backup was uploaded')
    except subprocess.TimeoutExpired:
        raise BackupError('Database dump timed out; no backup was uploaded') from None
    finally:
        try:
            stop_process(compressor)
            stop_process(dump)
            if compressor is not None and compressor.stdout is not None:
                compressor.stdout.close()
        finally:
            try:
                checked_run(['docker', 'exec', container, 'sh', '-ec', CLEANUP_SHELL,
                             'backup-cleanup', remote_job, identity],
                            'Container dump cleanup', 15)
            except (BackupError, OSError):
                raise BackupCleanupError(
                    'Container dump cleanup could not be confirmed. Deployment lock retained; '
                    'inspect the source container and lock before retrying'
                ) from None
    validate_dump(destination)


def validate_dump(destination):
    """Check the complete gzip stream/CRC and schema without buffering the dump."""
    sql_bytes = 0
    has_schema = False
    tail = b''
    try:
        with gzip.open(destination, 'rb') as source:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                sql_bytes += len(chunk)
                has_schema = has_schema or b'CREATE TABLE' in tail + chunk
                tail = chunk[-32:]
    except (OSError, EOFError, zlib.error):
        raise BackupError('Compressed backup validation failed') from None
    if not sql_bytes or not has_schema:
        raise BackupError('Dump contains no table definitions; database operation stopped')


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest(), base64.b64encode(digest.digest()).decode('ascii')


def upload(args, path, key, environment=None):
    size = path.stat().st_size
    if size > MAX_PUT_BYTES:
        raise BackupError('Backup exceeds the supported 5 GiB single-upload limit')
    _, encoded = checksum(path)
    command = ['aws', '--region', args.region]
    if args.profile:
        command += ['--profile', args.profile]
    command += [
        's3api', 'put-object', '--bucket', args.bucket, '--key', key,
        '--body', str(path), '--server-side-encryption', 'AES256',
        '--checksum-algorithm', 'SHA256', '--checksum-sha256', encoded,
        '--if-none-match', '*', '--cli-connect-timeout', '10', '--cli-read-timeout', '60',
        '--query', 'ChecksumSHA256', '--output', 'text',
    ]
    if args.expected_bucket_owner:
        command += ['--expected-bucket-owner', args.expected_bucket_owner]
    confirmed = checked_run(command, 'S3 upload', args.timeout, environment=environment)
    if confirmed != encoded:
        raise BackupError('S3 did not confirm the expected checksum; backup is not marked complete')


def save_local(args, dump, manifest_path, identifier):
    """Publish a complete pair; retain only three owned, completed local pairs."""
    directory = args.local_directory
    filename = 'backup_before_migration_' + identifier
    destination = directory / (filename + '.sql.gz')
    manifest = directory / (filename + '.json')
    os.replace(dump, destination)
    os.replace(manifest_path, manifest)
    completed = []
    for candidate in directory.glob('backup_before_migration_*.json'):
        if not re.fullmatch(r'backup_before_migration_\d{8}T\d{6}Z-[a-f0-9]{32}\.json', candidate.name):
            continue
        data = candidate.with_suffix('.sql.gz')
        if candidate.is_symlink() or data.is_symlink() or not data.is_file():
            continue
        completed.append(candidate)
    # Include the migration script's older uncompressed dumps in the same limit.
    for candidate in directory.glob('backup_before_migration_*.sql'):
        if (re.fullmatch(r'backup_before_migration_\d{8}_\d{6}(?:-\d+)?\.sql', candidate.name)
                and not candidate.is_symlink() and candidate.is_file()):
            completed.append(candidate)
    older = sorted((p for p in completed if p != manifest),
                   key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    for old in older[2:]:
        if old.suffix == '.json':
            old.with_suffix('.sql.gz').unlink()
        old.unlink()
    return {'backup_file': str(destination), 'manifest_file': str(manifest),
            'compressed_bytes': destination.stat().st_size}


def database_is_empty(args):
    count = checked_run(['docker', 'exec', args.container, 'sh', '-ec', AUTH_SHELL,
                         'backup', 'mysql', '--user=root', '--batch', '--skip-column-names',
                         args.database, '--execute',
                         'SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE();'],
                        'Empty database inspection', args.timeout)
    if not re.fullmatch(r'\d+', count):
        raise BackupError('Could not establish whether the database is empty')
    return count == '0'


def resolve_database_container(project, timeout):
    """Discover the current Compose DB without loading app secrets or starting services."""
    containers = checked_run([
        'docker', 'ps', '--filter', 'label=com.docker.compose.project=' + project,
        '--filter', 'label=com.docker.compose.service=db', '--format', '{{.ID}}',
    ], 'Scheduled database discovery', timeout).splitlines()
    if len(containers) != 1 or not re.fullmatch(r'[a-f0-9]{12,64}', containers[0]):
        raise BackupError('Expected exactly one running Compose database; backup stopped')
    return containers[0]


def backup(args):
    for executable in (('docker', 'gzip') if args.local_directory else ('docker', 'gzip', 'aws')):
        if shutil.which(executable) is None:
            raise BackupError(f'Required command is unavailable: {executable}')
    if args.local_directory:
        if args.local_directory.is_symlink():
            raise BackupError('Local backup directory must not be a symlink')
        args.local_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        args.local_directory.chmod(0o700)
    with deployment_lock(args.state_dir, args.lock_owner_pid), tempfile.TemporaryDirectory(
        prefix='bmh-backup-', dir=args.local_directory or args.temporary_dir,
    ) as temporary:
        if args.compose_project:
            args.container = resolve_database_container(args.compose_project, min(args.timeout, 30))
        s3_environment = parameter_store_settings(args) if args.parameter_prefix else None
        work = Path(temporary)
        if args.allow_empty_database and database_is_empty(args):
            return {'skipped': 'empty-database', 'database': args.database}
        metadata = source_metadata(args.container, args.database, args.timeout)
        instant = datetime.now(timezone.utc)
        identifier = instant.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex
        key = f'mysql/{args.kind}/{identifier}.sql.gz'
        dump = work / 'database.sql.gz'
        dump_database(args.container, args.database, dump, args.timeout)
        digest, _ = checksum(dump)
        manifest = dict(metadata, format_version=1, database=args.database,
                        kind=args.kind, created_at=instant.isoformat(),
                        source_container=args.container,
                        backup_key=key, compressed_bytes=dump.stat().st_size, sha256=digest)
        manifest_path = work / 'manifest.json'
        manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
        if args.local_directory:
            return save_local(args, dump, manifest_path, identifier)
        upload(args, dump, key, s3_environment)
        # Publish the manifest last: its presence marks a completed backup pair.
        # If this fails the uploaded dump remains recoverable, but is not reported
        # successful. S3 Lifecycle removes such orphaned objects automatically.
        manifest_key = key.removesuffix('.sql.gz') + '.json'
        upload(args, manifest_path, manifest_key, s3_environment)
        result = {'bucket': args.bucket, 'backup_key': key, 'manifest_key': manifest_key,
                  'compressed_bytes': manifest['compressed_bytes']}
        if args.kind == 'daily':
            atomic_json(args.state_dir / 'backup-status' / 'daily-success.json',
                        dict(result, kind='daily', environment=args.environment, completed_at=datetime.now(timezone.utc).isoformat()))
        return result


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--container', help='Explicit source MySQL container name or ID')
    source.add_argument('--compose-project', help='Discover the running db service of this exact Compose project')
    parser.add_argument('--local-directory', type=Path, help='Store locally instead of S3; retain three completed pairs')
    parser.add_argument('--lock-owner-pid', type=int, help='Internal: borrow the direct parent migration process lock')
    parser.add_argument('--allow-empty-database', action='store_true', help='Permit initialization only when the source database has no tables')
    parser.add_argument('--bucket', help='Required in direct mode')
    parser.add_argument('--region', help='S3 bucket region, not Parameter Store region')
    parser.add_argument('--profile', help='Optional local AWS CLI profile; environment credentials also work')
    parser.add_argument('--parameter-prefix', help='Load backup keys, bucket and region from this SSM path')
    parser.add_argument('--parameter-region', help='Override the Parameter Store region; otherwise use the bootstrap profile region')
    parser.add_argument('--parameter-profile', help='Bootstrap profile used only for SSM (default: selected environment profile)')
    parser.add_argument('--expected-bucket-owner', help='Optional 12-digit AWS account ID')
    parser.add_argument('--kind', choices=('manual', 'daily', 'pre-migration'), default='manual')
    parser.add_argument('--database', default='bmh_db')
    parser.add_argument('--state-dir', type=Path, default=ROOT / '.deploy',
                        help='Deployment state directory; backups share its lock')
    parser.add_argument('--temporary-dir', type=Path, help='Parent for private temporary files')
    parser.add_argument('--timeout', type=int, default=900, help='Maximum seconds per operation')
    parser.epilog = ('Uploads support compressed backups up to 5 GiB. Successful and failed runs '
                     'remove local temporary files. Uncertain container cleanup retains the deployment '
                     'lock for inspection; do not clear a lock without checking its owner.')
    args = parser.parse_args(argv)
    try:
        settings = deployment_settings(args.state_dir)
    except (ValueError, OSError, UnicodeError) as error:
        parser.error(str(error) if isinstance(error, ValueError) else 'Unable to read host environment')
    args.environment = settings['BMH_ENVIRONMENT']
    if not args.container and not args.compose_project:
        args.compose_project = ROOT.name.lower()
    if not args.local_directory and not args.bucket and not args.region:
        args.parameter_prefix = args.parameter_prefix or settings['BMH_BACKUP_PARAMETER_PREFIX']
    if args.parameter_prefix:
        args.parameter_profile = args.parameter_profile or settings['BMH_BACKUP_PARAMETER_PROFILE']
        args.parameter_region = args.parameter_region or settings.get('BMH_BACKUP_PARAMETER_REGION')
        args.expected_bucket_owner = args.expected_bucket_owner or settings.get('BMH_BACKUP_EXPECTED_BUCKET_OWNER')
        if args.environment == 'staging' and (args.parameter_prefix != settings['BMH_BACKUP_PARAMETER_PREFIX'] or args.parameter_profile == DEFAULT_PARAMETER_PROFILE):
            parser.error('Staging backup must use its own parameter path and AWS profile')
    if args.local_directory:
        if any((args.bucket, args.region, args.profile, args.parameter_prefix,
                args.parameter_region, args.parameter_profile, args.expected_bucket_owner)):
            parser.error('Local backups cannot be combined with S3 or Parameter Store options')
    elif args.parameter_prefix:
        if args.bucket or args.region or args.profile:
            parser.error('Parameter Store mode cannot be combined with --bucket, --region or --profile')
        if (not re.fullmatch(r'/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*', args.parameter_prefix)
                or any(part in ('.', '..') for part in args.parameter_prefix.split('/'))
                or (args.parameter_region is not None
                    and not re.fullmatch(REGION_PATTERN, args.parameter_region))):
            parser.error('Parameter Store mode requires a valid prefix and optional valid region')
    elif not args.bucket or not args.region or args.parameter_region or args.parameter_profile:
        parser.error('Direct mode requires --bucket and --region; SSM options require --parameter-prefix')
    for field, pattern in (
        ('container', r'[A-Za-z0-9][A-Za-z0-9_.-]*'),
        ('compose_project', r'[a-z0-9][a-z0-9_-]*'),
        ('database', r'[A-Za-z0-9_]+'),
        ('region', REGION_PATTERN),
        ('bucket', BUCKET_PATTERN),
    ):
        if getattr(args, field) is not None and not re.fullmatch(pattern, getattr(args, field)):
            parser.error(f'Invalid {field}')
    if args.expected_bucket_owner and not re.fullmatch(r'\d{12}', args.expected_bucket_owner):
        parser.error('Invalid expected bucket owner')
    if args.timeout < 1:
        parser.error('Timeout must be positive')
    return args


def main(argv=None):
    args = arguments(argv)
    previous_umask = os.umask(0o077)
    def terminate(signum, frame):
        raise SystemExit(128 + signum)
    previous_signal = signal.signal(signal.SIGTERM, terminate)
    try:
        print(json.dumps(backup(args)))
        return 0
    except KeyboardInterrupt:
        print('Backup interrupted; temporary files and lock released.', file=sys.stderr)
        return 130
    except BackupError as error:
        print(f'Backup failed: {error}', file=sys.stderr)
        return 1
    except (OSError, ValueError, UnicodeError):
        print('Backup failed: local command or filesystem operation failed.', file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous_signal)
        os.umask(previous_umask)


if __name__ == '__main__':
    raise SystemExit(main())
