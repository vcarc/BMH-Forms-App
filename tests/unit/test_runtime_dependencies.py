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
        # A floating tag gets a new digest upstream, which rebuilds every layer and changes the pushed image.
        # Terraform is a binary, not an image, so it has no digest.
        lines = (ROOT / 'versions.env').read_text().splitlines()
        for key, value in versions.items():
            if key != 'TERRAFORM_VERSION':
                self.assertRegex(value, r'^[\w.-]+@sha256:[0-9a-f]{64}$', key + ' must pin a tag and digest')
            # Renovate reads the comment above the line to know what it is; without it the pin goes stale unnoticed.
            self.assertRegex(lines[lines.index(f'{key}={value}') - 1], r'^# renovate: datasource=\S+ depName=\S+', key)
        manager = json.loads((ROOT / 'renovate.json').read_text())['customManagers'][0]['matchStrings'][0]
        # Renovate uses JavaScript group syntax, Python spells it (?P<name>).
        found = re.findall(manager.replace('(?<', '(?P<'), (ROOT / 'versions.env').read_text())
        self.assertEqual(len(found), len(versions), 'Renovate must match every line of versions.env')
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
