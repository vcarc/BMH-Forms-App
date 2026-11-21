"""The single deploy.sh path against a stateful fake docker, never a real host."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
R1, R2 = 'ghcr.io/bmh/app:r1', 'ghcr.io/bmh/app:r2'
VERSIONS = {'DB_VERSION': '8.0', 'REDIS_VERSION': '7-alpine', 'PHPMYADMIN_VERSION': '5.2',
            'CERTBOT_VERSION': 'v5.8.0'}
THIRD_PARTY = {'db': 'mysql:8.0', 'redis': 'redis:7-alpine', 'nginx': 'bmh-production-nginx:local',
               'phpmyadmin': 'phpmyadmin/phpmyadmin:5.2', 'certbot': 'certbot/certbot:v5.8.0'}


NGINX = THIRD_PARTY['nginx']


def image(release, schema=1, **extra):
    return {'id': 'sha256:' + release, 'release': release, 'schema': schema,
            'labels': ['io.bmh.app'], **extra}


def compose_command(args):
    """The Compose subcommand of a logged docker call (without the --env-file options)."""
    return args[5:] if args[:1] == ['compose'] else args


class DeployHarness(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='bmh-deploy-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.root / 'scripts').mkdir()
        shutil.copy(ROOT / 'scripts/deploy.sh', self.root / 'scripts/deploy.sh')
        (self.root / 'docker-compose.prod.yml').write_text('services: {}\n')
        self.write_versions()
        (self.root / '.env').write_text("DOMAIN='synthetic.example.test'\nDB_PASSWORD='secret'\n")
        (self.root / 'nginx/ssl').mkdir(parents=True)
        (self.root / 'nginx/ssl/cert.pem').write_text('issued')
        (self.root / 'nginx/ssl/key.pem').write_text('issued key')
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
                        BMH_READY_TIMEOUT='6')
        for name in ('BMH_APP_IMAGE', 'BMH_SMOKE_INSECURE', 'DB_VERSION', 'REDIS_VERSION'):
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
            for s in ('db', 'redis', 'web', 'scheduler', 'nginx', 'phpmyadmin', 'certbot')]

    def deploy(self, *args):
        self.state_file.write_text(json.dumps(self.state))
        result = subprocess.run(['bash', str(self.root / 'scripts/deploy.sh'), *args], cwd=self.bin,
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
        return self.index(lambda a: 'scripts/init_database.py' in a and '--check' not in a)

    def ran(self, predicate):
        return any(predicate(a) for a in self.calls())

    def running(self, service):
        return [c for c in self.state['containers'] if c['service'] == service and c['running']]

    def web_images(self):
        return [c['image'] for c in self.running('web')]


class TestRollingDeploy(DeployHarness):
    def test_rolling_deploy_swaps_web_without_stopping_the_proxy(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.state['images']['ghcr.io/bmh/app:r0'] = image('r0')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.web_images(), [R2])
        self.assertEqual(self.running('scheduler')[0]['image'], R2)
        # A complete deploy leaves no marker: CD reads it only after a failed deploy.
        self.assertFalse((self.root / '.deploy/new-release-live').exists())
        self.assertEqual(self.running('nginx')[0]['id'], 'nginx-old')
        self.assertEqual(sorted(self.state['images']), [NGINX, R1, R2])
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup']))
        self.assertFalse(self.ran(lambda a: 'scripts/init_database.py' in a and '--check' not in a))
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
        self.assertFalse(any('--insecure' in a for a in smoke))
        self.assertIn('https://synthetic.example.test/login', smoke[-1])
        self.assertFalse(any(self.root.glob('.deploy/current-*')) or any(self.root.glob('.deploy/previous-*')))

    def test_compose_is_told_the_images_by_variable_and_files_by_option(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.assertEqual(self.deploy(R2).returncode, 0)
        up_web = next(e for e in self.entries() if '--scale' in e['args'])
        self.assertEqual(up_web['image'], R2)
        self.assertEqual(up_web['args'][:5], ['compose', '--env-file', 'versions.env', '--env-file', '.env'])

    def test_same_image_rerun_changes_nothing(self):
        self.live(R2)
        before = [dict(c) for c in self.state['containers']]
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('already running', result.stdout)
        self.assertEqual(self.state['containers'], before)
        self.assertFalse(self.ran(lambda a: '--scale' in a or a[:1] == ['backup'] or 'scripts/init_database.py' in a))
        self.assertFalse(self.ran(lambda a: a[-2:] == ['-s', 'reload']))

    def test_unhealthy_candidate_is_removed_and_old_release_keeps_serving(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', healthy=False)
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('did not become healthy', result.stderr)
        self.assertEqual([c['id'] for c in self.state['containers'] if c['service'] == 'web'], ['web-old'])
        self.assertEqual(self.running('scheduler')[0]['image'], R1)
        self.assertFalse(self.ran(lambda a: a[-2:] == ['-s', 'reload']))
        self.assertTrue((self.root / '.deploy/last-failed-deploy.log').exists())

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
                self.assertEqual(self.deploy(R2).returncode, 0)

    def test_reload_waits_for_old_worker_pid_even_before_its_description_changes(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_WORKER_RACE'] = '1'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertGreaterEqual(self.state['worker_queries'], 3)
        queries = [i for i, a in enumerate(self.calls()) if a[-3:] == ['ps', '-o', 'pid,args']]
        self.assertLess(queries[2], self.index(lambda a: a == ['stop', '--time', '150', 'web-old']))

    def test_assets_are_copied_before_routing_and_the_two_newest_releases_stay(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        for age, release in ((300, 'r0'), (200, 'r1'), (100, 'oldest')):
            path = self.root / '.deploy/assets' / release
            path.mkdir(parents=True)
            (path / 'cold.js').write_text(release)
            os.utime(path, (time.time() - age, time.time() - age))
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(p.name for p in (self.root / '.deploy/assets').iterdir()), ['oldest', 'r2'])
        self.assertLess(self.index(lambda a: a[:1] == ['cp']), self.index(lambda a: a[-2:] == ['-s', 'reload']))

    def test_image_without_release_id_is_rejected_before_any_change(self):
        self.live(R1)
        self.state['registry'][R2] = image('dev')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('no release ID', result.stderr)
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] in (['stop'], ['up'])))

    def test_failed_public_check_reports_failure_but_keeps_the_new_release(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_SMOKE_DOWN'] = '1'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Public HTTPS check failed', result.stderr)
        self.assertEqual(self.web_images(), [R2])
        self.assertEqual(self.running('scheduler')[0]['image'], R2)
        # Traffic moved before the check failed, so CD must put the previous release back.
        self.assertTrue((self.root / '.deploy/new-release-live').exists())

    def test_changed_proxy_image_is_recreated_even_without_a_healthcheck(self):
        self.live(R2)
        candidate = 'ghcr.io/bmh/proxy@sha256:' + 'b' * 64
        self.env['BMH_NGINX_IMAGE'] = candidate
        self.state['images'][candidate] = image('proxy', labels=[], nocheck=True)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.running('nginx')[0]['image'], candidate)
        self.assertEqual(self.running('web')[0]['id'], 'web-old')

    def test_third_party_version_bumps_reach_the_running_server(self):
        self.live(R2)
        self.write_versions(PHPMYADMIN_VERSION='5.3', CERTBOT_VERSION='v5.9.0')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.running('phpmyadmin')[0]['image'], 'phpmyadmin/phpmyadmin:5.3')
        self.assertEqual(self.running('certbot')[0]['image'], 'certbot/certbot:v5.9.0')
        self.assertEqual(self.running('web')[0]['id'], 'web-old')
        self.assertEqual(self.running('db')[0]['id'], 'db-old')


class TestSchema(DeployHarness):
    def test_safe_migration_backs_up_then_migrates_while_the_old_release_serves(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        check = next(e for e in self.entries() if '--check' in e['args'])
        self.assertEqual(check['image'], R2)
        stop_scheduler = self.compose_index('stop', 'scheduler')
        scale = self.index(lambda a: '--scale' in a)
        self.assertTrue(self.backup_index() < stop_scheduler < self.migrate_index() < scale)
        self.assertEqual(self.state['schema'], 2)
        self.assertFalse(self.ran(lambda a: compose_command(a)[:2] == ['stop', 'web']))
        self.assertEqual(self.web_images(), [R2])
        self.assertEqual(self.running('scheduler')[0]['image'], R2)
        backup = next(a for a in self.calls() if a[:1] == ['backup'])
        self.assertIn('pre-migration', backup)

    def test_backup_gets_the_database_container_and_the_host_settings(self):
        (self.root / '.deploy/environment').write_text('BMH_ENVIRONMENT=staging\nBMH_BACKUP_BUCKET=synthetic-bucket\n')
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.assertEqual(self.deploy(R2).returncode, 0)
        backup = next(a for a in self.calls() if a[:1] == ['backup'])
        self.assertEqual(backup, ['backup', 'pre-migration', 'db-old', 'staging', 'synthetic-bucket'])

    def test_a_pending_migration_without_the_host_settings_is_refused_before_anything_is_touched(self):
        (self.root / '.deploy/environment').unlink()
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Missing .deploy/environment', result.stderr)
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or compose_command(a)[:1] in (['stop'], ['up'])))
        self.assertEqual(self.web_images(), [R1])

    def test_risky_migration_is_refused_before_anything_is_touched(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2, risky=True)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('risky migration', result.stderr)
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or compose_command(a)[:1] in (['stop'], ['up'])))
        self.assertFalse(self.ran(lambda a: 'scripts/init_database.py' in a and '--check' not in a))
        self.assertEqual(self.web_images(), [R1])
        self.assertEqual(self.running('scheduler')[0]['image'], R1)

    def test_older_image_on_a_newer_schema_proceeds_without_migrating_when_it_fits(self):
        self.live(R2, schema=2)
        self.state['images'][R1] = image('r1', schema=1)
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.ran(lambda a: '--check' in a and '--rollback' in a))
        self.assertEqual(self.web_images(), [R1])
        self.assertEqual(self.state['schema'], 2)
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or ('scripts/init_database.py' in a and '--check' not in a)))

    def test_older_image_that_needs_missing_columns_is_refused(self):
        self.live(R2, schema=2)
        self.state['images'][R1] = image('r1', schema=1, rollback=12)
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 1)
        self.assertIn('needs tables or columns the database lacks', result.stderr)
        self.assertEqual(self.web_images(), [R2])
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] in (['stop'], ['up'])))

    def test_database_error_is_refused_not_guessed(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.state['db_error'] = True
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('could not be checked', result.stderr)
        self.assertFalse(self.ran(lambda a: '--rollback' in a))
        self.assertEqual(self.web_images(), [R1])
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or compose_command(a)[:1] in (['stop'], ['up'])))

    def test_a_root_password_that_does_not_open_the_database_stops_before_any_change(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.env['BMH_FAIL'] = '--user=root'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('MySQL root password in .env does not open the running database', result.stderr)
        self.assertEqual(self.web_images(), [R1])
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or compose_command(a)[:1] in (['stop'], ['up'])))

    def test_failed_backup_stops_before_migrating(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.env['BMH_FAIL_BACKUP'] = '1'
        self.assertNotEqual(self.deploy(R2).returncode, 0)
        self.assertFalse(self.ran(lambda a: 'scripts/init_database.py' in a and '--check' not in a))
        self.assertEqual(self.web_images(), [R1])

    def test_failed_migration_leaves_the_old_web_serving_and_restarts_nothing(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.state['fail_migration'] = True
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 21)
        self.assertIn('Migration failed', result.stderr)
        self.assertEqual(self.running('scheduler'), [])
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        self.assertFalse(self.ran(lambda a: '--scale' in a))
        # The old release kept serving: there is nothing for CD to roll back.
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

    def test_failure_after_a_migration_restarts_the_old_scheduler(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2, healthy=False)
        self.assertNotEqual(self.deploy(R2).returncode, 0)
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        self.assertEqual([c['id'] for c in self.running('scheduler')], ['scheduler-old'])

    def test_failure_after_the_new_scheduler_started_does_not_restart_the_old_one(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.env['BMH_SMOKE_DOWN'] = '1'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('could not restart the scheduler', result.stderr)
        self.assertFalse(self.ran(lambda a: a == ['start', 'scheduler-old']))


class TestMaintenanceAndDataServices(DeployHarness):
    def test_maintenance_backs_up_stops_migrates_and_starts(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2, risky=True)
        result = self.deploy(R2, '--maintenance')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('WARNING', result.stderr)
        stop = self.compose_index('stop', 'web', 'scheduler')
        start = self.index(lambda a: '--force-recreate' in a and a[-1] == 'web')
        self.assertTrue(self.backup_index() < stop < self.migrate_index() < start)
        self.assertFalse(self.ran(lambda a: '--scale' in a))
        self.assertEqual(self.web_images(), [R2])
        self.assertEqual(self.state['schema'], 2)
        self.assertIn('--allow-risky', self.calls()[self.migrate_index()])

    def test_the_risky_flag_is_never_passed_outside_maintenance(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertFalse(self.ran(lambda a: '--allow-risky' in a))

    def test_maintenance_without_pending_migration_still_backs_up(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.assertEqual(self.deploy(R2, '--maintenance').returncode, 0)
        self.assertLess(self.backup_index(), self.compose_index('stop', 'web', 'scheduler'))
        self.assertFalse(self.ran(lambda a: 'scripts/init_database.py' in a and '--check' not in a))

    def test_database_image_change_backs_up_then_restarts_behind_the_maintenance_page(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stop = self.compose_index('stop', 'web', 'scheduler')
        db = self.index(lambda a: compose_command(a)[:3] == ['up', '-d', '--wait'])
        start = self.index(lambda a: '--force-recreate' in a and a[-1] == 'web')
        self.assertTrue(self.backup_index() < stop < db < start)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0.99')
        self.assertEqual(self.running('redis')[0]['id'], 'redis-old')
        self.assertFalse(self.ran(lambda a: '--scale' in a))
        self.assertEqual(self.web_images(), [R2])
        self.assertEqual(self.running('scheduler')[0]['image'], R2)

    def test_redis_image_change_restarts_without_a_backup(self):
        self.live(R2)
        self.write_versions(REDIS_VERSION='7.4-alpine')
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertEqual(self.running('redis')[0]['image'], 'redis:7.4-alpine')
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup']))

    def test_database_configuration_change_backs_up_then_restarts_behind_the_maintenance_page(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_DB'] = '--innodb-buffer-pool-size=512M'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('db: the configuration changed (same image)', result.stdout)
        self.assertNotIn('redis:', result.stdout)
        stop = self.compose_index('stop', 'web', 'scheduler')
        db = self.index(lambda a: compose_command(a)[:3] == ['up', '-d', '--wait'])
        start = self.index(lambda a: '--force-recreate' in a and a[-1] == 'web')
        self.assertTrue(self.backup_index() < stop < db < start)
        self.assertNotEqual(self.running('db')[0]['id'], 'db-old')
        self.assertEqual(self.running('redis')[0]['id'], 'redis-old')
        self.assertEqual(self.web_images(), [R2])
        self.assertNotIn('WARNING', result.stderr)

    def test_redis_configuration_change_restarts_only_redis_without_a_backup(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_REDIS'] = '--maxmemory 1gb'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('redis: the configuration changed (same image)', result.stdout)
        self.assertNotEqual(self.running('redis')[0]['id'], 'redis-old')
        self.assertEqual(self.running('db')[0]['id'], 'db-old')
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup']))

    def test_an_image_change_says_it_is_the_image(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        result = self.deploy(R2)
        self.assertIn('db: the image changed (mysql:8.0 to mysql:8.0.99)', result.stdout)

    def test_unchanged_definitions_keep_the_data_services_and_the_app_running(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_DB'] = 'x'
        self.env['BMH_FAKE_CONFIG_REDIS'] = 'y'
        for container in self.state['containers']:
            container['hash'] = container['image'] + '#' + {'db': 'x', 'redis': 'y'}.get(container['service'], '')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('configuration changed', result.stdout)
        self.assertNotIn('image changed', result.stdout)
        self.assertNotIn('WARNING', result.stderr)
        self.assertEqual([c['id'] for c in self.running('db') + self.running('redis')], ['db-old', 'redis-old'])
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] == ['stop']))

    def test_unhealthy_database_after_a_configuration_change_is_not_rolled_back_to_a_guess(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_DB'] = '--innodb-buffer-pool-size=999T'
        self.state['unhealthy'] = ['mysql:8.0']
        self.state['exits'] = ['mysql:8.0']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('MySQL did not become healthy with the new image or configuration', result.stderr)
        self.assertIn('Parameter Store', result.stderr)
        self.assertNotIn('restarting the previous image', result.stderr)
        self.assertNotIn('restore the old release', result.stderr)
        self.assertIn('Do not redeploy the old image', result.stderr)
        # The app stays stopped behind the maintenance page; nothing was started again.
        self.assertEqual(self.running('web'), [])
        self.assertEqual(self.running('scheduler'), [])
        self.assertFalse(self.ran(lambda a: a[:1] == ['start']))
        self.assertEqual(len([a for a in self.calls() if compose_command(a)[:3] == ['up', '-d', '--wait']]), 1)

    def test_an_image_and_configuration_change_together_cannot_be_restored_either(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        self.env['BMH_FAKE_CONFIG_DB'] = '--max-connections=5'
        self.state['unhealthy'] = ['mysql:8.0.99']
        self.state['exits'] = ['mysql:8.0.99']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('MySQL did not become healthy', result.stderr)
        self.assertNotIn('restore the old release', result.stderr)
        self.assertEqual(self.running('web'), [])

    def test_redis_configuration_failure_leaves_the_app_stopped_and_invents_no_restore(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_REDIS'] = '--maxmemory 1tb'
        self.state['unhealthy'] = ['redis:7-alpine']
        self.state['exits'] = ['redis:7-alpine']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Redis did not become healthy with the new configuration', result.stderr)
        self.assertNotIn('MySQL', result.stderr.split('The application is stopped')[0])
        self.assertIn('Do not redeploy the old image', result.stderr)
        self.assertNotIn('restore the old release', result.stderr)
        self.assertNotIn('restarting the previous image', result.stderr)
        self.assertEqual(self.running('web'), [])
        self.assertEqual(self.running('db')[0]['id'], 'db-old')
        self.assertFalse(self.ran(lambda a: a[:1] == ['start']))

    def test_a_failed_redis_does_not_blame_or_replace_a_healthy_new_mysql(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99', REDIS_VERSION='7.4-alpine')
        self.state['unhealthy'] = ['redis:7.4-alpine']
        self.state['exits'] = ['redis:7.4-alpine']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('new MySQL', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0.99')
        self.assertEqual(self.running('redis')[0]['image'], 'redis:7-alpine')
        self.assertIn('restarting the previous image (redis:7-alpine)', result.stderr)

    def test_a_changed_mysql_series_is_never_restored_by_the_script(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.4.1')
        self.state['unhealthy'] = ['mysql:8.4.1']
        self.state['exits'] = ['mysql:8.4.1']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('pre-update backup', result.stderr)
        self.assertNotIn('restarting the previous image', result.stderr)
        self.assertNotIn('restore the old release', result.stderr)
        self.assertEqual(self.running('web'), [])
        self.assertEqual(self.running('db'), [])

    def test_a_rotated_database_password_restarts_only_the_database_after_a_backup(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_DB'] = 'MYSQL_PASSWORD=rotated'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('db: the configuration changed', result.stdout)
        self.assertNotIn('redis:', result.stdout)
        self.assertLess(self.backup_index(), self.compose_index('stop', 'web', 'scheduler'))
        self.assertEqual(self.running('redis')[0]['id'], 'redis-old')

    def test_a_hash_that_compose_cannot_compute_stops_the_deploy_before_anything_is_touched(self):
        self.live(R2)
        self.env['BMH_FAIL'] = 'config --hash'
        self.env['BMH_FAKE_CONFIG_DB'] = 'changed'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('could not compute the configuration hash of db', result.stderr)
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup']))
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] in (['stop'], ['up'])))
        self.assertEqual([c['id'] for c in self.running('db') + self.running('web')], ['db-old', 'web-old'])

    def test_a_stopped_database_is_started_without_recreating_a_changed_running_redis(self):
        self.live(R2)
        self.running('db')[0]['running'] = False
        self.env['BMH_FAKE_CONFIG_REDIS'] = '--maxmemory 1gb'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        first_up = self.index(lambda a: compose_command(a)[:2] == ['up', '-d'])
        self.assertIn('--no-recreate', self.calls()[first_up])
        # Redis is replaced only by the change path, behind the maintenance page.
        self.assertLess(first_up, self.compose_index('stop', 'web', 'scheduler'))
        self.assertIn('redis: the configuration changed', result.stdout)
        self.assertNotEqual(self.running('redis')[0]['id'], 'redis-old')
        self.assertEqual(self.running('db')[0]['id'], 'db-old')

    def test_a_label_that_stays_different_after_the_restart_is_reported_loudly(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_DB'] = 'changed'
        self.env['BMH_FAKE_LABEL_DRIFT'] = '-drift'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('WARNING: db still differs from its definition', result.stderr)

    def test_a_stopped_database_with_a_changed_definition_is_started_then_replaced_after_a_backup(self):
        self.live(R2)
        self.running('db')[0]['running'] = False
        self.env['BMH_FAKE_CONFIG_DB'] = '--max-connections=5'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        first_up = self.index(lambda a: compose_command(a)[:2] == ['up', '-d'])
        self.assertIn('--no-recreate', self.calls()[first_up])
        self.assertTrue(first_up < self.backup_index() < self.compose_index('stop', 'web', 'scheduler'))
        db = self.running('db')[0]
        self.assertNotEqual(db['id'], 'db-old')
        self.assertEqual(db['hash'], 'mysql:8.0#--max-connections=5')
        self.assertNotIn('WARNING', result.stderr)

    def test_a_hash_failure_with_a_stopped_database_starts_nothing(self):
        self.live(R2)
        self.running('db')[0]['running'] = False
        self.env['BMH_FAIL'] = 'config --hash'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('could not compute the configuration hash of db; nothing was changed', result.stderr)
        self.assertEqual(self.running('db'), [])
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] in (['stop'], ['up'])))

    def test_a_digest_pinned_patch_release_is_restored_but_other_forms_are_not(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.46@sha256:' + 'a' * 64)
        self.state['unhealthy'] = ['mysql:8.0.46@sha256:' + 'a' * 64]
        self.state['exits'] = list(self.state['unhealthy'])
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('restarting the previous image (mysql:8.0)', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')

    def test_an_image_form_whose_series_is_unknown_is_never_restored(self):
        for tag in ('latest', '8'):
            with self.subTest(tag=tag):
                self.setUp()
                self.live(R2)
                self.write_versions(DB_VERSION=tag)
                self.state['unhealthy'] = ['mysql:' + tag]
                self.state['exits'] = ['mysql:' + tag]
                result = self.deploy(R2)
                self.assertEqual(result.returncode, 1)
                self.assertIn('pre-update backup', result.stderr)
                self.assertNotIn('restarting the previous image', result.stderr)
                self.assertEqual(self.running('db'), [])

    def test_a_restarting_database_is_never_replaced(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        self.state['unhealthy'] = ['mysql:8.0.99']
        self.state['restarting'] = ['mysql:8.0.99']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('not stopped (state: restarting', result.stderr)
        self.assertNotIn('restarting the previous image', result.stderr)
        self.assertEqual(self.running('web'), [])

    def test_an_up_error_with_both_services_healthy_replaces_nothing(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_DB'] = 'changed'
        self.env['BMH_FAIL'] = '--wait-timeout'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('although both look healthy now', result.stderr)
        self.assertNotIn('restarting the previous image', result.stderr)
        self.assertIn('Do not redeploy the old image', result.stderr)
        self.assertEqual([c['id'] for c in self.running('db')], ['db-old'])
        self.assertEqual(self.running('web'), [])

    def test_an_exited_database_with_a_stale_healthy_status_counts_as_failed(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99', REDIS_VERSION='7.4-alpine')
        self.state['exits'] = ['mysql:8.0.99']
        self.state['stale_health'] = ['mysql:8.0.99']
        self.state['unhealthy'] = ['redis:7.4-alpine']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('restarting the previous image (mysql:8.0, redis:7-alpine)', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')

    def test_unhealthy_database_that_has_exited_restarts_the_previous_image_and_the_old_app(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        self.state['unhealthy'] = ['mysql:8.0.99']
        self.state['exits'] = ['mysql:8.0.99']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('restarting the previous image (mysql:8.0', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        self.assertEqual([c['id'] for c in self.running('scheduler')], ['scheduler-old'])
        # The old web is checked and nginx reloaded, because its address may have changed.
        self.assertLess(self.index(lambda a: a[:1] == ['start']), self.index(lambda a: a[-2:] == ['-s', 'reload']))

    def test_database_that_is_still_running_unhealthy_is_never_replaced(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        self.state['unhealthy'] = ['mysql:8.0.99']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('not stopped (state: running', result.stderr)
        self.assertIn('Inspect the MySQL logs', result.stderr)
        self.assertNotIn('restore the old release', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0.99')
        self.assertEqual(self.running('web'), [])
        up_calls = [a for a in self.calls() if compose_command(a)[:3] == ['up', '-d', '--wait']]
        self.assertEqual(len(up_calls), 1)
        self.assertIn('--wait-timeout', up_calls[0])


class TestFirstDeployAndGuards(DeployHarness):
    def test_first_deploy_starts_the_whole_stack_on_the_certificate_ansible_provided(self):
        (self.root / 'nginx/ssl/.placeholder').write_text('')
        self.state['registry'][R1] = image('r1')
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for service in THIRD_PARTY | {'web': 0, 'scheduler': 0}:
            self.assertEqual(len(self.running(service)), 1, service)
        self.assertEqual(self.state['schema'], 1)
        self.assertFalse(self.ran(lambda a: '--scale' in a))

    def test_missing_certificate_stops_before_anything_is_touched_and_none_is_created(self):
        self.state['registry'][R1] = image('r1')
        for missing in ('cert.pem', 'key.pem'):
            (self.root / 'nginx/ssl' / missing).unlink()
            result = self.deploy(R1)
            self.assertEqual(result.returncode, 1)
            self.assertIn('No certificate for Nginx', result.stderr)
            self.assertIn('infra/ansible/deploy.yml', result.stderr)
            self.assertFalse((self.root / 'nginx/ssl' / missing).exists())
            self.assertEqual(self.running('db'), [])
            (self.root / 'nginx/ssl' / missing).write_text('issued')

    def test_certificate_symlinks_this_user_cannot_follow_count_as_present(self):
        # On a server the pair links into Certbot's root-only folders: the deploy user cannot follow the links,
        # Nginx (root) can. Dangling links model that: the script must not refuse them.
        self.state['registry'][R1] = image('r1')
        for name in ('cert.pem', 'key.pem'):
            (self.root / 'nginx/ssl' / name).unlink()
            (self.root / 'nginx/ssl' / name).symlink_to('live/example/unreadable-' + name)
        result = self.deploy(R1)
        self.assertNotIn('No certificate for Nginx', result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_placeholder_marker_keeps_the_smoke_check_insecure_on_a_retry(self):
        (self.root / 'nginx/ssl/.placeholder').write_text('')
        self.state['registry'][R1] = image('r1')
        self.env['BMH_SMOKE_DOWN'] = '1'
        self.assertNotEqual(self.deploy(R1).returncode, 0)
        self.env.pop('BMH_SMOKE_DOWN')
        self.log.unlink()
        self.assertEqual(self.deploy(R1).returncode, 0)
        self.assertTrue(any('--insecure' in a for a in self.calls() if a[:1] == ['host-curl']))
        (self.root / 'nginx/ssl/.placeholder').unlink()
        self.log.unlink()
        self.assertEqual(self.deploy(R1).returncode, 0)
        self.assertFalse(any('--insecure' in a for a in self.calls() if a[:1] == ['host-curl']))

    def test_unconfigured_server_stops_before_docker(self):
        (self.root / '.env').unlink()
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Configure', result.stderr)
        self.assertEqual(self.calls(), [])

    def test_second_deploy_fails_fast_while_the_lock_is_held(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        holder = subprocess.Popen(['flock', str(self.root / '.deploy/deploy.lock'), 'sleep', '30'])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        deadline = time.time() + 5
        while time.time() < deadline and subprocess.run(
                ['flock', '-n', str(self.root / '.deploy/deploy.lock'), 'true']).returncode == 0:
            time.sleep(0.05)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Another deploy or the daily backup is running', result.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_killed_deploy_leaves_no_lock_behind(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_INTERRUPT_SCALE'] = '1'
        self.assertNotEqual(self.deploy(R2).returncode, 0)
        self.env.pop('BMH_INTERRUPT_SCALE')
        self.assertEqual(self.deploy(R2).returncode, 0)

    def test_invalid_arguments_stop_before_any_operation(self):
        for args in ((), ('--rollback',), (R1, R2), (R1, '--typo'), ('--maintenance',)):
            with self.subTest(args=args):
                self.assertEqual(self.deploy(*args).returncode, 2)
        self.assertEqual(self.calls(), [])


class TestReviewedBehaviour(DeployHarness):
    def test_same_image_rerun_needs_the_scheduler_too_and_keeps_the_rollback_image(self):
        self.live(R2)
        self.state['images'][R1] = image('r1')
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertIn(R1, self.state['images'])
        self.live(R2)
        self.running('scheduler')[0]['image'] = R1
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertEqual(self.running('scheduler')[0]['image'], R2)

    def test_cancel_while_the_old_container_stops_keeps_the_new_one_live(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_INTERRUPT_STOP'] = '1'
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.web_images(), [R2])
        self.assertIn('web01:5000', (self.root / '.deploy/routing/web.conf').read_text())
        self.assertEqual(sum(1 for a in self.calls() if a[-2:] == ['-s', 'reload']), 1)

    def test_a_failed_restart_names_the_real_previous_image(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', healthy=False)
        result = self.deploy(R2, '--maintenance')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('scripts/deploy.sh ' + R1, result.stderr)

    def test_failed_migration_says_what_is_stopped_and_how_to_inspect(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.state['fail_migration'] = True
        rolling = self.deploy(R2)
        self.assertIn('The old web container keeps serving', rolling.stderr)
        self.assertIn('scheduler is still stopped', rolling.stderr)
        self.assertIn('COMPOSE_FILE=docker-compose.prod.yml BMH_APP_IMAGE=' + R2, rolling.stderr)
        self.assertIn('--env-file versions.env --env-file .env run --rm --no-deps -T web flask', rolling.stderr)
        self.live(R1)
        stopped = self.deploy(R2, '--maintenance')
        self.assertIn('The web container is stopped', stopped.stderr)
        self.assertNotIn('keeps serving', stopped.stderr)

    def test_manual_rollback_copies_the_running_nginx_image(self):
        self.live(R2)
        proxy = 'ghcr.io/bmh/proxy@sha256:' + 'c' * 64
        self.state['images'][proxy] = image('proxy', labels=[])
        self.running('nginx')[0]['image'] = proxy
        self.state['images'][R1] = image('r1')
        self.env.pop('BMH_NGINX_IMAGE')
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.web_images(), [R1])
        self.assertEqual(self.running('nginx')[0]['id'], 'nginx-old')

    def test_no_nginx_image_anywhere_is_refused(self):
        self.state['registry'][R1] = image('r1')
        self.env.pop('BMH_NGINX_IMAGE')
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 1)
        self.assertIn('BMH_NGINX_IMAGE', result.stderr)
        self.assertFalse(self.ran(lambda a: a[:1] == ['pull']))

    def test_low_disk_space_stops_before_the_pull(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_FREE_MB'] = '500'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('500 MB free', result.stderr)
        self.assertFalse(self.ran(lambda a: a[:1] == ['pull']))

    def test_phpmyadmin_recreation_reloads_nginx(self):
        self.live(R2)
        self.write_versions(PHPMYADMIN_VERSION='5.3')
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertTrue(self.ran(lambda a: a[-2:] == ['-s', 'reload']))
        self.log.unlink()
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertFalse(self.ran(lambda a: a[-2:] == ['-s', 'reload']))

    def test_a_running_one_off_container_blocks_a_second_migration(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.state['containers'].append({'id': 'oneoff-1', 'service': 'migration', 'image': R1, 'running': True, 'oneoff': True})
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('one-off container', result.stderr)
        self.assertFalse(self.ran(lambda a: 'scripts/init_database.py' in a and '--check' not in a))

    def test_the_failed_deploy_log_is_private(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', healthy=False)
        self.assertNotEqual(self.deploy(R2).returncode, 0)
        self.assertEqual((self.root / '.deploy/last-failed-deploy.log').stat().st_mode & 0o777, 0o600)

    def test_a_dropped_ssh_session_does_not_stop_the_deploy(self):
        self.assertIn("trap '' HUP PIPE", (ROOT / 'scripts/deploy.sh').read_text())

    def test_a_proxy_running_another_image_fails_the_deploy(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.state['keep'] = ['nginx']
        self.state['images']['bmh-production-nginx:new'] = image('proxy', labels=[])
        self.env['BMH_NGINX_IMAGE'] = 'bmh-production-nginx:new'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Nginx runs ' + NGINX + ', not bmh-production-nginx:new', result.stderr)


if __name__ == '__main__':
    unittest.main()
