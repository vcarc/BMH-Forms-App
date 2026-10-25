#!/usr/bin/env python3
"""Staging workflow inputs, reviewed Terraform plans and host commissioning."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / 'infra/environments/staging'
PLAN = ROOT / 'test-artifacts/staging-plan'


def command(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def configuration():
    values = json.loads(os.environ['STAGING_TFVARS'])
    account = values.get('aws_account_id', '')
    role = os.environ['AWS_ROLE']
    if (not re.fullmatch(r'[0-9]{12}', account)
            or role != f'arn:aws:iam::{account}:role/bmh-github-staging'
            or values.get('manage_environment') is not True
            or values.get('secret_versions') or values.get('secret_values')
            or values.get('host_user_name') != 'bmh-app-staging'
            or not values.get('dns_record')
            or values['dns_record']['name'] != values.get('app_parameters', {}).get('domain')):
        raise ValueError('Use enabled staging inputs, its scoped role, managed DNS and no Terraform secret values.')
    bucket = os.environ['TF_STATE_BUCKET']
    if not re.fullmatch(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]', bucket):
        raise ValueError('Set TF_STATE_BUCKET to the bootstrap state bucket.')
    return values, dict(bucket=bucket, key='bmh/staging/terraform.tfstate',
                        region=os.environ.get('TF_STATE_REGION', 'us-east-1'), encrypt=True,
                        use_lockfile=True, allowed_account_ids=[account])


def fingerprint():
    return hashlib.sha256(json.dumps(configuration(), sort_keys=True).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc)


def deadline(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise ValueError('Staging has no valid UTC expiry; review its infrastructure configuration.')
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def configure():
    values, backend = configuration()
    operation = os.environ.get('OPERATION', 'read')
    if operation == 'plan':
        hours = int(os.environ.get('STAGING_HOURS') or '24')
        if hours not in (4, 8, 24):
            raise ValueError('Choose a staging lifetime of 4, 8 or 24 hours.')
        values.update(instance_enabled=True,
                      staging_expires_at=(now() + timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ'))
    elif operation in ('plan-cleanup', 'cleanup', 'expire'):
        values.update(instance_enabled=False, staging_expires_at=None)
    for path, value in [(STAGING / 'terraform.tfvars.json', values), (STAGING / 'backend.hcl', backend)]:
        # These paths are ignored by Git and never uploaded as artifacts.
        with open(path, 'w', opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
            if path.suffix == '.json':
                json.dump(value, stream)
            else:
                stream.write(''.join(key + ' = ' + json.dumps(item) + '\n' for key, item in value.items()))


def plan_metadata():
    return dict(revision=os.environ['GITHUB_SHA'], repository=os.environ['GITHUB_REPOSITORY'],
                configuration=fingerprint(), sha256=hashlib.sha256((PLAN / 'staging.tfplan').read_bytes()).hexdigest())


def record_plan():
    values = json.loads((STAGING / 'terraform.tfvars.json').read_text())
    (PLAN / 'metadata.json').write_text(json.dumps(dict(plan_metadata(), run=os.environ['GITHUB_RUN_ID'],
        instance_enabled=values.get('instance_enabled', False), expires_at=values.get('staging_expires_at'))))


def check_plan_run():
    run = os.environ['PLAN_RUN']
    if not re.fullmatch(r'[0-9]+', run):
        raise ValueError('Select a successful plan run ID.')
    request = urllib.request.Request(
        'https://api.github.com/repos/' + os.environ['GITHUB_REPOSITORY'] + '/actions/runs/' + run,
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'], 'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.load(response)
    if (data['conclusion'] != 'success' or data['head_branch'] != 'main'
            or data['head_sha'] != os.environ['GITHUB_SHA'] or data['event'] != 'workflow_dispatch'
            or data['path'] != '.github/workflows/infrastructure.yml'):
        raise ValueError('The plan must be a successful infrastructure run from this main-branch commit.')


def check_plan():
    metadata = json.loads((PLAN / 'metadata.json').read_text())
    base = dict(plan_metadata(), run=os.environ['PLAN_RUN'])
    expected = dict(base, instance_enabled=metadata.get('instance_enabled'), expires_at=metadata.get('expires_at'))
    if metadata != expected or not isinstance(metadata.get('instance_enabled'), bool):
        raise ValueError('The saved plan does not match this commit, configuration or selected run.')
    if metadata['instance_enabled']:
        if deadline(metadata['expires_at']) <= now():
            raise ValueError('This staging plan has expired; create a new plan.')
    else:
        validate_cleanup_plan()


def validate_cleanup_plan():
    """Only transient staging deletions may pass an unattended cleanup."""
    values, _ = configuration()
    data = json.loads(command('terraform', '-chdir=' + str(STAGING), 'show', '-json', str(PLAN / 'staging.tfplan')))
    if data.get('variables', {}).get('instance_enabled', {}).get('value') is not False:
        raise ValueError('Cleanup must explicitly disable staging compute.')
    prefix = 'module.environment[0].'
    allowed = {
        prefix + 'aws_lightsail_instance.staging[0]',
        prefix + 'aws_lightsail_instance_public_ports.app[0]',
        prefix + 'aws_route53_record.app[0]',
        prefix + 'aws_cloudwatch_metric_alarm.backups["health"]',
        prefix + 'aws_cloudwatch_metric_alarm.backups["heartbeat"]',
    }
    for resource in data.get('resource_changes', []):
        actions = resource['change']['actions']
        if actions == ['no-op'] or (resource.get('mode') == 'data' and actions == ['read']):
            continue
        if resource['address'] not in allowed or actions != ['delete']:
            raise ValueError('Cleanup would change durable or unexpected resources; review a normal infrastructure plan.')
        if resource['type'] == 'aws_lightsail_instance':
            before = resource['change']['before']
            tags = before.get('tags_all', {})
            if (before.get('name') != values['instance_name']
                    or tags.get('Project') != 'BMH' or tags.get('Environment') != 'staging'):
                raise ValueError('Cleanup instance identity does not match staging.')
        if resource['type'] == 'aws_route53_record':
            before = resource['change']['before']
            dns = values['dns_record']
            if (before.get('name', '').rstrip('.') != dns['name']
                    or before.get('zone_id') != dns['zone_id'] or before.get('type') != 'A'):
                raise ValueError('Cleanup DNS identity does not match staging.')


def read_outputs():
    return json.loads(command('terraform', '-chdir=' + str(STAGING), 'output', '-json'))


def is_due(outputs):
    active = outputs.get('instance_enabled', {}).get('value', False)
    if not isinstance(active, bool):
        raise ValueError('Invalid staging lifecycle output.')
    return active and deadline(outputs['staging_expires_at']['value']) <= now()


def check_expiry():
    # The scheduled idle check needs only one S3 GET, not a Terraform/provider install.
    _, backend = configuration()
    with tempfile.TemporaryDirectory(prefix='bmh-state-', dir=os.getenv('RUNNER_TEMP')) as temporary:
        path = Path(temporary) / 'state.json'
        result = subprocess.run(['aws', 's3api', 'get-object', '--bucket', backend['bucket'],
            '--key', backend['key'], '--region', backend['region'], str(path)],
            capture_output=True, text=True, timeout=30)
        if result.returncode:
            if '(NoSuchKey)' not in result.stderr:
                raise ValueError('Unable to inspect the staging deadline.')
            outputs = {}
        else:
            outputs = json.loads(path.read_text()).get('outputs', {})
        due = is_due(outputs)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        stream.write('cleanup_due=' + str(due).lower() + '\n')


def cleanup():
    outputs = read_outputs()
    if not outputs.get('instance_enabled', {}).get('value', False):
        print('Staging is already inactive; durable resources retained.')
        return
    if os.environ.get('OPERATION') == 'expire' and not is_due(outputs):
        print('Staging has not expired; no changes made.')
        return
    # Refuse a wrong account/host/domain before preparing any deletion.
    state_outputs()
    PLAN.mkdir(parents=True, exist_ok=True)
    subprocess.run(['terraform', '-chdir=' + str(STAGING), 'plan', '-input=false',
                    '-out=' + str(PLAN / 'staging.tfplan')], check=True)
    validate_cleanup_plan()
    subprocess.run(['terraform', '-chdir=' + str(STAGING), 'apply', '-input=false',
                    str(PLAN / 'staging.tfplan')], check=True)
    print('Staging server, firewall, DNS and active alarms removed; durable resources retained.')


def deployment_target():
    outputs = read_outputs()
    if not outputs.get('instance_enabled', {}).get('value', False):
        values = dict(active='false')
        print('Staging is inactive. Create and apply its infrastructure plan when a release needs review.')
    else:
        if is_due(outputs):
            raise ValueError('Staging has expired; renew it with a reviewed infrastructure plan before deploying.')
        _, host, _ = state_outputs()
        values = dict(active='true', instance=outputs['instance_name']['value'], region=host['bmh_region'])
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        stream.write(''.join(key + '=' + value + '\n' for key, value in values.items()))


def state_outputs():
    values, _ = configuration()
    outputs = read_outputs()
    host = outputs['host_configuration']['value']
    domain = outputs['domain']['value']
    if (host['bmh_environment'] != 'staging' or host['bmh_account_id'] != values['aws_account_id']
            or domain != values['app_parameters']['domain']
            or outputs['instance_name']['value'] != values['instance_name']
            or host['bmh_enable_backups'] != host['bmh_enable_backup_monitoring']):
        raise ValueError('Applied staging outputs do not match the commissioned configuration.')
    return outputs, host, domain


# Fixed program sent over verified SSH. Only staging certificate files are handled.
CERTIFICATES = r"""import io, os, pathlib, pwd, re, sys, tarfile
root = pathlib.Path('/opt/bmh-forms-app/nginx/ssl')
operation, domain = sys.argv[1:]
if not re.fullmatch(r'[a-z0-9.-]+', domain) or '..' in domain:
    raise ValueError('Invalid certificate domain')
for folder in [root, root.parent, root.parent.parent]:
    if folder.is_symlink():
        raise ValueError('Symlinked installation path')
if operation == 'save':
    if not all((root / 'live' / domain / name).is_file() for name in ('fullchain.pem', 'privkey.pem')):
        sys.exit(3)
    with tarfile.open(fileobj=sys.stdout.buffer, mode='w|gz') as archive:
        archive.add(root, arcname='.')
elif operation == 'restore':
    data = sys.stdin.buffer.read(8388609)
    if len(data) > 8388608:
        raise ValueError('Archive exceeds limit')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        members = archive.getmembers()
        if len(members) > 1000 or sum(m.size for m in members) > 16777216:
            raise ValueError('Archive exceeds limit')
        for member in members:
            path = pathlib.PurePosixPath(member.name)
            if path.is_absolute() or '..' in path.parts or not (member.isfile() or member.isdir() or member.issym()):
                raise ValueError('Unsafe archive entry')
            member.mode &= 0o777
            member.uid, member.gid = os.getuid(), os.getgid()
            member.uname = member.gname = None
            name = str(path)
            if member.issym():
                flat = {'cert.pem': 'live/' + domain + '/fullchain.pem', 'key.pem': 'live/' + domain + '/privkey.pem'}
                live = name.startswith('live/' + domain + '/') and re.fullmatch(r'\.\./\.\./archive/' + re.escape(domain) + r'/[a-z]+[0-9]+\.pem', member.linkname)
                if not (flat.get(name) == member.linkname or live):
                    raise ValueError('Unsafe certificate symlink')
        if root.exists() and any(root.iterdir()):
            sys.exit(0)
        user = pwd.getpwnam('ubuntu')
        for folder in [root.parent.parent, root.parent, root]:
            if not folder.exists():
                folder.mkdir(mode=0o755)
                os.chown(folder, user.pw_uid, user.pw_gid)
        archive.extractall(root, members=members)
        os.chown(root, user.pw_uid, user.pw_gid)
        os.chmod(root, 0o755)
        for key in (root / 'archive').glob('**/privkey*.pem'):
            os.chmod(key, 0o600)
else:
    raise ValueError('Unknown certificate operation')
"""


def certificate_cache(operation, domain):
    import boto3
    import shlex
    _, backend = configuration()
    client = boto3.client('s3', region_name=backend['region'])
    key = 'bmh/staging/certificates/' + domain + '.tar.gz'
    remote = 'sudo python3 -c ' + shlex.quote(CERTIFICATES) + ' ' + operation + ' ' + shlex.quote(domain)
    ssh = ['ssh', '-F', os.environ['BMH_SSH_CONFIG'], 'bmh-target', remote]
    if operation == 'restore':
        listing = client.list_objects_v2(Bucket=backend['bucket'], Prefix=key, MaxKeys=1)
        if not any(item['Key'] == key for item in listing.get('Contents', [])):
            return
        try:
            response = client.get_object(Bucket=backend['bucket'], Key=key)
        except Exception as error:
            if getattr(error, 'response', {}).get('Error', {}).get('Code') == 'NoSuchKey':
                return
            raise ValueError('Unable to retrieve staging certificates.') from None
        body = response['Body']
        try:
            data = body.read(8388609)
        finally:
            body.close()
        if len(data) > 8388608:
            raise ValueError('Certificate archive exceeds limit.')
        subprocess.run(ssh, input=data, check=True, capture_output=True, timeout=60)
    elif operation == 'save':
        result = subprocess.run(ssh, capture_output=True, timeout=60)
        if result.returncode == 3:
            return
        if result.returncode or not result.stdout or len(result.stdout) > 8388608:
            raise ValueError('Unable to preserve staging certificates.')
        client.put_object(Bucket=backend['bucket'], Key=key, Body=result.stdout, ServerSideEncryption='AES256')
    else:
        raise ValueError('Invalid certificate operation.')


def wait_for_host():
    for attempt in range(6):
        result = subprocess.run(['ssh', '-F', os.environ['BMH_SSH_CONFIG'], 'bmh-target', 'true'],
                                capture_output=True, timeout=45)
        if result.returncode == 0:
            break
        if attempt == 5:
            raise ValueError('The commissioned server is not reachable over verified SSH.')
        time.sleep(5)
    subprocess.run(['ssh', '-F', os.environ['BMH_SSH_CONFIG'], 'bmh-target',
                    'cloud-init status --wait'], check=True, timeout=300)


def deploy():
    # Called inside runner_access.py: verified SSH and temporary firewall rules.
    if os.environ.get('BMH_SSH_ENVIRONMENT') != 'staging':
        raise ValueError('Run deployment through runner_access.py for staging.')
    outputs, host, domain = state_outputs()
    image, revision = os.environ['APP_IMAGE'], os.environ['APP_REVISION']
    repository = os.environ['GITHUB_REPOSITORY'].lower()
    if (not re.fullmatch(re.escape('ghcr.io/' + repository) + r'@sha256:[0-9a-f]{64}', image)
            or revision != os.environ['GITHUB_SHA']):
        raise ValueError('Deploy only the verified digest from this workflow commit.')
    setup = [sys.executable, str(ROOT / 'scripts/setup_credentials.py'), '--environment', 'staging',
             '--ssm-region', host['bmh_ssm_region'], '--account-id', host['bmh_account_id'],
             '--host-user', 'bmh-app-staging']
    backup = outputs['backup_user_name']['value']
    if backup:
        setup.extend(['--backup-user', backup])
    wait_for_host()
    external = json.loads(os.environ.get('STAGING_SECRETS') or '{}')
    subprocess.run(setup, input=json.dumps(external), text=True, check=True)
    certificate_cache('restore', domain)
    host.update(bmh_commit=revision, bmh_image=image, bmh_migration_mode='maintenance')
    import tempfile
    with tempfile.TemporaryDirectory(prefix='bmh-ansible-', dir=os.getenv('RUNNER_TEMP')) as temporary:
        variables = Path(temporary) / 'host.json'
        variables.write_text(json.dumps(host))
        variables.chmod(0o600)
        try:
            subprocess.run(['ansible-playbook', '-i', str(ROOT / 'infra/ansible/inventory.example.yml'),
                            str(ROOT / 'infra/ansible/host.yml'), '--extra-vars', '@' + str(variables)], check=True)
        finally:
            certificate_cache('save', domain)
    subprocess.run([sys.executable, str(ROOT / 'tests/staging/acceptance.py'),
                    '--url', 'https://' + domain, '--revision', revision], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['configure', 'record-plan', 'check-plan-run', 'check-plan', 'check-expiry', 'cleanup', 'deployment-target', 'deploy'])
    args = parser.parse_args()
    try:
        globals()[args.operation.replace('-', '_')]()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        print('Staging workflow failed. Check its inputs and the preceding operation; no secret values were logged.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
