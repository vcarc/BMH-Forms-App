"""Offline AWS CLI double. Never imports AWS SDKs or contacts the network."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time

args = sys.argv[1:]

def option(name, default=None):
    return args[args.index(name) + 1] if name in args else default

def fail():
    print('SENSITIVE synthetic provider diagnostic', file=sys.stderr)
    raise SystemExit(19)

if 'ssm' in args:
    assert 'get-parameter' in args and '--with-decryption' in args
    assert option('--profile') is not None
    if os.getenv('BMH_EXPECT_BOOTSTRAP'):
        assert option('--profile') == 'synthetic-bootstrap'
        assert not os.getenv('AWS_SECRET_ACCESS_KEY')
    mode = os.getenv('BMH_FAKE_SSM_MODE')
    if mode == 'timeout':
        time.sleep(5)
    if mode in ('fail', 'missing'):
        fail()
    if mode == 'malformed':
        print('invalid json')
        raise SystemExit(0)
    name = option('--name').rsplit('/', 1)[-1]
    values = {'aws-access-key': 'SYNTHETICBACKUPKEY',
              'aws-secret-key': 'syntheticBackupSecret',
              'bucket': 'synthetic-backups', 'region': 'us-east-1'}
    value = values[name]
    if mode == 'empty':
        value = ''
    if mode == 'invalid-region' and name == 'region':
        value = 'invalid'
    if mode == 'invalid-bucket' and name == 'bucket':
        value = 'invalid/bucket'
    kind = 'SecureString' if name == 'aws-secret-key' and mode != 'plaintext' else 'String'
    print(json.dumps({'Value': value, 'Type': kind}))
elif 's3api' in args:
    remote = Path(os.environ['BMH_FAKE_S3'])
    key = option('--key')
    assert key.startswith('mysql/') and '..' not in key.split('/')
    target = remote / key
    profile = option('--profile')
    if 'put-object' in args:
        assert profile != 'synthetic-restore'
        if os.getenv('BMH_EXPECT_BOOTSTRAP'):
            assert profile is None
            assert os.getenv('AWS_SECRET_ACCESS_KEY') == 'syntheticBackupSecret'
            assert not any(os.getenv(n) for n in ('AWS_PROFILE', 'AWS_DEFAULT_PROFILE',
                                                 'AWS_SESSION_TOKEN', 'AWS_SECURITY_TOKEN'))
        assert option('--server-side-encryption') == 'AES256'
        assert option('--if-none-match') == '*'
        source = Path(option('--body'))
        digest = base64.b64encode(hashlib.sha256(source.read_bytes()).digest()).decode()
        assert option('--checksum-sha256') == digest
        mode = (Path(os.environ['BMH_FAKE_MODE_FILE']).read_text().strip()
                if os.getenv('BMH_FAKE_MODE_FILE') else os.getenv('BMH_FAKE_AWS_MODE'))
        if mode == 'timeout':
            time.sleep(5)
        if mode == 'fail' or (mode == 'manifest-fail' and key.endswith('.json')):
            fail()
        if target.exists():
            fail()
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        with (remote / 'requests.jsonl').open('a') as output:
            output.write(json.dumps({'key': key}) + '\n')
        print('incorrect-checksum' if mode == 'corrupt' else digest)
    elif 'get-object' in args:
        if profile != 'synthetic-restore' or os.getenv('BMH_FAKE_GET') == 'denied':
            fail()
        if os.getenv('BMH_FAKE_GET') == 'timeout':
            time.sleep(5)
        if not target.is_file():
            fail()
        end = int(option('--range').split('-')[1])
        with target.open('rb') as source:
            Path(args[-1]).write_bytes(source.read(end + 1))
        with (remote / 'downloads.jsonl').open('a') as output:
            output.write(json.dumps({'key': key}) + '\n')
        print('{}')
    else:
        raise SystemExit('Unexpected S3 operation')
elif 'cloudwatch' in args:
    assert 'put-metric-data' in args and option('--namespace') == 'BMH/Backups'
    assert option('--profile') == 'bmh-app-prod' and option('--region') == 'us-east-1'
    assert not any(os.getenv(name) for name in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY',
                                               'AWS_SESSION_TOKEN', 'AWS_SECURITY_TOKEN'))
    if os.getenv('BMH_FAKE_METRICS_FAIL'):
        fail()
    data = json.loads(option('--metric-data'))
    assert {item['MetricName'] for item in data} == {'BackupHealthy', 'Heartbeat'}
    assert all(item['StorageResolution'] == 60 and item['Unit'] == 'Count' for item in data)
    with Path(os.environ['BMH_FAKE_METRICS']).open('a') as output:
        output.write(json.dumps(data) + '\n')
    print('{}')
else:
    raise SystemExit('Unexpected AWS operation')
