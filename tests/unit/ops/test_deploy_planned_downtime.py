"""deploy.sh: a release that needs planned downtime is deferred, with nothing stopped, unless downtime is allowed (BMH_ALLOW_DOWNTIME)."""

import json
import unittest

from tests.support.deploy_harness import DeployHarness, R1, R2, compose_command, image

DEFERRED = 75


class TestPlannedDowntime(DeployHarness):
    def requirement(self, result):
        lines = [line for line in result.stdout.splitlines() if line.startswith('BMH-MAINTENANCE: ')]
        self.assertEqual(len(lines), 1, result.stdout)
        return json.loads(lines[0].removeprefix('BMH-MAINTENANCE: '))

    def assert_nothing_stopped_or_replaced(self, result):
        self.assertFalse(self.ran(lambda a: compose_command(a)[:1] == ['stop']), result.stdout)
        self.assertFalse(self.ran(lambda a: a[:1] == ['backup']))
        self.assertFalse(self.ran(lambda a: 'app.database' in a and '--check' not in a))
        self.assertEqual([c['id'] for c in self.state['containers'] if c['running']],
                         ['db-old', 'redis-old', 'web-old', 'scheduler-old', 'nginx-old', 'phpmyadmin-old'])
        self.assertFalse((self.root / '.deploy/new-release-live').exists())
        self.assertNotIn('Deployment FAILED', result.stderr)

    def test_a_database_change_is_deferred_before_anything_is_stopped_and_says_what_it_needs(self):
        self.live(R2)
        self.write_versions(DB_VERSION='8.0.99')
        self.env['BMH_ALLOW_DOWNTIME'] = '0'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, DEFERRED, result.stdout + result.stderr)
        self.assert_nothing_stopped_or_replaced(result)
        self.assertEqual(self.requirement(result), {
            'release': 'r2', 'reason': 'the MySQL container changes (image or settings)', 'services': 'web, scheduler, phpMyAdmin, MySQL',
            'downtime': 'about 2-5 minutes', 'maintenance_page': 'yes: visitors see the maintenance page', 'backup': 'taken automatically before MySQL changes'})

    def test_a_redis_change_is_deferred_and_needs_no_backup(self):
        self.live(R2)
        self.write_versions(REDIS_VERSION='7.4-alpine')
        self.env['BMH_ALLOW_DOWNTIME'] = '0'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, DEFERRED, result.stdout + result.stderr)
        self.assert_nothing_stopped_or_replaced(result)
        requirement = self.requirement(result)
        self.assertEqual(requirement['services'], 'web, scheduler, phpMyAdmin, Redis')
        self.assertEqual(requirement['downtime'], 'about 1-2 minutes')
        self.assertEqual(requirement['backup'], 'not needed: MySQL does not change')

    def test_a_deferral_says_when_nginx_cannot_show_the_maintenance_page(self):
        self.live(R2)
        self.running('nginx')[0]['running'] = False
        self.env['BMH_FAKE_CONFIG_DB'] = '--innodb-buffer-pool-size=512M'
        self.env['BMH_ALLOW_DOWNTIME'] = '0'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, DEFERRED, result.stdout + result.stderr)
        self.assertEqual(self.requirement(result)['maintenance_page'], 'no: Nginx is not serving')

    def test_allowed_or_unset_downtime_carries_out_the_maintenance(self):
        for allow in ('1', None):
            with self.subTest(allow=allow):
                self.setUp()
                self.live(R2)
                self.write_versions(DB_VERSION='8.0.99')
                if allow is not None:
                    self.env['BMH_ALLOW_DOWNTIME'] = allow
                result = self.deploy(R2)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn('BMH-MAINTENANCE', result.stdout)
                self.assertEqual(self.running('db')[0]['image'], 'mysql:8.0.99')

    def test_a_release_without_downtime_and_the_recovery_of_a_stopped_application_are_never_deferred(self):
        self.live(R1)
        self.state['registry'][R2] = image('r2')
        self.env['BMH_ALLOW_DOWNTIME'] = '0'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.web_images(), [R2])
        # An outage: the application is not running and MySQL and Redis do not change, so the deploy only brings it back.
        self.setUp()
        self.live(R2)
        for service in ('web', 'scheduler', 'nginx', 'phpmyadmin'):
            self.running(service)[0]['running'] = False
        self.env['BMH_ALLOW_DOWNTIME'] = '0'
        result = self.deploy(R2)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('BMH-MAINTENANCE', result.stdout)
        self.assertEqual(self.web_images(), [R2])


if __name__ == '__main__':
    unittest.main()
