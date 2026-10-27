"""The single deploy.sh path against a stateful fake docker, never a real host."""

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


def image(release, schema=1, **extra):
    return {'id': 'sha256:' + release, 'release': release, 'schema': schema,
            'labels': ['io.bmh.app'], **extra}


class DeployHarness(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='bmh-deploy-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.root / 'scripts/lib').mkdir(parents=True)
        for name in ('deploy.sh', 'lib/deployment.sh', 'lib/compose.sh', 'lib/environment.sh'):
            shutil.copy(ROOT / 'scripts' / name, self.root / 'scripts' / name)
        (self.root / 'docker-compose.prod.yml').write_text('services: {}\n')
        (self.root / 'load_secrets.sh').write_text('export DOMAIN=synthetic.example.test\n')
        (self.root / 'scripts/migrate_database.sh').write_text(
            'echo "MIGRATE $BMH_APP_IMAGE $BMH_DEPLOY_LOCK_PID $(cat .deploy/lock/pid)" >> "$BMH_MIGRATION_LOG"\n'
            '[ -z "${BMH_FAIL_MIGRATION:-}" ] || exit 21\n'
            f'"{sys.executable}" -c "import json,os; p=os.environ[\'BMH_FAKE_STATE\']; s=json.load(open(p)); '
            's[\'schema\']=next(i[\'schema\'] for r,i in s[\'images\'].items() if r==os.environ[\'BMH_APP_IMAGE\']); '
            'json.dump(s,open(p,\'w\'))"\n')
        self.state_file = self.root / 'state.json'
        self.log = self.root / 'commands.jsonl'
        self.migrations = self.root / 'migrations.log'
        self.stub('docker', (ROOT / 'tests/support/fake_docker.py').read_text())
        self.stub('sleep', 'pass\n')
        self.stub('openssl', "import sys\nfrom pathlib import Path\nfor flag in ('-keyout', '-out'):\n    Path(sys.argv[sys.argv.index(flag) + 1]).write_text('synthetic certificate')\n")
        self.stub('df', 'print("Filesystem MB Used Available Capacity Mounted")\n'
                        'print("synthetic 102400 10000 92400 10% /")\n')
        self.stub('curl', """import json, os, sys
state = json.load(open(os.environ['BMH_FAKE_STATE']))
with open(os.environ['BMH_COMMAND_LOG'], 'a') as log:
    log.write(json.dumps({'args': ['host-curl', *sys.argv[1:]]}) + '\\n')
if os.getenv('BMH_SMOKE_DOWN'):
    sys.exit(7)
running = lambda service: [c for c in state['containers'] if c['service'] == service and c['running']]
if not running('nginx') or not running('web'):
    sys.exit(7)
release = state['images'][running('web')[0]['image']]['release']
open(sys.argv[sys.argv.index('-D') + 1], 'w').write(f'HTTP/2 200\\r\\nx-bmh-release: {release}\\r\\n')
""")
        self.env = dict(os.environ, PATH=f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
                        BMH_FAKE_STATE=str(self.state_file), BMH_COMMAND_LOG=str(self.log),
                        BMH_MIGRATION_LOG=str(self.migrations), BMH_MIN_AVAILABLE_MB='1',
                        BMH_READY_TIMEOUT='6')
        self.env.pop('BMH_APP_IMAGE', None)
        self.env.pop('BMH_SMOKE_INSECURE', None)
        self.state = {'images': {}, 'registry': {}, 'containers': [], 'schema': 0, 'next': 0}

    def stub(self, name, source):
        path = self.bin / name
        path.write_text(f'#!{sys.executable}\n' + source)
        path.chmod(0o755)

    def live(self, ref, schema=1, previous=None):
        """A host serving ref, as left by an earlier deploy."""
        self.state['images'][ref] = image(ref.rsplit(':', 1)[1], schema)
        self.state['schema'] = schema
        self.state['containers'] = [
            {'id': s + '-old', 'service': s, 'image': ref if s in ('web', 'scheduler') else s, 'running': True}
            for s in ('db', 'redis', 'web', 'scheduler', 'nginx')]
        (self.root / '.deploy').mkdir(exist_ok=True)
        (self.root / '.deploy/current-image').write_text(ref + '\n')
        if previous:
            (self.root / '.deploy/previous-image').write_text(previous + '\n')

    def deploy(self, *args, script='deploy.sh'):
        self.state_file.write_text(json.dumps(self.state))
        result = subprocess.run(['bash', str(self.root / 'scripts' / script), *args], cwd=self.bin,
                                env=self.env, text=True, capture_output=True, timeout=30)
        self.state = json.loads(self.state_file.read_text())
        return result

    def calls(self):
        return [c['args'] for c in map(json.loads, self.log.read_text().splitlines())] if self.log.exists() else []

    def index(self, predicate):
        return next(i for i, args in enumerate(self.calls()) if predicate(args))

    def running(self, service):
        return [c for c in self.state['containers'] if c['service'] == service and c['running']]

    def record(self, name):
        path = self.root / '.deploy' / name
        return path.read_text().strip() if path.exists() else None

    def assert_unlocked(self):
        self.assertFalse((self.root / '.deploy/lock').exists())


class TestDeploy(DeployHarness):
    def test_rollback_keeps_the_proxy_paired_with_the_previous_application(self):
        self.live(R1)
        proxy = 'ghcr.io/bmh/proxy@sha256:' + 'a' * 64
        older_proxy = 'ghcr.io/bmh/proxy@sha256:' + 'b' * 64
        self.env['BMH_NGINX_IMAGE'] = proxy
        self.state['images'][proxy] = image('proxy', labels=[])
        self.state['images'][older_proxy] = image('older-proxy', labels=[])
        self.state['registry'][R2] = image('r2')
        self.running('nginx')[0]['image'] = proxy
        (self.root / '.deploy/current-nginx-image').write_text(proxy + '\n')
        (self.root / '.deploy/previous-nginx-image').write_text(older_proxy + '\n')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.record('previous-nginx-image'), proxy)
        result = self.deploy('--rollback')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.running('web')[0]['image'], R1)
        self.assertEqual(self.running('nginx')[0]['image'], proxy)

    def test_failed_public_check_preserves_the_previous_app_and_proxy_for_rollback(self):
        self.live(R1)
        previous = 'ghcr.io/bmh/proxy@sha256:' + 'a' * 64
        candidate = 'ghcr.io/bmh/proxy@sha256:' + 'b' * 64
        self.env.update(BMH_NGINX_IMAGE=candidate, BMH_SMOKE_DOWN='1')
        for proxy in (previous, candidate):
            self.state['images'][proxy] = image('proxy', labels=[])
        self.state['registry'][R2] = image('r2')
        self.running('nginx')[0]['image'] = previous
        (self.root / '.deploy/current-nginx-image').write_text(previous + '\n')
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.record('previous-image'), R1)
        self.assertEqual(self.record('previous-nginx-image'), previous)
        self.env.pop('BMH_SMOKE_DOWN')
        result = self.deploy('--rollback')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.running('web')[0]['image'], R1)
        self.assertEqual(self.running('nginx')[0]['image'], previous)

    def test_rolling_deploy_swaps_web_without_stopping_the_proxy(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.state['images']['ghcr.io/bmh/app:r0'] = image('r0')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        web = self.running('web')
        self.assertEqual([c['image'] for c in web], [R2])
        self.assertEqual(self.running('scheduler')[0]['image'], R2)
        self.assertEqual(self.running('nginx')[0]['id'], 'nginx-old')
        self.assertEqual((self.record('current-image'), self.record('previous-image')), (R2, R1))
        self.assertEqual(sorted(self.state['images']), [R1, R2])
        self.assertFalse(self.migrations.exists())
        scale = self.index(lambda a: '--scale' in a)
        health = self.index(lambda a: a[:1] == ['exec'] and any(x.endswith('/health') for x in a))
        first_reload = self.index(lambda a: a[-2:] == ['-s', 'reload'])
        stop_old = self.index(lambda a: a == ['stop', '--time', '150', 'web-old'])
        self.assertLess(self.index(lambda a: a[:1] == ['pull']), scale)
        self.assertTrue(scale < health < first_reload < stop_old)
        generations = [i for i, a in enumerate(self.calls()) if a[-3:] == ['ps', '-o', 'pid,args']]
        self.assertTrue(generations[0] < first_reload < generations[-1] < stop_old)
        self.assertIn('web01:5000', (self.root / '.deploy/routing/web.conf').read_text())
        smoke = [a for a in self.calls() if a[:1] == ['host-curl']]
        self.assertTrue(smoke)
        self.assertFalse(any('--insecure' in a for a in smoke))
        self.assertIn('https://synthetic.example.test/login', smoke[-1])
        self.assert_unlocked()

    def test_same_image_redeploy_keeps_previous_image_and_assets_for_offline_rollback(self):
        self.live(R2, previous=R1)
        self.state['images'][R1] = image('r1')
        assets = self.root / '.deploy/assets/r1'
        assets.mkdir(parents=True)
        (assets / 'cold.js').write_text('previous release')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(R1, self.state['images'])
        self.assertEqual((assets / 'cold.js').read_text(), 'previous release')
        self.assertEqual(self.record('previous-image'), R1)
        self.assertEqual(self.deploy('--rollback').returncode, 0)
        self.assertFalse(any(a == ['pull', R1] for a in self.calls()))

    def test_assets_are_extracted_before_routing_and_keep_only_two_releases(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        for release in ('r0', 'r1'):
            path = self.root / '.deploy/assets' / release
            path.mkdir(parents=True)
            (path / 'cold.js').write_text(release)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(p.name for p in (self.root / '.deploy/assets').iterdir()), ['r1', 'r2'])
        self.assertLess(self.index(lambda a: a[:1] == ['cp']),
                        self.index(lambda a: a[-2:] == ['-s', 'reload']))

    def test_partial_or_interrupted_scale_up_removes_only_new_containers(self):
        for failure in ('BMH_PARTIAL_SCALE', 'BMH_INTERRUPT_SCALE'):
            with self.subTest(failure=failure):
                self.live(R1)
                self.state['registry'][R2] = image('r2')
                self.env[failure] = '1'
                result = self.deploy(R2)
                self.env.pop(failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual([c['id'] for c in self.state['containers'] if c['service'] == 'web'], ['web-old'])
                self.assertEqual(self.record('current-image'), R1)
                self.assert_unlocked()
                self.assertEqual(self.deploy(R2).returncode, 0)

    def test_reload_waits_for_old_worker_pid_even_before_its_description_changes(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_WORKER_RACE'] = '1'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertGreaterEqual(self.state['worker_queries'], 3)
        queries = [i for i, a in enumerate(self.calls()) if a[-3:] == ['ps', '-o', 'pid,args']]
        stop = self.index(lambda a: a == ['stop', '--time', '150', 'web-old'])
        self.assertLess(queries[2], stop)

    def test_schema_change_requires_an_explicit_migration_mode(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('--compatible-migrations', result.stderr)
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        self.assertEqual(self.running('scheduler')[0]['image'], R1)
        self.assertEqual(self.record('current-image'), R1)
        self.assertFalse(self.migrations.exists())
        self.assert_unlocked()

    def test_compatible_migration_runs_while_the_old_release_serves(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        result = self.deploy(R2, '--compatible-migrations')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        migrate, pid, owner = self.migrations.read_text().split()[1:]
        self.assertEqual((migrate, pid), (R2, owner))
        self.assertEqual(self.state['schema'], 2)
        self.assertFalse(any(a == ['compose', '-f', 'docker-compose.prod.yml', 'stop', 'web'] for a in self.calls()))
        self.assertEqual([c['image'] for c in self.running('web')], [R2])

    def test_maintenance_stops_web_before_migrating(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        result = self.deploy(R2, '--maintenance')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stop_web = self.index(lambda a: a[-2:] == ['stop', 'web'])
        start_web = self.index(lambda a: '--force-recreate' in a and a[-1] == 'web')
        self.assertLess(stop_web, start_web)
        self.assertFalse(any('--scale' in a for a in self.calls()))
        self.assertEqual([c['image'] for c in self.running('web')], [R2])

    def test_failed_migration_restarts_nothing(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.env['BMH_FAIL_MIGRATION'] = '1'
        result = self.deploy(R2, '--compatible-migrations')
        self.assertEqual(result.returncode, 21)
        self.assertIn('Migration failed', result.stderr)
        self.assertEqual(self.running('scheduler'), [])
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        self.assertEqual(self.record('current-image'), R1)
        self.assert_unlocked()

    def test_unhealthy_candidate_is_removed_and_old_release_keeps_serving(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', healthy=False)
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('did not become healthy', result.stderr)
        self.assertEqual([c['id'] for c in self.state['containers'] if c['service'] == 'web'], ['web-old'])
        self.assertTrue(self.running('web'))
        self.assertEqual(self.running('scheduler')[0]['image'], R1)
        self.assertFalse(any(a[-2:] == ['-s', 'reload'] for a in self.calls()))
        self.assertTrue((self.root / '.deploy/last-failed-deploy.log').exists())
        self.assertEqual((self.record('current-image'), self.record('previous-image')), (R1, None))
        self.assert_unlocked()

    def test_image_without_release_id_is_rejected_before_any_change(self):
        self.live(R1)
        self.state['registry'][R2] = image('dev')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('no release ID', result.stderr)
        self.assertFalse(any(a[:4] == ['compose', '-f', 'docker-compose.prod.yml', 'stop'] for a in self.calls()))

    def test_rollback_swaps_records_and_never_migrates(self):
        self.live(R2, previous=R1)
        self.state['images'][R1] = image('r1')
        result = self.deploy('--rollback')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([c['image'] for c in self.running('web')], [R1])
        self.assertEqual((self.record('current-image'), self.record('previous-image')), (R1, R2))
        self.assertFalse(self.migrations.exists())

    def test_rollback_across_schema_change_needs_confirmation(self):
        self.live(R2, schema=2, previous=R1)
        self.state['images'][R1] = image('r1', schema=1)
        result = self.deploy('--rollback')
        self.assertEqual(result.returncode, 1)
        self.assertIn('never undoes migrations', result.stderr)
        self.assertEqual([c['image'] for c in self.running('web')], [R2])
        result = self.deploy('--rollback', '--compatible-migrations')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([c['image'] for c in self.running('web')], [R1])
        self.assertEqual(self.state['schema'], 2)
        self.assertFalse(self.migrations.exists())

    def test_first_deploy_starts_the_whole_stack(self):
        self.state['registry'][R1] = image('r1')
        result = self.deploy(R1, '--maintenance')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for service in ('db', 'redis', 'web', 'scheduler', 'nginx'):
            self.assertEqual(len(self.running(service)), 1, service)
        self.assertEqual(self.migrations.read_text().split()[1], R1)
        self.assertEqual((self.record('current-image'), self.record('previous-image')), (R1, None))

    def test_failed_public_check_reports_failure_but_keeps_the_new_release(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_SMOKE_DOWN'] = '1'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('scripts/deploy.sh --rollback', result.stderr)
        self.assertEqual([c['image'] for c in self.running('web')], [R2])
        self.assertEqual(self.record('current-image'), R2)
        self.assertEqual(self.running('scheduler')[0]['image'], R2)
        self.assert_unlocked()

    def test_secret_or_config_failure_stops_before_docker_changes(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        (self.root / 'load_secrets.sh').write_text('return 9\n')
        self.assertEqual(self.deploy(R2).returncode, 9)
        self.assertEqual(self.calls(), [])
        (self.root / 'load_secrets.sh').write_text('export DOMAIN=synthetic.example.test\n')
        self.env['BMH_FAIL'] = 'config --quiet'
        self.assertEqual(self.deploy(R2).returncode, 19)
        self.assertFalse(any(a[:1] == ['pull'] or 'stop' in a for a in self.calls()))
        self.assert_unlocked()

    def test_existing_lock_blocks_without_touching_docker(self):
        self.live(R1)
        (self.root / '.deploy/lock').mkdir()
        (self.root / '.deploy/lock/pid').write_text('another-owner')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.calls(), [])
        self.assertEqual((self.root / '.deploy/lock/pid').read_text(), 'another-owner')

    def test_invalid_arguments_stop_before_any_operation(self):
        for args in ((), ('--rollback', '--maintenance'), (R1, R2), (R1, '--typo'),
                     (R1, '--maintenance', '--compatible-migrations')):
            with self.subTest(args=args):
                self.assertEqual(self.deploy(*args).returncode, 2)
        self.assertEqual(self.calls(), [])


class TestFirstDeployment(DeployHarness):
    def setUp(self):
        super().setUp()
        self.stub('openssl', "import sys\nfrom pathlib import Path\nfor flag in ('-keyout', '-out'):\n    Path(sys.argv[sys.argv.index(flag) + 1]).write_text('synthetic certificate')\n")

    def test_legacy_cutover_preserves_recovery_containers_and_assets(self):
        self.state['registry'][R2] = image('r2')
        self.state['images']['legacy-image'] = image('legacy')
        self.state['containers'] = [{'id': 'legacy-web', 'service': 'release', 'image': 'legacy-image', 'running': True}]
        state = self.root / '.deploy'
        (state / 'assets/legacy').mkdir(parents=True)
        (state / 'assets/legacy/cold.js').write_text('legacy asset')
        (state / 'active').write_text('legacy legacy-image legacy-web\n')
        result = self.deploy(R2, '--maintenance')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        legacy = next(c for c in self.state['containers'] if c['id'] == 'legacy-web')
        self.assertFalse(legacy['running'])
        self.assertIn('legacy-image', self.state['images'])
        self.assertEqual((state / 'assets/legacy/cold.js').read_text(), 'legacy asset')
        self.assertTrue((state / 'legacy-recovery/active').exists())
        self.assertEqual(self.record('current-image'), R2)
        self.assert_unlocked()

    def test_invalid_candidate_never_stops_legacy_services(self):
        self.state['registry'][R2] = image('dev')
        (self.root / '.deploy').mkdir()
        (self.root / '.deploy/active').write_text('legacy old-image old-container\n')
        result = self.deploy(R2, '--maintenance')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(a[0] in ('stop', 'rm') for a in self.calls()))
        self.assertTrue((self.root / '.deploy/active').exists())
        self.assert_unlocked()

    def test_failed_cutover_keeps_legacy_recovery_material(self):
        self.state['registry'][R2] = image('r2')
        self.state['images']['legacy-image'] = image('legacy')
        self.state['containers'] = [{'id': 'legacy-web', 'service': 'release', 'image': 'legacy-image', 'running': True}]
        state = self.root / '.deploy'
        (state / 'assets/legacy').mkdir(parents=True)
        (state / 'assets/legacy/cold.js').write_text('legacy asset')
        (state / 'active').write_text('legacy legacy-image legacy-web\n')
        self.env['BMH_FAIL_MIGRATION'] = '1'
        result = self.deploy(R2, '--maintenance')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('legacy-image', self.state['images'])
        self.assertTrue(any(c['id'] == 'legacy-web' for c in self.state['containers']))
        self.assertEqual((state / 'assets/legacy/cold.js').read_text(), 'legacy asset')
        self.assertTrue((state / 'active').exists())

    def test_existing_managed_certificate_is_preserved(self):
        self.state['registry'][R2] = image('r2')
        live = self.root / 'nginx/ssl/live/synthetic.example.test'
        live.mkdir(parents=True)
        for name in ('fullchain.pem', 'privkey.pem'):
            (live / name).write_text('issued')
        result = self.deploy(R2, '--maintenance')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((live / 'privkey.pem').read_text(), 'issued')
        self.assertEqual((self.root / 'nginx/ssl/key.pem').stat().st_mode & 0o777, 0o600)
        self.assertFalse(any('--insecure' in a for a in self.calls()))

    def test_build_option_is_rejected(self):
        self.assertEqual(self.deploy('--build').returncode, 2)
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
