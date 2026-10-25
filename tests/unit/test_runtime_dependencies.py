"""Keep runtime declarations and shared dependency locks consistent."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestRuntimeDependencies(unittest.TestCase):
    def test_python_version_matches_images(self):
        self.assertEqual((ROOT / '.python-version').read_text().strip(), '3.12')
        for name in ('Dockerfile', 'Dockerfile.prod'):
            self.assertIn('FROM python:3.12-slim-bookworm', (ROOT / name).read_text())

    def test_node_version_matches_all_css_builds(self):
        self.assertEqual((ROOT / '.nvmrc').read_text().strip(), '24')
        for name in ('Dockerfile', 'Dockerfile.prod'):
            text = (ROOT / name).read_text()
            self.assertIn('FROM node:24-alpine', text)
            self.assertIn('RUN npm ci', text)
            self.assertNotIn('RUN npm install', text)
        # The production proxy serves no static files, so it must not build CSS.
        self.assertNotIn('node:', (ROOT / 'nginx/prod/Dockerfile').read_text())
        self.assertIn('image: node:24-alpine', (ROOT / 'docker-compose.yml').read_text())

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

    def test_generated_css_is_copied_after_source(self):
        for name, source in (('Dockerfile', 'COPY . .'), ('Dockerfile.prod', 'COPY app/ ./app/')):
            dockerfile = (ROOT / name).read_text()
            self.assertLess(dockerfile.index(source), dockerfile.index('COPY --from=css-builder'))


if __name__ == '__main__':
    unittest.main()
