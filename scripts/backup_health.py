#!/usr/bin/env python3
"""Publish backup health and heartbeat to CloudWatch; alarms/SNS deliver alerts.

Uses only the standard library and AWS CLI. No Flask, SMTP, SSM reads or local
notification state. Requires cloudwatch:PutMetricData for BMH/Backups only.
"""
import argparse
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import pwd
import re
import sys

from backup_database import (
    ROOT, REGION_PATTERN, DEFAULT_PARAMETER_PROFILE, BackupError, checked_run,
    profile_environment,
)

NAMESPACE = 'BMH/Backups'
DIMENSIONS = [{'Name': 'Environment', 'Value': 'prod'},
              {'Name': 'Server', 'Value': 'bmh-forms-app'}]
DEFAULT_REGION = 'us-east-1'  # CloudWatch, independently of the SSM profile region.


def read_success(directory):
    path = directory / 'backup-status/daily-success.json'
    if directory.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        raise ValueError('Backup success path must not be a symlink')
    if not path.exists():
        return None
    with path.open('rb') as source:
        data = source.read(16385)
    if len(data) > 16384:
        raise ValueError('Backup success record is too large')
    return json.loads(data)


def evaluate(success, active_state, now, max_age):
    if active_state == 'failed':
        return 'failed'
    if success is None:
        return 'missing'
    try:
        completed = datetime.fromisoformat(success['completed_at'])
        if (completed.tzinfo is None or success['kind'] != 'daily'
                or not isinstance(success['bucket'], str) or not success['bucket']
                or not re.fullmatch(r'mysql/daily/\d{8}T\d{6}Z-[a-f0-9]{32}\.json', success['manifest_key'])
                or completed > now + timedelta(minutes=5)):
            return 'invalid'
        return 'overdue' if now - completed > timedelta(hours=max_age) else 'healthy'
    except (ValueError, TypeError, KeyError):
        return 'invalid'


def check(args, now=None):
    now = now or datetime.now(timezone.utc)
    # A failed systemctl query must not be mistaken for a healthy job. No metric
    # is published on monitoring errors; the external heartbeat alarm catches it.
    unit = 'bmh-backup@' + pwd.getpwuid(os.getuid()).pw_name + '.service'
    active_state = checked_run(['systemctl', 'show', unit, '--property=ActiveState', '--value'],
                               'Backup service state query', 30).strip()
    if active_state not in ('active', 'activating', 'deactivating', 'inactive', 'failed', 'reloading'):
        raise BackupError('Unexpected backup service state')
    try:
        success = read_success(args.state_dir)
    except (ValueError, OSError, UnicodeError):
        success = {}  # An unreadable record is unhealthy, never a fresh success.
    status = evaluate(success, active_state, now, args.max_age_hours)
    values = {'BackupHealthy': int(status == 'healthy'), 'Heartbeat': 1}
    data = [dict(MetricName=name, Dimensions=DIMENSIONS, Value=value,
                 Unit='Count', StorageResolution=60, Timestamp=now.isoformat())
            for name, value in values.items()]
    environment = profile_environment(args.profile)
    environment.update(AWS_PAGER='', AWS_CLI_AUTO_PROMPT='off',
                       AWS_MAX_ATTEMPTS='3', AWS_RETRY_MODE='standard')
    checked_run(['aws', '--profile', args.profile, '--region', args.region, 'cloudwatch',
                 'put-metric-data', '--namespace', NAMESPACE, '--metric-data', json.dumps(data),
                 '--cli-connect-timeout', '10', '--cli-read-timeout', '30'],
                'CloudWatch metric publication', 60, environment)
    return {'status': status, 'metrics_published': True}


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, default=ROOT / '.deploy')
    parser.add_argument('--profile', default=DEFAULT_PARAMETER_PROFILE)
    parser.add_argument('--region', default=DEFAULT_REGION, help='CloudWatch region, not SSM region')
    parser.add_argument('--max-age-hours', type=float, default=30)
    args = parser.parse_args(argv)
    if (not re.fullmatch(REGION_PATTERN, args.region) or not args.profile.strip()
            or not 0 < args.max_age_hours < 8760):
        parser.error('Invalid region, profile or monitoring interval')
    return args


def main(argv=None):
    args = arguments(argv)
    try:
        print(json.dumps(check(args)))
        return 0
    except BackupError as error:
        print(f'Backup monitoring failed: {error}', file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, UnicodeError):
        print('Backup monitoring failed; inspect configuration and retry.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
