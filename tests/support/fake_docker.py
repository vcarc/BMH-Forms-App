"""Stateful stand-in for the docker CLI used by deploy.sh.

State (JSON at BMH_FAKE_STATE): images by reference, a pullable registry,
containers per Compose service, and the database schema version. Every call is
appended to BMH_COMMAND_LOG. BMH_FAIL is a substring that makes a call exit 19.
"""
import json
import os
import sys
from pathlib import Path

APP_SERVICES = ('web', 'scheduler')
ALL_SERVICES = ('db', 'redis', 'web', 'scheduler', 'nginx', 'certbot', 'phpmyadmin')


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
    return next((c for c in state['containers'] if c['id'] == ident or c.get('name') == ident), None)


def service_containers(state, service, running_only=True):
    return [c for c in state['containers']
            if c['service'] == service and (c['running'] or not running_only)]


def create(state, service):
    image = os.environ.get('BMH_APP_IMAGE', '') if service in APP_SERVICES else (os.environ.get('BMH_NGINX_IMAGE', service) if service == 'nginx' else service)
    if service in APP_SERVICES and not find_image(state, image):
        print(f'image {image} not found', file=sys.stderr)
        sys.exit(18)
    state['next'] += 1
    ident = f'{service}{state["next"]:02d}'
    state['containers'].append({'id': ident, 'service': service, 'image': image, 'running': True})


if 'bmh-certificates' in sys.argv:
    import subprocess
    args = sys.argv[sys.argv.index('-ec') + 1:]
    args[2] = str(Path.cwd() / 'nginx/ssl')
    sys.exit(subprocess.run(['sh', '-ec', *args]).returncode)
def compose(state, args):
    if args[:1] == ['version']:
        return 0
    while args and args[0] == '-f':
        args = args[2:]
    command, rest = args[0], args[1:]
    flags = {a for a in rest if a.startswith('-')}
    services, skip = [], False
    for a in rest:
        if skip:
            skip = False
        elif a in ('--scale', '--status'):
            skip = True
        elif not a.startswith('-'):
            services.append(a)
    if command == 'ps':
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
                import signal
                os.kill(os.getppid(), signal.SIGTERM)
        else:
            for service in services or ALL_SERVICES:
                existing = service_containers(state, service, running_only=False)
                if '--force-recreate' in flags or not existing or (service == 'nginx' and os.getenv('BMH_NGINX_IMAGE') and existing[0]['image'] != os.environ['BMH_NGINX_IMAGE']):
                    state['containers'] = [c for c in state['containers'] if c not in existing]
                    create(state, service)
                else:
                    for c in existing:
                        c['running'] = True
    elif command == 'stop':
        for service in services:
            for c in service_containers(state, service):
                c['running'] = False
    elif command == 'rm':
        state['containers'] = [c for c in state['containers'] if c['service'] not in services]
    elif command == 'run':
        image = find_image(state, os.environ.get('BMH_APP_IMAGE', ''))
        if '--validate-only' in rest:
            return 0 if image and image['schema'] == state['schema'] else 1
    elif command == 'exec':
        if not service_containers(state, services[0]):
            return 1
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
    try:
        return run(state, args)
    finally:
        save(state)


def run(state, args):
    command = args[0]
    if command == 'compose':
        return compose(state, args[1:])
    if command == 'version':
        print(state.get('engine', '27.3.1'))
    elif command in ('info', 'buildx', 'logs'):
        return 0
    elif command == 'inspect':
        fmt, c = args[2], container(state, args[3])
        if c is None:
            return 1
        if '.Name' in fmt:
            print('/' + c.get('name', c['id']))
        elif '.State.Status' in fmt and 'Health' not in fmt:
            print('running' if c['running'] else 'exited')
        elif 'Health' in fmt:
            found = find_image(state, c['image']) or {}
            if not c['running']:
                print('nocheck-exited' if found.get('nocheck') else 'exited')
            elif found.get('nocheck'):
                print('nocheck-running')  # container without a healthcheck
            else:
                print('healthy' if found.get('healthy', True) else 'unhealthy')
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
    elif command == 'rm':
        names = [a for a in args[1:] if not a.startswith('-')]
        if not any(container(state, n) for n in names):
            return 1
        state['containers'] = [c for c in state['containers']
                               if c['id'] not in names and c.get('name') not in names]
    elif command == 'cp':
        from pathlib import Path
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
    if command == 'inspect':
        image = find_image(state, args[-1])
        if image is None:
            return 1
        if '-f' in args and 'Config.Env' in args[args.index('-f') + 1]:
            print(f'PATH=/usr/bin\nSTATIC_FILE_VERSION={image["release"]}')
        elif '-f' in args:
            print(image['id'])
    elif command == 'ls':
        wanted = args[args.index('--filter') + 1].removeprefix('label=').split('=')[0]
        for ref, image in state['images'].items():
            if wanted in image.get('labels', ()):
                print(ref if '--format' in args else image['id'])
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
