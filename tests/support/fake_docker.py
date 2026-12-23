"""Stateful stand-in for the docker CLI used by deploy.sh.

State (JSON at BMH_FAKE_STATE): images by reference, a pullable registry,
containers per Compose service, the database schema version (state['schema'];
an image's own head is image['schema']), and switches for failures. Every call
is appended to BMH_COMMAND_LOG. BMH_FAIL is a substring that makes a call exit 19.
state['keep'] lists services whose container `up` leaves alone, even when its image is outdated.

Like Compose, a container carries the hash of the definition it was created from (the image plus the
settings in BMH_FAKE_CONFIG_<SERVICE>, which stand for command flags, environment and so on; BMH_FAKE_LABEL_DRIFT
makes new containers carry a label that differs from the computed hash; state['restarting'] and state['stale_health']
list images whose containers report that state; state['starting'] counts, by image, the health reads that still say so), `compose
config --hash=a,b` prints the hash of the definition on disk, and `up` recreates a container whose hash differs.
"""
import json
import os
import re
import signal
import sys
from pathlib import Path

APP_SERVICES = ('web', 'scheduler')
ALL_SERVICES = ('db', 'redis', 'web', 'scheduler', 'nginx', 'phpmyadmin')
# Third-party service: image name and the versions.env key that selects its tag.
VERSIONED = {'db': ('mysql', 'DB_VERSION'), 'redis': ('redis', 'REDIS_VERSION'),
             'phpmyadmin': ('phpmyadmin', 'PHPMYADMIN_VERSION'),
             'certbot': ('certbot/certbot', 'CERTBOT_VERSION')}


def load():
    with open(os.environ['BMH_FAKE_STATE']) as stream:
        return json.load(stream)


def save(state):
    with open(os.environ['BMH_FAKE_STATE'], 'w') as stream:
        json.dump(state, stream)


def find_image(state, ref):
    if ref in state['images']:
        return state['images'][ref]
    return next((i for i in state['images'].values() if i['id'] == ref), None)


def container(state, ident):
    return next((c for c in state['containers'] if c['id'] == ident), None)


def service_containers(state, service, running_only=True):
    return [c for c in state['containers']
            if c['service'] == service and (c['running'] or not running_only)]


def planned_image(service):
    """The image Compose would use: shell variables beat versions.env, as in Compose."""
    if service in APP_SERVICES:
        return os.environ.get('BMH_APP_IMAGE', 'bmh-production-app:local')
    if service == 'nginx':
        return os.environ.get('BMH_NGINX_IMAGE', 'bmh-production-nginx:local')
    name, key = VERSIONED[service]
    values = dict(line.split('=', 1) for line in Path('versions.env').read_text().splitlines() if '=' in line and not line.startswith('#'))
    return f'{name}:{os.environ.get(key, values[key])}'


def revision(service):
    """The configuration revision Compose would interpolate for a data service: the shell's variable, else .env."""
    key = {'db': 'DB_CONFIG_REVISION', 'redis': 'REDIS_CONFIG_REVISION'}.get(service)
    if key is None:
        return ''
    if key in os.environ:
        return os.environ[key]
    env = Path('.env').read_text() if Path('.env').exists() else ''
    return next((line.split('=', 1)[1] for line in env.splitlines() if line.startswith(key + '=')), '')


def definition():
    """What a release's Compose file says, as far as a test needs it: its `# fake-definition:` line."""
    files = os.environ.get('COMPOSE_FILE', '').split(':')[0]
    found = re.search(r'^# fake-definition: (.*)$', Path(files).read_text(), re.M) if files and Path(files).is_file() else None
    return '+' + found[1] if found else ''


def config_hash(service):
    extra = os.environ.get("BMH_FAKE_CONFIG_" + service.upper().replace("-", "_"), "")
    return f'{planned_image(service)}#{extra}{revision(service) and "@" + revision(service)}{definition() if service in ("db", "redis") else ""}'


def container_hash(c):
    """A container set up by a test without a hash carries the one of its image and no extra settings."""
    return c.get('hash', c['image'] + '#')


def routing_file():
    """The routing file Nginx includes, in the fake host (BMH_FAKE_ROOT is the deploy folder of the test)."""
    return Path(os.environ['BMH_FAKE_ROOT']) / '.deploy/routing/web.conf'


def route_now():
    path = routing_file()
    return path.read_text() if path.exists() else ''


def create(state, service):
    image = planned_image(service)
    if service in APP_SERVICES and not find_image(state, image):
        print(f'image {image} not found', file=sys.stderr)
        sys.exit(18)
    state['next'] += 1
    ident = f'{service}{state["next"]:02d}'
    state['containers'].append({'id': ident, 'service': service, 'image': image, 'hash': config_hash(service) + os.environ.get('BMH_FAKE_LABEL_DRIFT', ''),
                                'revision': revision(service),
                                'running': image not in state.get('exits', [])})
    if service == 'nginx':
        # A proxy that starts loads the routing file as it is then; only a reload loads a later one.
        state['nginx_route'] = route_now()


def init_database(state, rest):
    """python -m app.database: --check exits 0/10/11/13/1, --check --rollback 0/12, otherwise migrate.

    A migrate run applies the schema only when the risk rules allow: a risky image needs --allow-risky.
    """
    image = find_image(state, os.environ.get('BMH_APP_IMAGE', ''))
    if '--check' not in rest:
        if state.get('fail_migration'):
            return 21
        if image['schema'] > state['schema'] and image.get('risky') and '--allow-risky' not in rest:
            return 11
        state['schema'] = image['schema']
        return 0
    if state.get('db_error'):
        return 1
    if '--rollback' in rest:
        return image.get('rollback', 0)
    if image['schema'] == state['schema']:
        return 0
    if image['schema'] > state['schema']:
        return 11 if image.get('risky') else 10
    return 13


def compose(state, args):
    while args and args[0] in ('-f', '--env-file', '--project-directory'):
        args = args[2:]
    command, rest = args[0], args[1:]
    flags = {a for a in rest if a.startswith('-')}
    services, skip = [], False
    for a in rest:
        if skip:
            skip = False
        elif a in ('--scale', '--status', '--wait-timeout'):
            skip = True
        elif not a.startswith('-'):
            services.append(a)
    hashes = [a.split('=', 1)[1] for a in rest if a.startswith('--hash=')]
    if hashes:
        for service in sorted(hashes[0].split(',')):
            print(service, config_hash(service))
    elif command == 'config':
        print('services:')
        for service in ALL_SERVICES:
            print(f'  {service}:\n    image: {planned_image(service)}\n    restart: unless-stopped')
    elif command == 'ps':
        for c in service_containers(state, services[0], running_only='-a' not in flags):
            print(c['id'])
    elif command == 'up':
        if '--scale' in rest:
            target = int(rest[rest.index('--scale') + 1].split('=')[1])
            for _ in range(target - len(service_containers(state, 'web'))):
                create(state, 'web')
            if os.getenv('BMH_PARTIAL_SCALE'):
                return 19
            if os.getenv('BMH_INTERRUPT_SCALE'):
                os.kill(os.getppid(), signal.SIGTERM)
            if os.getenv('BMH_HANGUP_SCALE'):
                os.kill(os.getppid(), signal.SIGHUP)
        else:
            unhealthy = False
            for service in services or ALL_SERVICES:
                existing = service_containers(state, service, running_only=False)
                if existing and service in state.get('keep', []):
                    continue
                if '--force-recreate' in flags or not existing or (
                        '--no-recreate' not in flags and container_hash(existing[0]) != config_hash(service)):
                    state['containers'] = [c for c in state['containers'] if c not in existing]
                    create(state, service)
                    unhealthy = unhealthy or planned_image(service) in state.get('unhealthy', [])
                else:
                    for c in existing:
                        c['running'] = True
            if '--wait' in flags and unhealthy:
                return 1
    elif command == 'stop':
        for service in services:
            for c in service_containers(state, service):
                c['running'] = False
    elif command == 'run':
        if 'app.database' in rest:
            return init_database(state, rest)
    elif command == 'exec':
        if not service_containers(state, services[0]):
            return 1
        if rest[-3:] == ['nginx', '-s', 'reload']:
            state['nginx_route'] = route_now()
            state.setdefault('nginx_routes', []).append(state['nginx_route'])
        if rest[-3:] == ['ps', '-o', 'pid,args'] and os.getenv('BMH_WORKER_RACE'):
            state['worker_queries'] = state.get('worker_queries', 0) + 1
            pid = 101 if state['worker_queries'] <= 2 else 102
            print(f'{pid} nginx: worker process')
    return 0


def main():
    args = sys.argv[1:]
    with open(os.environ['BMH_COMMAND_LOG'], 'a') as stream:
        stream.write(json.dumps({'args': args, 'image': os.getenv('BMH_APP_IMAGE')}) + '\n')
    if os.getenv('BMH_FAIL') and os.environ['BMH_FAIL'] in ' '.join(args):
        return 19
    state = load()
    # BMH_FAIL_NTH='text:N' fails only the Nth call whose arguments contain the text (for example the second `-s reload`).
    nth = os.getenv('BMH_FAIL_NTH')
    if nth:
        text, number = nth.rsplit(':', 1)
        if text in ' '.join(args):
            counts = state.setdefault('fail_counts', {})
            counts[nth] = counts.get(nth, 0) + 1
            if counts[nth] == int(number):
                save(state)
                return 19
    try:
        return run(state, args)
    finally:
        save(state)


def run(state, args):
    command = args[0]
    if command == 'compose':
        return compose(state, args[1:])
    if command == 'ps':
        if '-a' in args and any(a.startswith('label=com.docker.compose.project=') for a in args):
            for c in state['containers']:
                print(c['id'])
            return 0
        # Containers a Compose "run" left behind carry the one-off label.
        for c in state['containers']:
            if c.get('oneoff') and c['running']:
                print(c['id'])
    elif command == 'start':
        for name in args[1:]:
            container(state, name)['running'] = True
    elif command == 'update':
        c = container(state, args[-1])
        if c is None:
            return 1
        c['policy'] = args[1].split('=', 1)[1]
        if c['policy'] == 'no':
            # Without a restart a crashing process stays exited; a recovering one finishes.
            if c['image'] in state.get('crashes', []):
                c['running'] = False
            if c['image'] in state.get('recovers', []):
                state['unhealthy'].remove(c['image'])
            if os.getenv('BMH_INTERRUPT_UPDATE'):
                os.kill(os.getppid(), signal.SIGTERM)
    elif command == 'volume':
        return 1 if args[-1] in state.get('missing', []) else 0
    elif command == 'inspect':
        fmt, c = args[2], container(state, args[3])
        if c is None:
            return 1
        if '.Mounts' in fmt and '.Type' in fmt:
            print('\n'.join(c.get('typed_mounts', [])))
        elif '.Name' in fmt and 'RestartPolicy' not in fmt:
            print('/' + c['id'])
        elif 'config-hash' in fmt:
            print(container_hash(c))
        elif 'config-revision' in fmt:
            print(c.get('revision', ''))
        elif 'RestartPolicy' in fmt:
            print(c.get('policy', 'unless-stopped'))
        elif fmt.startswith('{{.State.Status}} '):
            health = 'unhealthy' if c['image'] in state.get('unhealthy', []) else 'healthy'
            print('running' if c['running'] else 'exited', health)
        elif '.Mounts' in fmt:
            for ident in args[3:]:
                print('\n'.join(container(state, ident).get('mounts', [])))
        elif '.State.Status' in fmt and 'Health' not in fmt:
            print('restarting' if c['image'] in state.get('restarting', []) and c.get('policy') != 'no' else 'running' if c['running'] else 'exited')
        elif 'Health' in fmt:
            found = find_image(state, c['image']) or {}
            if not c['running']:
                # state['stale_health']: an exited container keeps the last health, as Docker does.
                print('healthy' if c['image'] in state.get('stale_health', []) else
                      'nocheck-exited' if found.get('nocheck') else 'exited')
            elif found.get('nocheck'):
                print('nocheck-running')  # container without a healthcheck
            elif state.get('starting', {}).get(c['image'], 0):
                state['starting'][c['image']] -= 1
                print('starting')
            else:
                print('healthy' if found.get('healthy', True) and c['image'] not in state.get('unhealthy', []) else 'unhealthy')
        else:
            print(c['image'])
    elif command == 'exec':
        c = container(state, args[1])
        if c is None or not c['running']:
            return 1
        if any(a.endswith('/health') for a in args):
            print(f'HTTP/1.1 200 OK\r\nX-BMH-Release: {find_image(state, c["image"])["release"]}\r\n')
    elif command == 'stop':
        container(state, args[-1])['running'] = False
        if os.getenv('BMH_INTERRUPT_STOP') and '150' in args:
            os.kill(os.getppid(), signal.SIGTERM)
    elif command == 'rm':
        names = [a for a in args[1:] if not a.startswith('-')]
        if not any(container(state, n) for n in names):
            return 1
        state['containers'] = [c for c in state['containers'] if c['id'] not in names]
    elif command == 'cp':
        destination = Path(args[-1])
        destination.mkdir(parents=True, exist_ok=True)
        c = container(state, args[1].split(':', 1)[0])
        (destination / 'synthetic.js').write_text(find_image(state, c['image'])['release'])
    elif command == 'pull':
        if args[1] not in state['registry']:
            return 1
        state['images'][args[1]] = state['registry'][args[1]]
    elif command == 'image':
        return image_command(state, args[1], args[2:])
    return 0


def image_command(state, command, args):
    if command == 'inspect' and args[-1].startswith('mysql:'):
        return 1 if args[-1] in state.get('missing', []) else 0
    if command == 'inspect':
        image = find_image(state, args[-1])
        if image is None:
            return 1
        if '-f' in args and 'Config.Env' in args[args.index('-f') + 1]:
            print(f'PATH=/usr/bin\nSTATIC_FILE_VERSION={image["release"]}')
        elif '-f' in args:
            print(image['id'])
    elif command == 'ls':
        kind, wanted = args[args.index('--filter') + 1].split('=', 1)
        for ref, image in state['images'].items():
            # A reference filter without a tag matches every tag and digest of exactly that repository.
            repository = re.sub(r':[^:/]+$', '', ref.split('@')[0])
            label, _, value = wanted.partition('=')
            if (repository == wanted if kind == 'reference' else
                    image.get('revision') == value if label == 'org.opencontainers.image.revision' else label in image.get('labels', ())):
                print(image['id'])
    elif command == 'rm':
        image = find_image(state, args[-1])
        refs = [ref for ref, i in state['images'].items() if image and i['id'] == image['id']]
        in_use = {(find_image(state, c['image']) or {}).get('id') for c in state['containers']}
        if not refs or image['id'] in in_use:
            return 1
        for ref in refs:
            del state['images'][ref]
    return 0


if __name__ == '__main__':
    sys.exit(main())
