"""deploy.sh: --maintenance and the MySQL and Redis changes, with their failures and recoveries."""

import unittest

from tests.support.deploy_harness import DeployHarness, R1, R2, compose_command, image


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


if __name__ == '__main__':
    unittest.main()
