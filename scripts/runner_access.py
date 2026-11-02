#!/usr/bin/env python3
"""Run a command with temporary, host-verified SSH access to one Lightsail server."""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen


class AccessError(RuntimeError):
    pass


class HostKeysNotReady(AccessError):
    pass


def aws(region, operation, **parameters):
    command = ['aws', '--region', region, '--output', 'json', '--no-cli-pager',
               '--cli-connect-timeout', '10', '--cli-read-timeout', '30',
               'lightsail', operation]
    for name, value in parameters.items():
        command.extend(['--' + name.replace('_', '-'),
                        json.dumps(value) if isinstance(value, dict) else value])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60,
                                env=dict(os.environ, AWS_PAGER='', AWS_CLI_AUTO_PROMPT='off'))
        if result.returncode:
            raise AccessError('Lightsail ' + operation + ' failed')
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise AccessError('Unable to complete Lightsail ' + operation) from None


def runner_address(value):
    if value is None:
        try:
            with urlopen('https://checkip.amazonaws.com', timeout=10) as response:
                value = response.read(64).decode().strip()
        except (OSError, ValueError, UnicodeError):
            raise AccessError('Unable to determine the runner IPv4 address') from None
    try:
        address = ipaddress.IPv4Address(value)
        if address.is_loopback or address.is_multicast or address.is_unspecified:
            raise ValueError()
        return address
    except ValueError:
        raise AccessError('Runner address must be a single IPv4 address') from None


def port_is_open(states, port, address):
    for rule in states:
        if rule.get('state') != 'open' or rule.get('protocol') not in ('tcp', 'all'):
            continue
        if not rule['fromPort'] <= port <= rule['toPort']:
            continue
        if any(address in ipaddress.ip_network(cidr) for cidr in rule.get('cidrs', [])):
            return True
    return False


def credentials(details, instance, directory):
    if not isinstance(details, dict):
        raise AccessError('Lightsail returned malformed SSH access details')
    if details.get('instanceName') != instance or details.get('protocol') != 'ssh':
        raise AccessError('Lightsail returned access details for an unexpected target')
    # Lightsail marks expiresAt optional. When omitted, OpenSSH enforces the
    # validity interval embedded in certKey during the actual SSH handshake.
    expires = details.get('expiresAt')
    if expires is not None:
        if isinstance(expires, bool) or not isinstance(expires, (int, float, str)):
            raise AccessError('Lightsail SSH access details contain an invalid expiry timestamp')
        try:
            expires = (datetime.fromtimestamp(expires, timezone.utc) if isinstance(expires, (int, float))
                       else datetime.fromisoformat(expires.replace('Z', '+00:00')))
        except (OverflowError, OSError, TypeError, ValueError):
            raise AccessError('Lightsail SSH access details contain an invalid expiry timestamp') from None
        if expires.tzinfo is None:
            raise AccessError('Lightsail SSH access details contain an expiry without a timezone')
        if (expires - datetime.now(timezone.utc)).total_seconds() < 60:
            raise AccessError('Lightsail SSH access details are expired or expire in under 60 seconds')

    try:
        address = str(ipaddress.IPv4Address(details['ipAddress']))
    except (KeyError, TypeError, ValueError):
        raise AccessError('Lightsail SSH access details contain an invalid instance IPv4 address') from None
    username = details.get('username')
    if not isinstance(username, str) or not re.fullmatch(r'[a-z_][a-z0-9_-]*', username):
        raise AccessError('Lightsail SSH access details contain an invalid SSH username')
    private_key, certificate = details.get('privateKey'), details.get('certKey')
    if (not isinstance(private_key, str) or not private_key.startswith('-----BEGIN ')
            or 'PRIVATE KEY-----' not in private_key):
        raise AccessError('Lightsail SSH access details contain an invalid private-key format')
    if not isinstance(certificate, str) or not certificate.strip():
        raise AccessError('Lightsail SSH access details contain a missing SSH certificate')
    host_keys = details.get('hostKeys')
    if not isinstance(host_keys, list):
        raise HostKeysNotReady('Lightsail SSH host keys are not ready')
    hosts = []
    for host in host_keys:
        if not isinstance(host, dict):
            continue
        algorithm, key = host.get('algorithm'), host.get('publicKey')
        if algorithm not in ('ssh-ed25519', 'ecdsa-sha2-nistp256', 'ssh-rsa'):
            continue
        if not isinstance(key, str):
            continue
        try:
            base64.b64decode(key, validate=True)
        except ValueError:
            continue
        hosts.append(f'{address} {algorithm} {key}')
    if not hosts:
        raise HostKeysNotReady('Lightsail SSH host keys are not ready')
    for name, value in [('identity', private_key), ('identity-cert.pub', certificate),
                        ('known_hosts', '\n'.join(hosts) + '\n')]:
        path = directory / name
        with path.open('x') as stream:
            os.chmod(path, 0o600)
            stream.write(value)
    config = directory / 'ssh_config'
    config.write_text(f"""Host bmh-target
    HostName {address}
    User {username}
    IdentityFile {json.dumps(str(directory / 'identity'))}
    CertificateFile {json.dumps(str(directory / 'identity-cert.pub'))}
    UserKnownHostsFile {json.dumps(str(directory / 'known_hosts'))}
    StrictHostKeyChecking yes
    IdentitiesOnly yes
    BatchMode yes
    ControlMaster no
    ControlPersist no
    ConnectTimeout 10
    ConnectionAttempts 3
    ServerAliveInterval 30
    ServerAliveCountMax 10
""")
    config.chmod(0o600)
    return config


def access_credentials(region, instance, directory, timeout):
    deadline = time.monotonic() + min(timeout, 600)
    delay = 5
    while True:
        details = aws(region, 'get-instance-access-details', instance_name=instance,
                      protocol='ssh')['accessDetails']
        try:
            return credentials(details, instance, directory)
        except HostKeysNotReady:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AccessError('Lightsail did not publish trusted SSH host keys before the startup timeout') from None
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 30)


@contextmanager
def access(args):
    instance = aws(args.region, 'get-instance', instance_name=args.instance)['instance']
    tags = {item['key']: item['value'] for item in instance.get('tags', [])}
    if tags.get('Project') != 'BMH' or tags.get('Environment') != args.environment:
        raise AccessError('Server tags do not match the requested BMH environment')
    address = runner_address(args.runner_ip)
    states = aws(args.region, 'get-instance-port-states', instance_name=args.instance)['portStates']
    # Credentials never enter the repository, logs, artifacts or Terraform state.
    with tempfile.TemporaryDirectory(prefix='bmh-ssh-', dir=os.getenv('RUNNER_TEMP')) as temporary:
        directory = Path(temporary)
        directory.chmod(0o700)
        config = access_credentials(args.region, args.instance, directory, args.timeout)
        added = []
        try:
            for port in ([22, 443] if args.https else [22]):
                if port_is_open(states, port, address):
                    continue
                # Track before the call: an API timeout may still have opened it.
                added.append(port)
                aws(args.region, 'open-instance-public-ports', instance_name=args.instance,
                    port_info=dict(fromPort=port, toPort=port, protocol='tcp', cidrs=[str(address) + '/32']))
            yield dict(os.environ, BMH_SSH_CONFIG=str(config), BMH_SSH_HOST='bmh-target', BMH_SSH_ENVIRONMENT=args.environment,
                       ANSIBLE_HOST_KEY_CHECKING='True',
                       ANSIBLE_SSH_ARGS='-F ' + shlex.quote(str(config)))
        finally:
            failures = []
            for port in reversed(added):
                try:
                    aws(args.region, 'close-instance-public-ports', instance_name=args.instance,
                        port_info=dict(fromPort=port, toPort=port, protocol='tcp', cidrs=[str(address) + '/32']))
                except AccessError:
                    failures.append(str(port))
            if failures:
                raise AccessError(f'Could not remove runner {address}/32 access to {args.instance} on ports ' + ', '.join(failures) + '; inspect the server firewall')


def run_command(command, environment, timeout):
    process = subprocess.Popen(command, env=environment, start_new_session=True)
    try:
        return process.wait(timeout=timeout)
    finally:
        # Stop descendant SSH/Ansible processes before removing access or keys.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', required=True)
    parser.add_argument('--environment', choices=('staging', 'prod'), required=True)
    parser.add_argument('--region', default='us-east-1')
    parser.add_argument('--runner-ip', help='Runner IPv4 address; detected through AWS when omitted')
    parser.add_argument('--https', action='store_true', help='Also allow this runner to reach HTTPS for acceptance tests')
    parser.add_argument('--timeout', type=int, default=1800)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command[:1] == ['--']:
        args.command = args.command[1:]
    if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', args.instance)
            or not re.fullmatch(r'[a-z]{2}(?:-[a-z]+)+-[0-9]+', args.region)
            or not 1 <= args.timeout <= 3000 or not args.command):
        parser.error('Provide a valid instance, region, timeout (1–3000 seconds) and command after --')
    return args


def main(argv=None):
    args = arguments(argv)
    def interrupted(signum, frame):
        raise InterruptedError('Runner command interrupted')
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        with access(args) as environment:
            return run_command(args.command, environment, args.timeout)
    except AccessError as error:
        print(f'Runner access failed: {error}', file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        print('Runner access failed; check AWS access, server readiness and firewall cleanup.', file=sys.stderr)
        return 1
    except (InterruptedError, KeyboardInterrupt):
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == '__main__':
    raise SystemExit(main())
