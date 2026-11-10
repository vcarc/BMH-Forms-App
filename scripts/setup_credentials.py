#!/usr/bin/env python3
"""Commission environment secrets and deliver host credentials over verified SSH.

External values are preseeded in SSM for CI. Legacy operator input can arrive as
JSON on stdin, never CLI arguments. Run commissioning with the ssh-access action active (it sets BMH_SSH_*);
--check-only is a read-only preflight that requires no host connection;
with --complete it is the pre-deploy gate that every parameter the environment needs exists.
"""
import argparse
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path


GENERATED_PARAMETERS = {'secret-key', 'db-password', 'db-root-password', 'redis-password'}
PARAMETER_KINDS = {name: 'SecureString' for name in [
    'secret-key', 'db-password', 'db-root-password', 'redis-password',
    'mail-username', 'mail-password', 'recaptcha-secret-key']}
PARAMETER_KINDS.update({name: 'String' for name in [
    'db-user', 'domain', 'mail-server', 'mail-sender', 'recaptcha-site-key']})


class SetupError(RuntimeError):
    pass


def missing_external(items):
    """The one message for hand-made parameters that do not exist: full paths, their types and where to read how."""
    return ('Create the missing external parameters in Parameter Store (see infra/README.md, section 3): '
            + ', '.join(f'{path} ({kind})' for path, kind in items))


def required_external(environment, planned, monitoring):
    """Every parameter a person must create by hand, as (path, type): the one list the preflight checks.

    Generated secrets and the nonsecret values Terraform plans are not listed. The alert recipient is read by
    Terraform to subscribe the SNS topic, so it is required exactly when backup monitoring is on.
    """
    required = [(f'/bmh/{environment}/{name}', kind) for name, kind in PARAMETER_KINDS.items()
                if name not in GENERATED_PARAMETERS and name not in planned]
    if monitoring:
        required.append((f'/bmh/backup/{environment}/alert-recipient', 'String'))
    return required


def parameter_types(ssm, paths):
    """Type of each existing parameter, by path. Lists names and types only, so no secret value is ever read."""
    types = {}
    for start in range(0, len(paths), 50):
        request = {'ParameterFilters': [{'Key': 'Name', 'Option': 'Equals', 'Values': paths[start:start + 50]}], 'MaxResults': 50}
        while True:
            try:
                response = ssm.describe_parameters(**request)
            except Exception:
                raise SetupError('Unable to list Parameter Store parameters (check access and region)') from None
            types.update({item['Name']: item['Type'] for item in response['Parameters']})
            if not response.get('NextToken'):
                break
            request['NextToken'] = response['NextToken']
    return types


def check_external_parameters(ssm, environment, planned=None, monitoring=False):
    """Read-only preflight: every hand-made parameter exists with the right type. Terraform may create planned nonsecret ones."""
    if planned is None:
        planned = {}
    if not isinstance(planned, dict) or any(
        PARAMETER_KINDS.get(name) != 'String' or not isinstance(value, str) or not value.strip()
        for name, value in planned.items()
    ):
        raise SetupError('Only nonempty nonsecret application parameters may be planned')
    required = required_external(environment, planned, monitoring)
    types = parameter_types(ssm, [path for path, _ in required])
    missing = [(path, kind) for path, kind in required if path not in types]
    wrong = [f'{path} (is {types[path]}, must be {kind})' for path, kind in required if path in types and types[path] != kind]
    problems = ([missing_external(missing)] if missing else []) + (
        ['Recreate these with the right type: ' + ', '.join(wrong)] if wrong else [])
    if problems:
        raise SetupError(' '.join(problems))


def required_all(environment, backups, monitoring):
    """Every parameter a running environment needs, as (path, type, read): the pre-deploy gate's list.

    That is all of /bmh/<env>/ (hand-made, generated, Terraform-managed and the host key pair) and, with backups on, the
    four backup settings. The alert recipient is type-checked only, because its value is not needed by the deploy.
    """
    required = [(f'/bmh/{environment}/{name}', kind, True) for name, kind in PARAMETER_KINDS.items()]
    required += [(f'/bmh/{environment}/aws-access-key', 'String', True), (f'/bmh/{environment}/aws-secret-key', 'SecureString', True)]
    if backups:
        required += [(f'/bmh/backup/{environment}/{name}', kind, True) for name, kind in
                     [('bucket', 'String'), ('region', 'String'), ('aws-access-key', 'String'), ('aws-secret-key', 'SecureString')]]
    if monitoring:
        required.append((f'/bmh/backup/{environment}/alert-recipient', 'String', False))
    return required


def check_environment_parameters(ssm, environment, region, backups, monitoring):
    """Read-only gate before any container is touched: all needed parameters exist, have the right type and are not empty.

    Raises one SetupError listing everything wrong, grouped as Missing, Wrong type, Empty and Unreadable. Values are read only to test
    that they are blank; a message names a path and an AWS error code, never a value or an error text.
    """
    required = required_all(environment, backups, monitoring)
    types = parameter_types(ssm, [path for path, _, _ in required])
    missing = [f'{path} ({kind})' for path, kind, _ in required if path not in types]
    wrong = [f'{path} (is {types[path]}, must be {kind})' for path, kind, _ in required if path in types and types[path] != kind]
    empty, unreadable = [], []
    for path, kind, read in required:
        if read and types.get(path) == kind:
            try:
                value = ssm.get_parameter(Name=path, WithDecryption=True)['Parameter']['Value']
            except Exception as error:
                code = getattr(error, 'response', {}).get('Error', {}).get('Code') or 'unknown error'
                unreadable.append(f'Unable to read {path} ({code})')
                continue
            if not value.strip():
                empty.append(path)
    groups = [('Missing (create these, see infra/README.md, section 3)', missing),
              ('Wrong type (recreate with the right type)', wrong), ('Empty (set a value)', empty),
              ('Unreadable (check the role, the key and the parameter)', unreadable)]
    if missing or wrong or empty or unreadable:
        raise SetupError(f'Parameter Store check failed for {environment} in {region}; nothing was deployed.\n' + '\n'.join(
            f'{title}:\n' + '\n'.join(f'  {item}' for item in items) for title, items in groups if items))


def read_parameter(ssm, name, kind):
    try:
        parameter = ssm.get_parameter(Name=name, WithDecryption=True)['Parameter']
    except Exception as error:
        if getattr(error, 'response', {}).get('Error', {}).get('Code') == 'ParameterNotFound':
            return None
        raise SetupError('Unable to read a required SSM parameter') from None
    if parameter.get('Type') != kind or not parameter.get('Value', '').strip():
        raise SetupError('An existing parameter has an invalid type or empty value')
    return parameter['Value']


def put_parameter(ssm, name, value, kind):
    options = dict(Name=name, Value=value, Type=kind, Overwrite=False)
    if kind == 'SecureString':
        options['KeyId'] = 'alias/aws/ssm'
    ssm.put_parameter(**options)


def key_pair(iam, ssm, user, prefix, environment):
    names = [prefix + '/aws-access-key', prefix + '/aws-secret-key']
    pair = [read_parameter(ssm, names[0], 'String'), read_parameter(ssm, names[1], 'SecureString')]
    keys = iam.list_access_keys(UserName=user)['AccessKeyMetadata']
    if all(pair):
        if not any(key['AccessKeyId'] == pair[0] and key['Status'] == 'Active' for key in keys):
            raise SetupError('Stored credentials do not match an active key for the configured IAM user')
        return pair
    if any(pair):
        raise SetupError('Incomplete SSM credential pair; recover it before retrying')
    if environment == 'prod' or keys:
        raise SetupError('Existing IAM keys require recovery into SSM; automatic replacement is disabled')
    # Never retry CreateAccessKey automatically: a timeout can leave an orphan.
    key = iam.create_access_key(UserName=user)['AccessKey']
    created = []
    try:
        for name, value, kind in [(names[0], key['AccessKeyId'], 'String'),
                                  (names[1], key['SecretAccessKey'], 'SecureString')]:
            put_parameter(ssm, name, value, kind)
            created.append(name)
    except BaseException:
        # Delete only confirmed writes owned by this attempt, never existing values.
        failed = False
        for name in reversed(created):
            try:
                ssm.delete_parameter(Name=name)
            except Exception:
                failed = True
        try:
            iam.delete_access_key(UserName=user, AccessKeyId=key['AccessKeyId'])
        except Exception:
            failed = True
        if failed:
            raise SetupError('Credential setup failed; inspect partial SSM writes and IAM keys before retrying') from None
        raise SetupError('Credential setup failed; new key and confirmed writes were removed') from None
    return [key['AccessKeyId'], key['SecretAccessKey']]


# Fixed remote program; secrets are passed only on SSH stdin. The bootstrap user
# is the same Ubuntu account used by manual operations and scheduled backups.
INSTALL = r"""import configparser, io, json, os, pathlib, stat, tempfile
value = json.load(__import__('sys').stdin)
home = pathlib.Path.home()
folder = home / '.aws'
if folder.is_symlink():
    raise RuntimeError('Unsafe AWS directory')
folder.mkdir(mode=0o700, exist_ok=True)
os.chmod(folder, 0o700)
path = folder / 'credentials'
if path.is_symlink() or (path.exists() and not stat.S_ISREG(path.stat().st_mode)):
    raise RuntimeError('Unsafe credentials path')
config = configparser.RawConfigParser()
if path.exists():
    config.read(path)
profile = value['profile']
if not config.has_section(profile):
    config.add_section(profile)
config.set(profile, 'aws_access_key_id', value['access'])
config.set(profile, 'aws_secret_access_key', value['secret'])
if value.get('region'):
    # CloudWatch Agent on-premise mode reads the Region from its named profile.
    config.set(profile, 'region', value['region'])
config.remove_option(profile, 'aws_session_token')
fd, temporary = tempfile.mkstemp(dir=folder)
try:
    with os.fdopen(fd, 'w') as stream:
        os.fchmod(stream.fileno(), 0o600)
        config.write(stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
"""


def deliver(pair, environment, region=None):
    config = os.environ.get('BMH_SSH_CONFIG')
    if not config or os.environ.get('BMH_SSH_HOST') != 'bmh-target' or os.environ.get('BMH_SSH_ENVIRONMENT') != environment:
        raise SetupError('Run credential setup after the ssh-access action (BMH_SSH_* are not set)')
    import shlex
    payload = dict(profile='bmh-app-' + environment, access=pair[0], secret=pair[1])
    if region is not None:
        payload['region'] = region
    result = subprocess.run(['ssh', '-F', config, 'bmh-target',
                             'python3 -c ' + shlex.quote(INSTALL)],
                            input=json.dumps(payload),
                            text=True, capture_output=True, timeout=60)
    if result.returncode:
        raise SetupError('Host credential installation failed; SSM values were preserved for retry')


def commission(iam, ssm, environment, values, host_user, backup_user=None, aws_region=None):
    prefix = '/bmh/' + environment
    kinds = PARAMETER_KINDS
    if not isinstance(values, dict) or set(values) - set(kinds):
        raise SetupError('Input must contain only supported application parameter names')
    if any(not isinstance(value, str) or not value.strip() for value in values.values()):
        raise SetupError('Input parameter values must be nonempty strings')
    existing = {name: read_parameter(ssm, prefix + '/' + name, kind) for name, kind in kinds.items()}
    generated = GENERATED_PARAMETERS
    missing = [name for name in kinds if existing[name] is None and name not in values and name not in generated]
    if missing:
        raise SetupError(missing_external([(f'{prefix}/{name}', kinds[name]) for name in missing]))
    if environment == 'prod' and any(value is None for value in existing.values()):
        raise SetupError('Production adoption requires all existing application parameters; creation is staging-only')
    # An omitted backup user means Terraform has not enabled backups.
    backup_prefix = '/bmh/backup/' + environment
    if backup_user is not None:
        settings = [read_parameter(ssm, backup_prefix + '/' + name, 'String')
                    for name in ['bucket', 'region']]
        if not all(settings):
            raise SetupError(f'Missing {backup_prefix}/bucket or {backup_prefix}/region: apply Terraform with backups enabled first')
    host = key_pair(iam, ssm, host_user, prefix, environment)
    if backup_user is not None:
        key_pair(iam, ssm, backup_user, backup_prefix, environment)
    for name, kind in kinds.items():
        if existing[name] is None:
            put_parameter(ssm, prefix + '/' + name,
                          values.get(name) or secrets.token_urlsafe(48), kind)
    if aws_region is None:
        deliver(host, environment)
    else:
        deliver(host, environment, aws_region)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--environment', required=True, choices=['staging', 'prod'])
    parser.add_argument('--aws-region', help='Region for the host credential profile')
    parser.add_argument('--ssm-region', required=True)
    parser.add_argument('--account-id', required=True)
    parser.add_argument('--host-user')
    parser.add_argument('--backup-user', help='Backup IAM user; omit when backups are disabled')
    parser.add_argument('--check-only', action='store_true', help='Validate external parameters without writing or connecting to a host')
    parser.add_argument('--complete', action='store_true', help='With --check-only: require every parameter the environment needs, not only the hand-made ones, and no empty value')
    parser.add_argument('--configuration', type=Path, help='The environment terraform.tfvars.json: planned nonsecret app_parameters and whether backup monitoring is on')
    parser.add_argument('--existing-parameters-only', action='store_true', help='Read external parameters from SSM instead of stdin')
    args = parser.parse_args(argv)
    if args.complete and not args.check_only:
        parser.error('--complete is only valid with --check-only')
    try:
        if not args.check_only and (not os.environ.get('BMH_SSH_CONFIG') or os.environ.get('BMH_SSH_HOST') != 'bmh-target'
                or os.environ.get('BMH_SSH_ENVIRONMENT') != args.environment):
            raise SetupError('Run credential setup after the ssh-access action (BMH_SSH_* are not set)')
        import boto3
        from botocore.config import Config
        session = boto3.Session()
        config = Config(connect_timeout=5, read_timeout=15, retries={'mode': 'standard', 'total_max_attempts': 1})
        if session.client('sts', config=config).get_caller_identity()['Account'] != args.account_id:
            raise SetupError('AWS account does not match the selected environment')
        ssm = session.client('ssm', region_name=args.ssm_region, config=config)
        if args.check_only and args.complete:
            if not args.configuration:
                raise SetupError('--complete needs --configuration to know whether backups are on')
            configuration = json.loads(args.configuration.read_text())
            if configuration.get('aws_account_id') != args.account_id or configuration.get('ssm_region') != args.ssm_region:
                raise SetupError('Configuration account and Parameter Store region must match preflight arguments')
            check_environment_parameters(ssm, args.environment, args.ssm_region, configuration.get('enable_backups') is True,
                                         configuration.get('enable_backup_monitoring') is True)
            print('All environment parameters exist with the right type and a value; no values logged and no resources changed.')
            return 0
        if args.check_only:
            planned, monitoring = {}, False
            if args.configuration:
                configuration = json.loads(args.configuration.read_text())
                if configuration.get('aws_account_id') != args.account_id or configuration.get('ssm_region') != args.ssm_region:
                    raise SetupError('Configuration account and Parameter Store region must match preflight arguments')
                planned = configuration.get('app_parameters', {})
                monitoring = configuration.get('enable_backup_monitoring') is True
            check_external_parameters(ssm, args.environment, planned, monitoring)
            print('External application parameters validated; no values logged and no resources changed.')
            return 0
        if not args.aws_region or not re.fullmatch(r'[a-z]{2}(?:-[a-z]+)+-[0-9]+', args.aws_region):
            raise SetupError('Provide the environment AWS region for host credentials')
        if (args.host_user != 'bmh-app-' + args.environment
                or (args.backup_user is not None and args.backup_user != 'bmh-backup-' + args.environment)):
            raise SetupError('IAM users must match the selected environment')
        values = {} if args.existing_parameters_only else json.load(sys.stdin)
        commission(session.client('iam', config=config),
                   ssm,
                   args.environment, values, args.host_user, args.backup_user, args.aws_region)
        print('Environment credentials configured; existing secrets preserved.')
        return 0
    except SetupError as error:
        print(str(error), file=sys.stderr)
    except (KeyboardInterrupt, InterruptedError):
        return 130
    except Exception:
        print('Credential setup failed; inspect IAM/SSM state before retrying. No values were logged.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
