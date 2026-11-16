"""Keep runtime declarations and shared dependency locks consistent."""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestRuntimeDependencies(unittest.TestCase):
    def test_runtime_versions_have_one_owner(self):
        versions = dict(line.split('=', 1) for line in (ROOT / 'versions.env').read_text().splitlines()
                        if line and not line.startswith('#'))
        dockerfile = (ROOT / 'Dockerfile').read_text()
        self.assertIn('FROM python:${PYTHON_VERSION} AS base', dockerfile)
        self.assertIn('FROM node:${NODE_VERSION} AS css-builder', dockerfile)
        self.assertIn('FROM base AS dev', dockerfile)
        self.assertIn('FROM base AS prod', dockerfile)
        self.assertFalse((ROOT / 'Dockerfile.prod').exists())
        for key in ('PYTHON_VERSION', 'NODE_VERSION', 'DB_VERSION', 'NGINX_VERSION'):
            self.assertTrue(versions[key])
        # A floating tag gets a new digest upstream, which rebuilds every layer and changes the pushed image.
        for key in ('PYTHON_VERSION', 'NODE_VERSION', 'DB_VERSION', 'REDIS_VERSION', 'NGINX_VERSION'):
            self.assertRegex(versions[key], r'^[\w.-]+@sha256:[0-9a-f]{64}$', key + ' must pin a tag and digest')
        # Renovate must be able to update tag and digest of each pinned image together.
        managers = json.loads((ROOT / 'renovate.json').read_text())['customManagers']
        for key in ('PYTHON_VERSION', 'NODE_VERSION', 'DB_VERSION', 'REDIS_VERSION', 'NGINX_VERSION'):
            self.assertTrue(any(key + '=' in m['matchStrings'][0] and '(?<currentDigest>' in m['matchStrings'][0]
                                for m in managers), key + ' needs a Renovate manager with currentDigest')
        production = dockerfile.split('FROM base AS prod', 1)[1]
        self.assertNotIn('requirements/dev.txt', production)
        self.assertIn('USER appuser', production)
        self.assertIn('COPY --chown=appuser:appuser scripts/init_database.py', production)

    def test_shared_packages_have_same_version_in_every_lock(self):
        def pins(name):
            return dict(re.findall(r'^([a-zA-Z0-9_.-]+)==([^\s\\]+)',
                                   (ROOT / 'requirements' / f'{name}.txt').read_text(), re.M))
        base = pins('base')
        self.assertTrue(base, "The base dependency lock must not be empty")
        for target in ('dev', 'prod'):
            locked = pins(target)
            for package, version in base.items():
                self.assertEqual(locked[package], version, f'{package} differs in {target}')
            self.assertIn('--hash=sha256:', (ROOT / 'requirements' / f'{target}.txt').read_text())
        self.assertIn('pytest', pins('dev'))
        self.assertNotIn('pytest', pins('prod'))
        self.assertIn('gunicorn', pins('prod'))
        controller = dict(re.findall(r'^([a-zA-Z0-9_.-]+)==([^\s\\]+)',
                                     (ROOT / 'infra/ansible/requirements.txt').read_text(), re.M))
        for package in base.keys() & controller.keys():
            self.assertEqual(controller[package], base[package], package + ' differs in the Ansible lock')

    def test_generated_css_is_copied_after_source(self):
        dockerfile = (ROOT / 'Dockerfile').read_text()
        for stage, source in [('dev', 'COPY . .'), ('prod', 'COPY --chown=appuser:appuser app/')]:
            section = dockerfile.split('FROM base AS ' + stage, 1)[1].split('FROM base AS ', 1)[0]
            self.assertLess(section.index(source), section.rindex('COPY --from=css-builder'))


if __name__ == '__main__':
    unittest.main()
