"""The shared setup of the deploy.sh tests: a fake host and a stateful fake docker, never a real host."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
R1, R2 = 'ghcr.io/bmh/app:r1', 'ghcr.io/bmh/app:r2'
VERSIONS = {'DB_VERSION': '8.0', 'REDIS_VERSION': '7-alpine', 'PHPMYADMIN_VERSION': '5.2',
            'CERTBOT_VERSION': 'v5.8.0'}
THIRD_PARTY = {'db': 'mysql:8.0', 'redis': 'redis:7-alpine', 'nginx': 'bmh-production-nginx:local',
               'phpmyadmin': 'phpmyadmin/phpmyadmin:5.2'}


NGINX = THIRD_PARTY['nginx']


def image(release, schema=1, **extra):
    return {'id': 'sha256:' + release, 'release': release, 'schema': schema,
            'labels': ['io.bmh.app'], **extra}


def compose_command(args):
    """The Compose subcommand of a logged docker call (without the --project-directory and --env-file options)."""
    if args[:1] != ['compose']:
        return args
    rest = args[1:]
    while rest[:1] and rest[0] in ('--project-directory', '--env-file'):
        rest = rest[2:]
    return rest


class DeployHarness(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='bmh-deploy-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.root / 'scripts').mkdir()
        shutil.copy(ROOT / 'scripts/deploy.sh', self.root / 'scripts/deploy.sh')
        shutil.copy(ROOT / 'scripts/lib.sh', self.root / 'scripts/lib.sh')
        (self.root / 'docker-compose.prod.yml').write_text('services: {}\n')
        self.write_versions()
        (self.root / '.env').write_text("DOMAIN='synthetic.example.test'\nDB_PASSWORD='secret'\n")
        (self.root / 'nginx/tls').mkdir(parents=True)
        (self.root / 'nginx/tls/bundle.pem').write_text('issued bundle')
        # The host lock is a file the deploy only opens (systemd-tmpfiles makes it on a server).
        (self.root / 'host.lock').touch()
        (self.root / '.deploy').mkdir()
        (self.root / '.deploy/environment').write_text('BMH_ENVIRONMENT=prod\n')
        self.state_file = self.root / 'state.json'
        self.log = self.root / 'commands.jsonl'
        self.stub('docker', (ROOT / 'tests/support/fake_docker.py').read_text())
        self.stub('sleep', 'pass\n')
        self.stub('df', 'import os\nprint("Filesystem MB Used Available Capacity Mounted")\n'
                        'print("synthetic 100000 1 " + os.environ.get("BMH_FREE_MB", "100000") + " 1% /")\n')
        # backup.sh is replaced by a recorder; it fails when BMH_FAIL_BACKUP is set.
        (self.root / 'scripts/backup.sh').write_text(
            'printf \'{"args": ["backup", "%s", "%s", "%s", "%s"]}\\n\' "$1" "$BMH_DB_CONTAINER" "$BMH_ENVIRONMENT" "${BMH_BACKUP_BUCKET:-}" >> "$BMH_COMMAND_LOG"\n'
            '[ -z "${BMH_FAIL_BACKUP:-}" ]\n')
        # database-accounts.sh is a recorder too: it only has to be called on every deploy, with the database container and the folder it reads secrets from.
        (self.root / 'scripts/database-accounts.sh').write_text(
            'printf \'{"args": ["database-accounts", "%s", "%s"]}\\n\' "$BMH_DB_CONTAINER" "${BMH_SECRETS_DIR:-}" >> "$BMH_COMMAND_LOG"\n')
        # The proxy's answer to the host's HTTPS probes, from what the fake Nginx has loaded (state['nginx_route'], set at its creation and by every reload):
        # the maintenance route (127.0.0.1:5000) gives the 503 page with Retry-After, a route to a running web container gives that container's release.
        self.stub('curl', """import json, os, sys
state = json.load(open(os.environ['BMH_FAKE_STATE']))
args = sys.argv[1:]
with open(os.environ['BMH_COMMAND_LOG'], 'a') as log:
    log.write(json.dumps({'args': ['host-curl', *args]}) + '\\n')
if os.getenv('BMH_SMOKE_DOWN'):
    sys.exit(7)
running = lambda service: [c for c in state['containers'] if c['service'] == service and c['running']]
if not running('nginx'):
    sys.exit(7)
headers = args[args.index('-D') + 1]
if '127.0.0.1:5000' in (state.get('nginx_route') or ''):
    open(headers, 'w').write('HTTP/2 503\\r\\nretry-after: 120\\r\\ncache-control: no-store\\r\\n')
    sys.exit(22 if '--fail' in args else 0)
if os.getenv('BMH_RELEASE_NOT_SERVED') and '--fail' in args:
    sys.exit(22)
if not running('web'):
    sys.exit(7)
release = state['images'][running('web')[0]['image']]['release']
open(headers, 'w').write(f'HTTP/2 200\\r\\nx-bmh-release: {release}\\r\\n')
""")
        self.env = dict(os.environ, PATH=f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
                        BMH_FAKE_STATE=str(self.state_file), BMH_COMMAND_LOG=str(self.log), BMH_FAKE_ROOT=str(self.root),
                        BMH_READY_TIMEOUT='6', BMH_LOCK_FILE=str(self.root / 'host.lock'))
        for name in ('BMH_APP_IMAGE', 'BMH_SMOKE_INSECURE', 'BMH_LOCK_HELD', 'DB_VERSION', 'REDIS_VERSION'):
            self.env.pop(name, None)
        self.env['BMH_NGINX_IMAGE'] = NGINX
        self.state = {'images': {NGINX: image('proxy', labels=[])}, 'registry': {}, 'containers': [],
                      'schema': 0, 'next': 0}

    def write_versions(self, **changes):
        values = dict(VERSIONS, **changes)
        (self.root / 'versions.env').write_text(''.join(f'{k}={v}\n' for k, v in values.items()))

    def stub(self, name, source):
        path = self.bin / name
        path.write_text(f'#!{sys.executable}\n' + source)
        path.chmod(0o755)

    def live(self, ref, schema=1):
        """A host serving ref, as left by an earlier deploy."""
        self.state['images'][ref] = image(ref.rsplit(':', 1)[1], schema)
        self.state['schema'] = schema
        self.state['containers'] = [
            {'id': s + '-old', 'service': s, 'image': ref if s in ('web', 'scheduler') else THIRD_PARTY[s], 'running': True}
            for s in ('db', 'redis', 'web', 'scheduler', 'nginx', 'phpmyadmin')]

    def deploy(self, *args, script=None):
        self.state_file.write_text(json.dumps(self.state))
        result = subprocess.run(['bash', str(script or self.root / 'scripts/deploy.sh'), *args], cwd=self.bin,
                                env=self.env, text=True, capture_output=True, timeout=30)
        self.state = json.loads(self.state_file.read_text())
        return result

    def entries(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def calls(self):
        return [entry['args'] for entry in self.entries()]

    def index(self, predicate):
        return next(i for i, args in enumerate(self.calls()) if predicate(args))

    def compose_index(self, *words, without=()):
        return self.index(lambda a: compose_command(a)[:len(words)] == list(words) and not set(without) & set(a))

    def backup_index(self):
        return self.index(lambda a: a[:1] == ['backup'])

    def migrate_index(self):
        return self.index(lambda a: 'app.database' in a and '--check' not in a)

    def ran(self, predicate):
        return any(predicate(a) for a in self.calls())

    def running(self, service):
        return [c for c in self.state['containers'] if c['service'] == service and c['running']]

    def web_images(self):
        return [c['image'] for c in self.running('web')]
