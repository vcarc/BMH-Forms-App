"""deploy.sh: the rolling release, the schema checks, the first deploy, the guards and the rollbacks."""

import json
import os
import shutil
import subprocess
import time
import unittest

from tests.support.deploy_harness import DeployHarness, NGINX, OTHER_PIN, PLACEHOLDER_PIN, R1, R2, THIRD_PARTY, compose_command, image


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
        self.assertFalse(self.ran(lambda a: 'app.database' in a and '--check' not in a))
        scale = self.index(lambda a: '--scale' in a)
        health = self.index(lambda a: a[:1] == ['exec'] and any(x.endswith('/health') for x in a))
        first_reload = self.index(lambda a: a[-2:] == ['-s', 'reload'])
        stop_old = self.index(lambda a: a == ['stop', '--time', '150', 'web-old'])
        self.assertLess(self.index(lambda a: a[:1] == ['pull']), scale)
        self.assertTrue(scale < health < first_reload < stop_old)
        generations = [i for i, a in enumerate(self.calls()) if a[-3:] == ['ps', '-o', 'pid,args']]
        self.assertTrue(generations[0] < first_reload < generations[-1] < stop_old)
        # Nginx first looks up the new container while the old one serves, then switches; it follows the address of the one it serves from.
        servers = [[line for line in route.splitlines() if line.startswith('server ')] for route in self.state['nginx_routes']]
        self.assertEqual(servers, [['server web:5000;', 'server web01:5000 resolve down;'], ['server web01:5000 resolve;']])
        self.assertIn('resolver 127.0.0.11 ', self.state['nginx_route'])
        self.assertIn('zone ', self.state['nginx_route'])
        self.assertEqual((self.root / '.deploy/routing/web.conf').read_text(), self.state['nginx_route'])
        smoke = [a for a in self.calls() if a[:1] == ['host-curl']]
        self.assertFalse(any('--insecure' in a for a in smoke))
        self.assertIn('https://synthetic.example.test/login', smoke[-1])
        self.assertFalse(any(self.root.glob('.deploy/current-*')) or any(self.root.glob('.deploy/previous-*')))
        # Compose is told the image by variable and the environment files by option.
        up_web = next(e for e in self.entries() if '--scale' in e['args'])
        self.assertEqual(up_web['image'], R2)
        self.assertEqual(up_web['args'][:7], ['compose', '--project-directory', str(self.root), '--env-file', str(self.root / 'versions.env'),
                                              '--env-file', str(self.root / '.env')])

    def test_same_image_rerun_changes_nothing(self):
        self.live(R2)
        before = [dict(c) for c in self.state['containers']]
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('already running', result.stdout)
        self.assertEqual(self.state['containers'], before)
        self.assertFalse(self.ran(lambda a: '--scale' in a or a[:1] == ['backup'] or 'app.database' in a))
        self.assertFalse(self.ran(lambda a: a[-2:] == ['-s', 'reload']))

    def test_same_image_with_changed_settings_is_released_rolling(self):
        # Configure rewrote .env from Parameter Store (for example a new reCAPTCHA secret); the image is the same.
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_WEB'] = 'new-settings'
        self.env['BMH_FAKE_CONFIG_SCHEDULER'] = 'new-settings'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('web: the configuration changed (same image).', result.stdout)
        self.assertNotIn('already running', result.stdout)
        self.assertEqual(self.web_images(), [R2])
        self.assertNotIn('web-old', [c['id'] for c in self.running('web')])
        self.assertLess(self.index(lambda a: '--scale' in a), self.index(lambda a: a == ['stop', '--time', '150', 'web-old']))
        self.assertEqual(self.running('scheduler')[0]['hash'], f'{R2}#new-settings')
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or ('app.database' in a and '--check' not in a)))
        self.assertIn(R2, self.state['images'])
        # The next run finds the settings applied and changes nothing.
        before = [dict(c) for c in self.state['containers']]
        again = self.deploy(R2)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn('already running', again.stdout)
        self.assertEqual(self.state['containers'], before)

    def test_changed_scheduler_settings_alone_also_release(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_SCHEDULER'] = 'new-settings'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('scheduler: the configuration changed (same image).', result.stdout)
        self.assertEqual(self.running('scheduler')[0]['hash'], f'{R2}#new-settings')

    def test_unreadable_configuration_hash_stops_before_anything_changes(self):
        for failure in ('--hash=web', '--hash=scheduler'):
            with self.subTest(failure=failure):
                self.live(R2)
                before = [dict(c) for c in self.state['containers']]
                self.env['BMH_FAIL'] = failure
                result = self.deploy(R2)
                self.env.pop('BMH_FAIL')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('could not compute the configuration hash', result.stderr)
                self.assertEqual(self.state['containers'], before)
                self.assertFalse(self.ran(lambda a: '--scale' in a or a[-2:] == ['-s', 'reload']))

    def test_failed_settings_release_keeps_the_old_container_serving(self):
        self.live(R2)
        self.env['BMH_FAKE_CONFIG_WEB'] = 'new-settings'
        self.env['BMH_PARTIAL_SCALE'] = '1'
        result = self.deploy(R2)
        self.env.pop('BMH_PARTIAL_SCALE')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([c['id'] for c in self.state['containers'] if c['service'] == 'web'], ['web-old'])
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertNotIn('web-old', [c['id'] for c in self.running('web')])

    def test_unhealthy_candidate_is_removed_and_old_release_keeps_serving(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', healthy=False)
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('did not become healthy', result.stderr)
        self.assertEqual([c['id'] for c in self.state['containers'] if c['service'] == 'web'], ['web-old'])
        self.assertEqual(self.running('scheduler')[0]['image'], R1)
        self.assertFalse(self.ran(lambda a: a[-2:] == ['-s', 'reload']))
        self.assertEqual((self.root / '.deploy/last-failed-deploy.log').stat().st_mode & 0o777, 0o600)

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

    def test_a_missing_asset_cache_is_copied_fresh_from_the_image(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertEqual((self.root / '.deploy/assets/r2/synthetic.js').read_text(), 'r2')
        self.assertEqual(sorted(p.name for p in (self.root / '.deploy/assets').glob('.extract.*')), [])

    def test_a_cache_that_differs_from_the_image_is_refused_before_traffic_moves(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        cached = self.root / '.deploy/assets/r2'
        cached.mkdir(parents=True)
        (cached / 'synthetic.js').write_text('left by another build')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('The cached assets in .deploy/assets/r2 differ from image ' + R2, result.stderr)
        self.assertIn('Nothing was switched', result.stderr)
        self.assertEqual((cached / 'synthetic.js').read_text(), 'left by another build')
        self.assertEqual(sorted(p.name for p in (self.root / '.deploy/assets').glob('.extract.*')), [])
        self.assertEqual(self.web_images(), [R1])
        self.assertFalse(self.ran(lambda a: a[-2:] == ['-s', 'reload']))
        # Nothing was routed to a new container: the default file the first deploy wrote still names the web service.
        self.assertEqual((self.root / '.deploy/routing/web.conf').read_text(), 'server web:5000;\n')
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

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

    def test_a_rollback_starts_its_own_nginx_first_when_the_failed_release_left_none_serving(self):
        self.live(R1)
        broken = 'bmh-production-nginx:broken'
        self.state['registry'][R2] = image('r2')
        self.state['images'][broken] = image('broken-proxy', labels=[])
        self.state['exits'] = [broken]
        self.env['BMH_NGINX_IMAGE'] = broken
        failed = self.deploy(R2)
        self.assertNotEqual(failed.returncode, 0)
        # A serving Nginx is left alone until the new release has the traffic.
        self.assertNotIn('Starting Nginx, which is not serving', failed.stdout)
        self.assertEqual((self.running('nginx'), self.web_images()), ([], [R2]))
        self.assertTrue((self.root / '.deploy/new-release-live').exists())

        self.log.unlink()
        self.env['BMH_NGINX_IMAGE'] = NGINX
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertLess(self.compose_index('up', '-d', '--no-deps', 'nginx', without=('phpmyadmin',)), self.index(lambda a: '--scale' in a))
        self.assertEqual([c['image'] for c in self.running('nginx')], [NGINX])
        self.assertEqual((self.web_images(), self.running('scheduler')[0]['image']), ([R1], R1))
        self.assertIn(f"server {self.running('web')[0]['id']}:5000 resolve;", self.state['nginx_route'])
        self.assertEqual(self.running('db')[0]['id'], 'db-old')
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

        # When this Nginx cannot start either, the deploy stops before the application is touched.
        self.log.unlink()
        self.env['BMH_NGINX_IMAGE'] = broken
        self.state['images'][broken] = image('broken-proxy', labels=[])
        self.running('nginx')[0]['running'] = False
        web = self.running('web')
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Starting Nginx, which is not serving', result.stdout)
        self.assertFalse(self.ran(lambda a: '--scale' in a))
        self.assertEqual(self.running('web'), web)

    def test_old_nginx_images_are_removed_and_the_current_previous_used_and_unrelated_ones_stay(self):
        # Both forms of reference: the digest CD deploys and a tag, in a registry with a port.
        for repository, separator in (('ghcr.io/bmh/app-nginx', '@sha256:'), ('registry.test:5000/app-nginx', ':')):
            with self.subTest(repository=repository):
                self.live(R1)
                older, older2, in_use, previous, current = (repository + separator + c * 64 for c in 'abcde')
                unrelated = ['nginx:1.30-alpine', 'mysql:8.0', repository + '-other' + separator + 'f' * 64, 'ghcr.io/other/app-nginx' + separator + 'f' * 64]
                # As on a server: the images are not labelled, and several releases have accumulated.
                self.state['images'] = {R1: image('r1'), R2: image('r2'), 'ghcr.io/bmh/app:r0': image('r0'),
                                        **{ref: image(ref, labels=[]) for ref in [older, older2, in_use, previous, current, *unrelated]}}
                self.running('nginx')[0]['image'] = previous
                self.state['containers'].append({'id': 'other', 'service': 'other', 'image': in_use, 'running': True})
                self.env['BMH_NGINX_IMAGE'] = current
                result = self.deploy(R2)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.running('nginx')[0]['image'], current)
                self.assertEqual(set(self.state['images']), {R1, R2, in_use, previous, current, *unrelated})

    def test_third_party_version_bumps_reach_the_running_server(self):
        self.live(R2)
        self.write_versions(PHPMYADMIN_VERSION='5.3')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.running('phpmyadmin')[0]['image'], 'phpmyadmin:5.3')
        # Certbot is a one-shot service (scripts/renew-certificate.sh), never started or replaced by a deploy.
        self.assertEqual(self.running('certbot'), [])
        self.assertEqual(self.running('web')[0]['id'], 'web-old')
        self.assertEqual(self.running('db')[0]['id'], 'db-old')


class TestSchema(DeployHarness):
    def test_safe_migration_backs_up_then_migrates_while_the_old_release_serves(self):
        (self.root / '.deploy/environment').write_text('BMH_ENVIRONMENT=staging\nBMH_BACKUP_BUCKET=synthetic-bucket\n')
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
        # The backup gets the database container and the host settings; the risky flag is only for --maintenance.
        backup = next(a for a in self.calls() if a[:1] == ['backup'])
        self.assertEqual(backup, ['backup', 'pre-migration', 'db-old', 'staging', 'synthetic-bucket'])
        self.assertFalse(self.ran(lambda a: '--allow-risky' in a))

    def test_a_migration_is_refused_when_the_one_off_containers_cannot_be_listed(self):
        (self.root / '.deploy/environment').write_text('BMH_ENVIRONMENT=staging\nBMH_BACKUP_BUCKET=synthetic-bucket\n')
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.env['BMH_FAIL'] = 'label=com.docker.compose.oneoff=True'
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('a running migration cannot be ruled out. Nothing was migrated.', result.stderr)
        # The refusal comes from the failed listing itself (asked, and failed), not from an earlier error.
        self.assertTrue(self.ran(lambda a: 'label=com.docker.compose.oneoff=True' in a))
        self.assertNotIn('bad substitution', result.stderr)
        self.assertFalse(self.ran(lambda a: 'app.database' in a and '--check' not in a))
        self.assertEqual(self.state['schema'], 1)
        self.assertEqual(self.web_images(), [R1])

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
        self.assertFalse(self.ran(lambda a: 'app.database' in a and '--check' not in a))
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
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or ('app.database' in a and '--check' not in a)))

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
        self.env['BMH_FAIL'] = '--defaults-extra-file=/run/secrets/mysql_root_cnf'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('MySQL root password in .deploy/secrets does not open the running database', result.stderr)
        self.assertEqual(self.web_images(), [R1])
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup'] or compose_command(a)[:1] in (['stop'], ['up'])))

    def test_failed_backup_stops_before_migrating(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.env['BMH_FAIL_BACKUP'] = '1'
        self.assertNotEqual(self.deploy(R2).returncode, 0)
        self.assertFalse(self.ran(lambda a: 'app.database' in a and '--check' not in a))
        self.assertEqual(self.web_images(), [R1])

    def test_failed_migration_leaves_the_old_web_serving_and_restarts_nothing(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.state['fail_migration'] = True
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 21)
        self.assertIn('Migration failed', result.stderr)
        self.assertIn('The old web container keeps serving', result.stderr)
        self.assertIn('scheduler is still stopped', result.stderr)
        self.assertIn('BMH_APP_IMAGE=' + R2 + ' scripts/compose.sh run --rm --no-deps -T web flask', result.stderr)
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


class TestReleaseFolders(DeployHarness):
    """The installed layout: ROOT/releases/<commit> folders, the shared state in ROOT, and `current` pointing at the active release."""

    def install(self, name, age):
        folder = self.root / 'releases' / name
        shutil.copytree(self.root / 'scripts', folder / 'scripts')
        for file in ('docker-compose.prod.yml', 'versions.env'):
            shutil.copy(self.root / file, folder / file)
        os.utime(folder, (age, age))
        return folder

    def test_the_database_accounts_script_is_given_the_shared_secrets_folder_not_the_one_in_the_release(self):
        # The script's own default is the folder above it, which in this layout is the release; Configure writes the secrets to the shared state.
        old, new = '1' * 40, '2' * 40
        self.install(old, 1000)
        folder = self.install(new, 5000)
        (self.root / 'current').symlink_to('releases/' + old)
        self.state['registry'][R1] = image('r1')
        result = self.deploy(R1, script=folder / 'scripts/deploy.sh')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        accounts = [a for a in self.calls() if a[:1] == ['database-accounts']]
        # A deploy checks the account more than once (before the backup and after the data services restart); every call gets the shared folder.
        self.assertTrue(accounts)
        self.assertEqual({a[2] for a in accounts}, {str(self.root / '.deploy/secrets')})
        self.assertNotIn(str(folder / '.deploy/secrets'), {a[2] for a in accounts})

    def test_a_successful_deploy_switches_current_to_its_release_remembers_the_previous_one_and_keeps_the_newest_few(self):
        old, new = '1' * 40, '2' * 40
        self.install(old, 1000)
        folder = self.install(new, 5000)
        (self.root / 'current').symlink_to('releases/' + old)
        for index in range(6):
            self.install(f'{index:040d}', 100 + index)
        (self.root / 'releases/.prepare-left-behind').mkdir()
        os.utime(self.root / 'releases/.prepare-left-behind', (1000, 1000))
        self.state['registry'][R1] = image('r1')
        result = self.deploy(R1, script=folder / 'scripts/deploy.sh')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(os.readlink(self.root / 'current'), 'releases/' + new)
        self.assertEqual((self.root / '.deploy/previous-release').read_text(), old + '\n')
        kept = sorted(p.name for p in (self.root / 'releases').iterdir())
        # The active and the previous release survive however old they are; of the rest only the newest are kept, and an old preparation folder goes.
        self.assertIn(old, kept)
        self.assertIn(new, kept)
        self.assertNotIn('.prepare-left-behind', kept)
        self.assertLessEqual(len(kept), 5)
        self.assertNotIn(f'{0:040d}', kept)

    def test_a_settings_only_redeploy_keeps_the_images_of_the_previous_release_and_a_bad_record_removes_none(self):
        older, old, new = '0' * 40, '1' * 40, '2' * 40
        self.install(old, 1000)
        folder = self.install(new, 5000)
        (self.root / 'current').symlink_to('releases/' + new)
        nginx = lambda revision: 'ghcr.io/bmh/app-nginx@sha256:' + revision + '0' * 24
        app = {older: 'ghcr.io/bmh/app:r0', old: R1, new: R2}
        self.env['BMH_NGINX_IMAGE'] = nginx(new)
        everything = {NGINX, *app.values(), *map(nginx, app)}
        for index, (record, kept) in enumerate(((None, everything), ('not a commit\n', everything), (old + '\n', everything - {app[older], nginx(older)}))):
            with self.subTest(record=record):
                self.live(R2)
                self.running('nginx')[0]['image'] = nginx(new)
                self.state['images'] = {NGINX: image('proxy', labels=[])}
                for revision, ref in app.items():
                    self.state['images'][ref] = image(ref.rsplit(':', 1)[1], revision=revision)
                    self.state['images'][nginx(revision)] = image('nginx-' + revision, labels=[], revision=revision)
                (self.root / '.deploy/previous-release').unlink(missing_ok=True)
                if record:
                    (self.root / '.deploy/previous-release').write_text(record)
                self.env['BMH_FAKE_CONFIG_WEB'] = f'new-settings-{index}'
                result = self.deploy(R2, script=folder / 'scripts/deploy.sh')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('web: the configuration changed (same image).', result.stdout)
                self.assertEqual(set(self.state['images']), kept)

    def test_a_deploy_that_fails_before_traffic_moves_leaves_current_on_the_old_release(self):
        old, new = '1' * 40, '2' * 40
        self.install(old, 1000)
        folder = self.install(new, 5000)
        (self.root / 'current').symlink_to('releases/' + old)
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_PARTIAL_SCALE'] = '1'  # the new web container cannot be started beside the old one
        self.assertNotEqual(self.deploy(R2, script=folder / 'scripts/deploy.sh').returncode, 0)
        self.assertEqual(os.readlink(self.root / 'current'), 'releases/' + old)
        self.assertFalse((self.root / '.deploy/previous-release').exists())

    def test_a_deploy_that_fails_after_traffic_moved_makes_the_running_release_current_and_stays_failed(self):
        old, new = '1' * 40, '2' * 40
        self.install(old, 1000)
        folder = self.install(new, 5000)
        (self.root / 'current').symlink_to('releases/' + old)
        self.env['BMH_SMOKE_DOWN'] = '1'
        self.state['registry'][R1] = image('r1')
        self.assertNotEqual(self.deploy(R1, script=folder / 'scripts/deploy.sh').returncode, 0)
        # The new release took traffic, so it is the one running; the old one stays recorded for a rollback.
        self.assertEqual(os.readlink(self.root / 'current'), 'releases/' + new)
        self.assertEqual((self.root / '.deploy/previous-release').read_text().strip(), old)

    def test_the_compose_project_and_files_come_from_the_release_and_the_shared_folder(self):
        new = '2' * 40
        folder = self.install(new, 5000)
        self.state['registry'][R1] = image('r1')
        self.assertEqual(self.deploy(R1, script=folder / 'scripts/deploy.sh').returncode, 0)
        up = next(e for e in self.entries() if e['args'][:1] == ['compose'] and 'up' in e['args'])
        self.assertEqual(up['args'][1:3], ['--project-directory', str(self.root)])
        self.assertEqual(up['args'][3:5], ['--env-file', str(folder / 'versions.env')])


class TestFirstDeployAndGuards(DeployHarness):
    def test_first_deploy_starts_the_whole_stack_on_the_certificate_ansible_provided(self):
        self.placeholder_marker()
        self.env['BMH_FAKE_UNTRUSTED_PIN'] = PLACEHOLDER_PIN
        self.state['registry'][R1] = image('r1')
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for service in THIRD_PARTY | {'web': 0, 'scheduler': 0}:
            self.assertEqual(len(self.running(service)), 1, service)
        self.assertEqual(self.state['schema'], 1)
        self.assertFalse(self.ran(lambda a: '--scale' in a))

    def test_missing_certificate_stops_before_anything_is_touched_and_none_is_created(self):
        self.state['registry'][R1] = image('r1')
        (self.root / 'nginx/tls/bundle.pem').unlink()
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 1)
        self.assertIn('No certificate for Nginx', result.stderr)
        self.assertIn('infra/ansible/deploy.yml', result.stderr)
        self.assertFalse((self.root / 'nginx/tls/bundle.pem').exists())
        self.assertEqual(self.running('db'), [])

    def test_a_bundle_this_user_cannot_read_counts_as_present(self):
        # Certbot's container (root) writes the real bundle, mode 0600: the deploy user only tests that it exists, and Nginx (root) reads it.
        self.state['registry'][R1] = image('r1')
        (self.root / 'nginx/tls/bundle.pem').chmod(0)
        result = self.deploy(R1)
        self.assertNotIn('No certificate for Nginx', result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_deploy_does_not_start_while_another_operation_holds_the_host_lock(self):
        import fcntl
        self.state['registry'][R1] = image('r1')
        with open(self.root / 'host.lock') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.deploy(R1)
        self.assertEqual(result.returncode, 1)
        self.assertIn('holds the host lock', result.stderr)
        self.assertEqual(self.running('db'), [])

    def test_a_deploy_refuses_while_a_restore_is_unfinished_unless_it_is_the_maintenance_deploy_that_ends_it(self):
        self.state['registry'][R1] = image('r1')
        (self.root / '.deploy/restore-in-progress').touch()
        refused = self.deploy(R1)
        self.assertEqual(refused.returncode, 1)
        self.assertIn('database restore did not finish', refused.stderr)
        self.assertEqual(self.running('db'), [])
        allowed = self.deploy(R1, '--maintenance')
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        self.assertFalse((self.root / '.deploy/restore-in-progress').exists())

    def test_a_deploy_creates_the_default_routing_file_nginx_includes(self):
        self.state['registry'][R1] = image('r1')
        (self.root / '.deploy/routing').mkdir()
        self.assertEqual(self.deploy(R1).returncode, 0)
        self.assertRegex((self.root / '.deploy/routing/web.conf').read_text(), r'(?m)^server \S+:5000 resolve;$')

    def test_the_release_check_verifies_the_certificate_and_skips_it_only_for_the_placeholder_key(self):
        # Verification comes first. Only a certificate that fails it AND has exactly the key the marker names is let through unverified, pinned to that key; a
        # trusted certificate next to a stale marker never leaves verification, and any other certificate fails the release check with curl's own reason.
        cases = (('the placeholder', PLACEHOLDER_PIN, PLACEHOLDER_PIN, True),
                 ('a trusted certificate beside a stale marker', PLACEHOLDER_PIN, None, True),
                 ('an untrusted real certificate beside a stale marker', PLACEHOLDER_PIN, OTHER_PIN, False),
                 ('an untrusted certificate and no marker', None, OTHER_PIN, False),
                 ('an untrusted certificate and a marker with no key', '', PLACEHOLDER_PIN, False))
        for label, marker, served, succeeds in cases:
            with self.subTest(label):
                self.setUp()
                if marker is not None:
                    self.placeholder_marker(marker)
                if served:
                    self.env['BMH_FAKE_UNTRUSTED_PIN'] = served
                self.env['BMH_SMOKE_INSECURE'] = '1'   # inherited from somewhere: it changes nothing
                self.state['registry'][R1] = image('r1')
                result = self.deploy(R1)
                self.assertEqual(result.returncode == 0, succeeds, result.stdout + result.stderr)
                requests = self.certificate_requests()
                self.assertTrue(requests)
                for request in requests:
                    if '--insecure' in request:
                        self.assertEqual(request[request.index('--pinnedpubkey') + 1], marker, request)
                # The pinned retry is made whenever the marker names a key and verification failed; it succeeds only for the certificate with that key.
                self.assertEqual(any('--insecure' in r for r in requests), bool(served and marker))
                if not succeeds:
                    self.assertIn('Public HTTPS check failed', result.stderr)

    def test_unconfigured_server_stops_before_docker(self):
        (self.root / '.env').unlink()
        result = self.deploy(R1)
        self.assertEqual(result.returncode, 1)
        self.assertIn('Configure', result.stderr)
        self.assertEqual(self.calls(), [])

    def test_second_deploy_fails_fast_while_the_lock_is_held(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        holder = subprocess.Popen(['flock', str(self.root / 'host.lock'), 'sleep', '30'])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        deadline = time.time() + 5
        while time.time() < deadline and subprocess.run(
                ['flock', '-n', str(self.root / 'host.lock'), 'true']).returncode == 0:
            time.sleep(0.05)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('holds the host lock', result.stderr)
        self.assertEqual(self.calls(), [])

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

    def test_a_failed_lookup_or_switch_leaves_the_old_container_serving(self):
        for reload in ('1', '2'):
            with self.subTest(reload=reload):
                self.live(R1)
                self.state.pop('fail_counts', None)
                self.state['registry'][R2] = image('r2')
                self.env['BMH_FAIL_NTH'] = '-s reload:' + reload
                self.assertNotEqual(self.deploy(R2).returncode, 0)
                self.assertEqual(self.web_images(), [R1])
                servers = [line for line in self.state['nginx_route'].splitlines() if line.startswith('server ')]
                self.assertEqual(servers, ['server web-old:5000 resolve;'])

    def test_cancel_while_the_old_container_stops_keeps_the_new_one_live(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_INTERRUPT_STOP'] = '1'
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.web_images(), [R2])
        self.assertIn('web01:5000', (self.root / '.deploy/routing/web.conf').read_text())
        self.assertEqual(sum(1 for a in self.calls() if a[-2:] == ['-s', 'reload']), 2)   # the lookup and the switch; none routes back

    def test_a_failed_restart_names_the_real_previous_image(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', healthy=False)
        result = self.deploy(R2, '--maintenance')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('scripts/deploy.sh ' + R1, result.stderr)

    def test_a_failed_maintenance_migration_says_the_web_container_is_stopped(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.state['fail_migration'] = True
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

    def test_phpmyadmin_is_recreated_without_touching_nginx_which_no_longer_proxies_it(self):
        self.live(R2)
        self.write_versions(PHPMYADMIN_VERSION='5.3')
        self.assertEqual(self.deploy(R2).returncode, 0)
        self.assertTrue(self.ran(lambda a: compose_command(a)[:3] == ['up', '-d', '--no-deps'] and a[-1] == 'phpmyadmin'))
        self.assertFalse(self.ran(lambda a: a[-2:] == ['-s', 'reload']))

    def test_the_root_password_is_checked_inside_the_database_container_on_its_own_socket(self):
        self.live(R2)
        self.assertEqual(self.deploy(R2).returncode, 0)
        checks = [a for a in self.calls() if a[:1] == ['exec'] and '--defaults-extra-file=/run/secrets/mysql_root_cnf' in a]
        self.assertEqual(len(checks), 1)
        self.assertNotIn('--protocol=TCP', checks[0])
        self.assertFalse(self.ran(lambda a: '--protocol=TCP' in a and '--entrypoint' in a))

    def test_a_running_one_off_container_blocks_a_second_migration(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2)
        self.state['containers'].append({'id': 'oneoff-1', 'service': 'migration', 'image': R1, 'running': True, 'oneoff': True})
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('one-off container', result.stderr)
        self.assertFalse(self.ran(lambda a: 'app.database' in a and '--check' not in a))

    def test_a_dropped_ssh_session_does_not_stop_the_deploy(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_HANGUP_SCALE'] = '1'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.web_images(), [R2])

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
