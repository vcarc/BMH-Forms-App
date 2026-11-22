"""deploy.sh: the rolling release, the schema checks, the first deploy, the guards and the rollbacks."""

import json
import os
import subprocess
import time
import unittest

from tests.support.deploy_harness import DeployHarness, NGINX, R1, R2, THIRD_PARTY, compose_command, image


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
        # Compose is told the image by variable and the environment files by option.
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
        self.assertFalse((self.root / '.deploy/routing/web.conf').exists())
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
        self.assertIn('The old web container keeps serving', result.stderr)
        self.assertIn('scheduler is still stopped', result.stderr)
        self.assertIn('COMPOSE_FILE=docker-compose.prod.yml BMH_APP_IMAGE=' + R2, result.stderr)
        self.assertIn('--env-file versions.env --env-file .env run --rm --no-deps -T web flask', result.stderr)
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
