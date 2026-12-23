"""deploy.sh: --maintenance and the MySQL and Redis changes, with their failures and recoveries."""

import shutil
import unittest

from tests.support.deploy_harness import DeployHarness, OTHER_PIN, PLACEHOLDER_PIN, R1, R2, compose_command, image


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

    def test_phpmyadmin_stops_with_the_application_in_a_maintenance_window_and_returns_only_after_the_release_serves(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2, risky=True)
        self.assertTrue(self.running('phpmyadmin'))
        self.assertEqual(self.deploy(R2, '--maintenance').returncode, 0)
        stop = self.index(lambda a: compose_command(a)[:4] == ['stop', 'web', 'scheduler', 'phpmyadmin'])
        migrate = self.migrate_index()
        back = self.index(lambda a: compose_command(a)[:3] == ['up', '-d', '--no-deps'] and a[-1] == 'phpmyadmin')
        self.assertTrue(stop < migrate < back)
        self.assertTrue(self.running('phpmyadmin'))

    def test_a_failed_maintenance_migration_leaves_phpmyadmin_stopped_with_the_application(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2', schema=2, risky=True)
        self.state['fail_migration'] = True
        self.assertNotEqual(self.deploy(R2, '--maintenance').returncode, 0)
        self.assertEqual(self.running('web'), [])
        self.assertEqual(self.running('phpmyadmin'), [])

    def test_maintenance_without_pending_migration_still_backs_up(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.assertEqual(self.deploy(R2, '--maintenance').returncode, 0)
        self.assertLess(self.backup_index(), self.compose_index('stop', 'web', 'scheduler'))
        self.assertFalse(self.ran(lambda a: 'app.database' in a and '--check' not in a))

    def test_a_database_change_is_never_read_as_unchanged_when_compose_cannot_list_the_container(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        # The first `ps -q db` reads the running container's configuration hash.
        self.env['BMH_FAIL_NTH'] = 'ps -q db:1'
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Could not read the configuration label of the db container.', result.stderr)
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup']))
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] == ['stop']))
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')
        self.assertEqual(self.web_images(), [R2])

    def test_database_image_change_backs_up_then_restarts_behind_the_maintenance_page(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('db: the image changed (mysql:8.0 to mysql:8.0.99)', result.stdout)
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
        self.assertIn('restarting the previous image and configuration (redis:7-alpine)', result.stderr)

    def test_a_mysql_that_is_still_starting_when_redis_fails_is_not_taken_for_failed(self):
        # Docker reports a crash-looping Redis as unhealthy at once, and Compose stops waiting for both.
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99', REDIS_VERSION='7.4-alpine')
        self.state['unhealthy'] = self.state['restarting'] = ['redis:7.4-alpine']
        self.state['starting'] = {'mysql:8.0.99': 2}
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('new MySQL', result.stderr)
        self.assertIn('restarting the previous image and configuration (redis:7-alpine)', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0.99')
        self.assertEqual(self.running('redis')[0]['image'], 'redis:7-alpine')

    def test_a_mysql_that_never_stops_starting_is_reported_after_the_time_limit_and_left_alone(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99', REDIS_VERSION='7.4-alpine')
        self.state['unhealthy'] = ['redis:7.4-alpine']
        self.state['starting'] = {'mysql:8.0.99': 1000}
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('did not become healthy (last state: starting)', result.stderr)
        self.assertIn('not stopped (state: running', result.stderr)
        self.assertNotIn('restarting the previous image', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0.99')
        self.assertEqual(self.running('web'), [])

    def test_a_changed_mysql_series_is_never_restored_by_the_script(self):
        for version in ('8.4.1', '8.4.1.1', '9.0.46.1'):
            with self.subTest(version=version):
                self.setUp()
                self.live(R2)
                self.write_versions(DB_VERSION=version)
                self.state['unhealthy'] = ['mysql:' + version]
                self.state['exits'] = ['mysql:' + version]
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
        for version in ('8.0.46', '8.0.46.1'):
            with self.subTest(version=version):
                self.setUp()
                self.live(R2)
                self.write_versions(DB_VERSION=version + '@sha256:' + 'a' * 64)
                self.state['unhealthy'] = [f'mysql:{version}@sha256:' + 'a' * 64]
                self.state['exits'] = list(self.state['unhealthy'])
                result = self.deploy(R2)
                self.assertEqual(result.returncode, 1)
                self.assertIn('restarting the previous image and configuration (mysql:8.0)', result.stderr)
                self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')

    def test_an_image_form_whose_series_is_unknown_is_never_restored(self):
        for tag in ('latest', '8', '8.0.46.1.1', '8.0.46.1-oracle'):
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
        self.assertIn('restarting the previous image and configuration (mysql:8.0, redis:7-alpine)', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')

    def test_unhealthy_database_that_has_exited_restarts_the_previous_image_and_the_old_app(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        self.state['unhealthy'] = ['mysql:8.0.99']
        self.state['exits'] = ['mysql:8.0.99']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('restarting the previous image and configuration (mysql:8.0', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        self.assertEqual([c['id'] for c in self.running('scheduler')], ['scheduler-old'])
        # The old web is checked and nginx reloaded, because its address may have changed: the reload that routes back comes after the start (the one before it
        # closed the site at the beginning).
        reloads = [i for i, a in enumerate(self.calls()) if a[-2:] == ['-s', 'reload']]
        self.assertLess(self.index(lambda a: a[:1] == ['start']), reloads[-1])
        self.assertGreater(len(reloads), 1)
        # The routing file names the restarted old web again (it said maintenance since the site was closed), so what is written is what runs.
        self.assertNotIn('127.0.0.1:5000', (self.root / '.deploy/routing/web.conf').read_text())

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

    def test_a_data_service_that_updated_and_one_that_failed_do_not_get_the_old_application_back(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99', REDIS_VERSION='7.4-alpine')
        self.state['unhealthy'] = ['redis:7.4-alpine']
        self.state['exits'] = ['redis:7.4-alpine']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertIn('restarting the previous image and configuration (redis:7-alpine)', result.stderr)
        self.assertIn('MySQL was updated and is healthy, while the other data service failed and was put back', result.stderr)
        self.assertIn('NOT restarted against this mixture', result.stderr)
        # MySQL keeps the new image, Redis went back, and the old application stays stopped behind the maintenance route that is loaded in Nginx.
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0.99')
        self.assertEqual(self.running('redis')[0]['image'], 'redis:7-alpine')
        self.assertEqual(self.running('web'), [])
        self.assertEqual(self.running('scheduler'), [])
        self.assertFalse(self.ran(lambda a: a[:1] == ['start']))
        self.assertEqual((self.root / '.deploy/routing/web.conf').read_text(), 'server 127.0.0.1:5000;\n')
        self.assertIn('127.0.0.1:5000', self.state['nginx_route'])


class TestFailingNewDatabase(DeployHarness):
    """A new build of the same MySQL version that does not become healthy: Docker keeps restarting it, so deploy.sh turns that off and sees how it ends."""

    NEW = 'mysql:8.0@sha256:' + 'a' * 64

    def failing(self, *, crashes=False, recovers=False):
        self.live(R2)
        self.write_versions(DB_VERSION=self.NEW.split(':', 1)[1])
        self.state['unhealthy'] = [self.NEW]
        if crashes:
            self.state['restarting'] = self.state['crashes'] = [self.NEW]
        if recovers:
            self.state['recovers'] = [self.NEW]

    def updates(self):
        return [a[1] for a in self.calls() if a[:1] == ['update']]

    def new_container_is_left(self, result):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn('restarting the previous image', result.stderr)
        self.assertEqual([c['image'] for c in self.running('db')], [self.NEW])
        self.assertEqual(self.running('web'), [])

    def test_a_crash_looping_one_ends_and_the_previous_one_is_restored(self):
        self.failing(crashes=True)
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('restarting the previous image and configuration (mysql:8.0', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0')
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        # The failed container was replaced: nothing is done to it afterwards.
        self.assertEqual(self.updates(), ['--restart=no'])

    def test_a_crash_looping_build_of_a_four_part_version_is_restored_too(self):
        self.failing()
        old, new = ('mysql:8.0.46.1@sha256:' + digest * 64 for digest in 'ba')
        next(c for c in self.state['containers'] if c['service'] == 'db')['image'] = old
        self.write_versions(DB_VERSION=new.split(':', 1)[1])
        self.state['unhealthy'] = self.state['restarting'] = self.state['crashes'] = [new]
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f'restarting the previous image and configuration ({old})', result.stderr)
        self.assertEqual(self.running('db')[0]['image'], old)
        self.assertEqual([c['id'] for c in self.running('web')], ['web-old'])
        self.assertEqual(self.updates(), ['--restart=no'])

    def test_one_that_becomes_healthy_is_kept(self):
        self.failing(recovers=True)
        result = self.deploy(R2)
        self.new_container_is_left(result)
        self.assertIn('became healthy after all', result.stderr)
        self.assertEqual(self.updates(), ['--restart=no', '--restart=unless-stopped'])

    def test_one_that_keeps_running_is_left_alone(self):
        self.failing()
        result = self.deploy(R2)
        self.new_container_is_left(result)
        self.assertIn('not stopped (state: running', result.stderr)
        self.assertEqual(self.updates(), ['--restart=no', '--restart=unless-stopped'])
        self.assertFalse(self.ran(lambda a: a[:1] in (['stop'], ['rm'])))

    def test_a_docker_failure_replaces_nothing(self):
        for failing, message in (('.HostConfig', 'Could not read the restart policy'), ('--restart=no', 'Could not turn off the restart'),
                                 ('{{.State.Status}} {{if', 'Could not read the state'), ('{{range .Mounts}}{{.Type}}', 'Could not read what')):
            with self.subTest(message):
                self.log.unlink(missing_ok=True)
                self.failing(crashes=failing == '{{.State.Status}} {{if')
                self.env['BMH_FAIL'] = failing
                result = self.deploy(R2)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn('restarting the previous image', result.stderr)
                self.assertEqual(self.running('web'), [])

    def test_a_policy_that_cannot_be_put_back_is_reported(self):
        self.failing()
        self.env['BMH_FAIL'] = '--restart=unless-stopped'
        result = self.deploy(R2)
        self.new_container_is_left(result)
        self.assertIn('could not be put back', result.stderr)

    def test_missing_recovery_resources_leave_the_failed_container_untouched(self):
        secrets = self.root / '.deploy/secrets'
        secrets.mkdir()
        (secrets / ('mysql-app.cnf.r' + 'c' * 16)).write_text('x')
        for name, mounts, missing in (('image', [], ['mysql:8.0']), ('volume', ['volume data'], ['data']),
                                      ('file', [f'bind {secrets}/absent'], []),
                                      ('file of another revision', [f'bind {secrets}/mysql-app.cnf.r' + 'c' * 16], [])):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                self.failing(crashes=True)
                next(c for c in self.state['containers'] if c['service'] == 'db')['typed_mounts'] = mounts
                self.state['missing'] = missing
                # The new container replaces the old one, so what the old one mounted is read before.
                result = self.deploy(R2)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn('restarting the previous image', result.stderr)
                self.assertEqual(self.updates(), [])
                self.assertEqual(self.running('web'), [])

    def test_an_interrupted_deploy_puts_the_restart_policy_back(self):
        self.failing()
        self.env['BMH_INTERRUPT_UPDATE'] = '1'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 143, result.stdout + result.stderr)
        self.assertEqual(self.updates(), ['--restart=no', '--restart=unless-stopped'])
        self.assertEqual(self.running('db')[0]['policy'], 'unless-stopped')


class TestCredentialLifecycle(DeployHarness):
    """Configuration revisions: what a rotated secret does to a deploy, and what a failed or interrupted one leaves."""

    def rotated(self, *, running='aaaa', planned='bbbb'):
        """A host whose data containers were created with revision `running`, and Configure has since written `planned`."""
        self.live(R2)
        for c in self.state['containers']:
            if c['service'] in ('db', 'redis'):
                c['revision'] = running
                c['hash'] = f"{c['image']}#" + (f'@{running}' if running else '')
        with (self.root / '.env').open('a') as env:
            env.write(f'DB_CONFIG_REVISION={planned}\nREDIS_CONFIG_REVISION={planned}\n')

    def accounts(self):
        return [a[1] for a in self.calls() if a[:1] == ['database-accounts']]

    def secret_files(self, *names):
        folder = self.root / '.deploy/secrets'
        folder.mkdir(exist_ok=True)
        for name in names:
            (folder / name).write_text('x')
        return folder

    def test_passwords_are_added_before_the_recreation_and_old_ones_discarded_only_after_the_release_serves(self):
        self.rotated()
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.accounts(), ['prepare', 'prepare', 'finish'])
        recreate = self.index(lambda a: compose_command(a)[:3] == ['up', '-d', '--wait'] and 'db' in a)
        finish = self.index(lambda a: a[:2] == ['database-accounts', 'finish'])
        self.assertLess(self.index(lambda a: a[:2] == ['database-accounts', 'prepare']), recreate)
        self.assertLess(max(i for i, a in enumerate(self.calls()) if a[:1] == ['host-curl']), finish)
        self.assertEqual([self.running(s)[0]['revision'] for s in ('db', 'redis')], ['bbbb', 'bbbb'])

    def test_a_deferred_rotation_changes_no_account(self):
        self.rotated()
        self.env['BMH_ALLOW_DOWNTIME'] = '0'
        self.assertEqual(self.deploy(R2).returncode, 75)
        self.assertEqual(self.accounts(), [])
        self.assertEqual(self.running('db')[0]['revision'], 'aaaa')

    def test_a_failed_recreation_restores_the_previous_revision(self):
        self.rotated()
        # The new revision's definition fails: an exited container, and the image unchanged.
        self.write_versions(DB_VERSION='8.0.99')
        self.state['unhealthy'] = ['mysql:8.0.99']
        self.state['exits'] = ['mysql:8.0.99']
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.running('db')[0]['image'], self.running('db')[0]['revision']), ('mysql:8.0', 'aaaa'))
        self.assertNotIn('finish', self.accounts())

    def test_the_first_rollout_restores_with_the_active_releases_definition(self):
        self.live(R2)
        active = self.root / 'releases' / ('1' * 40)
        active.mkdir(parents=True)
        shutil.copy(self.root / 'versions.env', active / 'versions.env')
        (active / 'docker-compose.prod.yml').write_text('# fake-definition: before\nservices: {}\n')
        (self.root / 'current').symlink_to(active)
        for c in self.state['containers']:
            if c['service'] in ('db', 'redis'):
                c['hash'] = f"{c['image']}#+before"
        self.write_versions(REDIS_VERSION='7.4-alpine')
        self.state['unhealthy'] = ['redis:7.4-alpine']
        self.state['exits'] = ['redis:7.4-alpine']
        result = self.deploy(R2)
        self.assertIn('restarting the previous image and configuration', result.stderr)
        self.assertEqual(self.running('redis')[0]['hash'], 'redis:7-alpine#+before')

    def test_a_failure_to_discard_old_passwords_fails_the_run_but_keeps_the_release_serving(self):
        self.rotated()
        self.env['BMH_FAIL_ACCOUNTS'] = 'finish'
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.web_images(), [R2])
        self.assertTrue(self.running('scheduler'))
        self.assertNotIn('127.0.0.1:5000', self.state['nginx_route'] or '')
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

    def test_only_revision_files_nothing_uses_are_removed(self):
        current, mounted, unused = 'r' + 'b' * 16, 'r' + 'c' * 16, 'r' + 'd' * 16
        self.rotated(planned=current)
        folder = self.secret_files('db-password', f'db-password.{current}', f'db-password.{mounted}', f'db-password.{unused}')
        next(c for c in self.state['containers'] if c['service'] == 'phpmyadmin')['mounts'] = [str(folder / f'db-password.{mounted}')]
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['db-password', f'db-password.{current}', f'db-password.{mounted}'])


class TestClosingTheSite(DeployHarness):
    """The maintenance path closes the site for real before it stops or starts anything, and reopens it only after a request shows the new release.

    The fake Docker has no DNS or container addresses: what these tests pin is the order of the steps, the persisted routing file, the markers and what
    Nginx has loaded (state['nginx_route']). The real Nginx, Docker DNS and HTTP behaviour is the deployment rehearsal's (tests/integration/infrastructure).
    """
    MAINTENANCE_ROUTE = 'server 127.0.0.1:5000;\n'

    def reloads(self):
        return [i for i, a in enumerate(self.calls()) if a[-3:] == ['nginx', '-s', 'reload']]

    def probes(self, *, failing=False):
        return [i for i, a in enumerate(self.calls()) if a[:1] == ['host-curl'] and ('--fail' in a) == failing]

    def assert_closed_and_consistent(self, result):
        """What a failed attempt to reopen the site leaves: closed, written down as closed, loaded as closed, the candidate gone."""
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / '.deploy/routing/web.conf').read_text(), self.MAINTENANCE_ROUTE)
        self.assertIn('127.0.0.1:5000', self.state['nginx_route'])
        self.assertFalse((self.root / '.deploy/new-release-live').exists())
        self.assertEqual(self.running('web'), [])
        self.assertEqual([c['id'] for c in self.state['containers'] if c['service'] == 'web' and c['id'] != 'web-old'], [])
        self.assertEqual(self.running('scheduler'), [])

    def test_when_compose_cannot_say_whether_nginx_runs_at_the_switch_the_release_is_not_marked_live_and_the_site_closes_again(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        # The first such query closes the site (it succeeds); the second is at the switch.
        self.env['BMH_FAIL_NTH'] = '--status running nginx:2'
        result = self.deploy(R2, '--maintenance')
        self.assert_closed_and_consistent(result)
        self.assertIn('Could not tell whether Nginx is running', result.stderr)
        self.assertIn('on the maintenance page again (a request confirmed it)', result.stderr)

    def test_the_proof_verifies_the_certificate_and_skips_it_only_for_the_placeholder_key(self):
        # Verification is the default and an environment variable cannot turn it off. Only a certificate that fails it and has exactly the key the marker names is let
        # through unverified, pinned to that key (the marker is removed by renew-certificate.sh once a trusted certificate was served, but may outlive it).
        # Any other certificate stops the deploy before the application does, with curl's reason.
        cases = (('the placeholder', PLACEHOLDER_PIN, PLACEHOLDER_PIN, True),
                 ('a trusted certificate beside a stale marker', PLACEHOLDER_PIN, None, True),
                 ('an untrusted real certificate beside a stale marker', PLACEHOLDER_PIN, OTHER_PIN, False),
                 ('an untrusted certificate and no marker', None, OTHER_PIN, False))
        for label, marker, served, succeeds in cases:
            with self.subTest(label):
                self.setUp()
                self.live(R1)
                self.state['registry'][R2] = image('r2')
                if marker:
                    self.placeholder_marker(marker)
                if served:
                    self.env['BMH_FAKE_UNTRUSTED_PIN'] = served
                self.env['BMH_SMOKE_INSECURE'] = '1'   # inherited from somewhere: it changes nothing
                result = self.deploy(R2, '--maintenance')
                self.assertEqual(result.returncode == 0, succeeds, result.stdout + result.stderr)
                requests = self.certificate_requests()
                self.assertTrue(requests)
                for request in requests:
                    self.assertIn('--resolve', request)
                    if '--insecure' in request:
                        self.assertEqual(request[request.index('--pinnedpubkey') + 1], marker, request)
                # The pinned retry is made whenever the marker names a key and verification failed; it succeeds only for the certificate with that key.
                self.assertEqual(any('--insecure' in r for r in requests), bool(served and marker))
                if not succeeds:
                    self.assertIn('Nothing was stopped', result.stderr)
                    self.assertIn('curl: (', result.stderr)   # curl's own reason is shown

    def test_the_maintenance_route_is_loaded_and_proven_before_anything_stops_and_traffic_moves_only_after_a_proof(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        result = self.deploy(R2, '--maintenance')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertGreaterEqual(len(self.reloads()), 2, 'one reload closes the site before anything stops, another switches the new release in')
        self.assertGreaterEqual(len(self.probes()), 1, 'a request must show the maintenance page before anything stops')
        first_reload, switch_reload = self.reloads()[:2]
        closed_proof = self.probes()[0]
        stop = self.compose_index('stop', 'web', 'scheduler')
        start = self.index(lambda a: '--force-recreate' in a and a[-1] == 'web')
        # Close (reload, then a request that must show the maintenance page), stop, start the candidate, switch (reload), then a request that must show the release.
        self.assertGreaterEqual(len(self.probes(failing=True)), 1)
        self.assertTrue(first_reload < closed_proof < stop < start < switch_reload < self.probes(failing=True)[0])
        self.assertIn('web01', (self.root / '.deploy/routing/web.conf').read_text())
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

    def test_a_failure_before_the_site_is_closed_puts_the_previous_routing_back_and_stops_nothing(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        (self.root / '.deploy/routing').mkdir()
        (self.root / '.deploy/routing/web.conf').write_text('server web-old:5000;\n')
        self.env['BMH_FAIL_NTH'] = 'nginx -t:1'
        result = self.deploy(R2, '--maintenance')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Nginx could not be switched to the maintenance page', result.stderr)
        self.assertIn('The previous routing was put back and loaded; nothing was stopped.', result.stderr)
        self.assertEqual((self.root / '.deploy/routing/web.conf').read_text(), 'server web-old:5000;\n')
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] == ['stop']))
        self.assertEqual(self.web_images(), [R1])
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

    def test_when_compose_cannot_say_whether_nginx_runs_the_site_is_not_taken_for_closed_and_nothing_stops(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        (self.root / '.deploy/routing').mkdir()
        (self.root / '.deploy/routing/web.conf').write_text('server web-old:5000;\n')
        self.env['BMH_FAIL'] = '--status running nginx'
        result = self.deploy(R2, '--maintenance')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Nginx could not be switched to the maintenance page', result.stderr)
        # Putting the route back cannot confirm Nginx loaded it either: the warning says what is then unknown.
        self.assertIn('the previous routing could not be put back and loaded', result.stderr)
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] == ['stop']))
        self.assertEqual(self.web_images(), [R1])
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

    def test_a_reload_that_fails_when_the_new_release_is_switched_in_closes_the_site_again(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_FAIL_NTH'] = '-s reload:2'
        result = self.deploy(R2, '--maintenance')
        self.assert_closed_and_consistent(result)
        self.assertIn('Nginx did not serve the new release', result.stderr)
        self.assertIn('on the maintenance page again (a request confirmed it)', result.stderr)
        # The last thing done is the proof that the maintenance page is what Nginx serves.
        self.assertLess(self.reloads()[-1], self.probes()[-1])

    def test_a_good_reload_followed_by_a_failed_public_check_closes_the_site_again(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env.update(BMH_RELEASE_NOT_SERVED='1', BMH_SMOKE_ATTEMPTS='2')
        result = self.deploy(R2, '--maintenance')
        self.assert_closed_and_consistent(result)
        self.assertEqual(len(self.reloads()), 3)  # close, switch (accepted), close again
        self.assertLess(self.reloads()[-1], self.probes()[-1])
        self.assertIn('on the maintenance page again (a request confirmed it)', result.stderr)

    def test_when_the_maintenance_page_cannot_be_loaded_again_the_failure_says_protection_is_unverified(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env.update(BMH_RELEASE_NOT_SERVED='1', BMH_SMOKE_ATTEMPTS='2', BMH_FAIL_NTH='-s reload:3')
        result = self.deploy(R2, '--maintenance')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('MAINTENANCE PROTECTION COULD NOT BE VERIFIED', result.stderr)
        # What is written down is still the maintenance route, and the candidate is gone: it cannot serve even though the last reload did not happen.
        self.assertEqual((self.root / '.deploy/routing/web.conf').read_text(), self.MAINTENANCE_ROUTE)
        self.assertEqual(self.running('web'), [])
        self.assertFalse((self.root / '.deploy/new-release-live').exists())

    def test_a_manual_maintenance_deploy_that_fails_after_the_switch_closes_the_site_again(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_FAIL_NTH'] = 'up -d --no-deps nginx phpmyadmin:1'
        result = self.deploy(R2, '--maintenance')
        self.assert_closed_and_consistent(result)
        self.assertIn('on the maintenance page again (a request confirmed it)', result.stderr)

    def test_an_automatic_maintenance_deploy_that_fails_after_the_switch_stays_live_and_marked_for_cd(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        self.env['BMH_FAIL_NTH'] = 'up -d --no-deps nginx phpmyadmin:1'
        result = self.deploy(R2)
        self.assertNotEqual(result.returncode, 0)
        # CD decides what to do with it: the marker says the release took traffic, and it keeps running behind the routing that names it.
        self.assertTrue((self.root / '.deploy/new-release-live').exists())
        self.assertEqual(self.web_images(), [R2])
        self.assertNotIn('127.0.0.1:5000', (self.root / '.deploy/routing/web.conf').read_text())
        self.assertNotIn('maintenance page again', result.stderr)


if __name__ == '__main__':
    unittest.main()
