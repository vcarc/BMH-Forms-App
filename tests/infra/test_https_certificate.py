"""scripts/renew-certificate.sh (and the deploy step that runs it) against a recording docker stub, never real Docker, Certbot or Nginx.

The stub plays Certbot's containers (issue, publish, restore) and Nginx (`nginx -t`, reload) and an `openssl` that reports the fingerprint of the certificate
Nginx currently serves; a reload makes it serve the published one unless RELOAD_APPLIES=0.
Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
OLD = ':'.join(['AA'] * 32)
NEW = ':'.join(['BB'] * 32)

DOCKER = """import json, os, subprocess, sys
from pathlib import Path
state = Path(os.environ['BMH_STATE'])
args = sys.argv[1:]
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps(args) + '\\n')
while args[:1] == ['compose'] or args[:1] and args[0] in ('--project-directory', '--env-file'):
    args = args[1:] if args[0] == 'compose' else args[2:]
command = args[0]
if command == 'run':
    text = ' '.join(args)
    if '.bundle.restore' in text:
        sys.exit(int(os.environ.get('RESTORE_RC', '0')))
    if '.good.new' in text:
        sys.exit(0)
    if '--entrypoint sh' in text and os.environ.get('CERTBOT_LIVE'):
        # The publication script itself, run by sh with Certbot's folders moved into the test and the container's openssl played by CERTBOT_BIN.
        script = args[args.index('-ec') + 1].replace('/etc/letsencrypt', os.environ['CERTBOT_LIVE']).replace('/published', os.environ['CERTBOT_PUBLISHED'])
        environment = dict(os.environ, PATH=os.environ['CERTBOT_BIN'] + os.pathsep + os.environ['PATH'])
        sys.exit(subprocess.run(['sh', '-ec', script] + args[args.index('-ec') + 2:], env=environment).returncode)
    if '--entrypoint sh' in text:
        if os.environ.get('PUBLISH_RC', '0') != '0':
            print('The certificate expires within a day.', file=sys.stderr)
            sys.exit(int(os.environ['PUBLISH_RC']))
        (state / 'trust').write_text(args[-1])
        print(os.environ.get('PUBLISH_RESULT', 'published'))
        print(os.environ.get('PUBLISH_FP', '%(new)s'))
        sys.exit(0)
    sys.exit(int(os.environ.get('CERTBOT_RC', '0')))
if command == 'exec' and 'nginx' in args:
    if '-t' in args:
        sys.exit(int(os.environ.get('NGINX_T_RC', '0')))
    if '-s' in args:
        if os.environ.get('RELOAD_APPLIES', '1') == '1':
            (state / 'served').write_text(os.environ.get('PUBLISH_FP', '%(new)s'))
        sys.exit(0)
sys.exit(0)
""" % {'new': NEW}

OPENSSL = """import os, sys
from pathlib import Path
if sys.argv[1] == 's_client':
    sys.exit(0)
served = Path(os.environ['BMH_STATE']) / 'served'
if not served.exists():
    sys.exit(1)
print('sha256 Fingerprint=' + served.read_text())
"""

# The container's openssl: the certificate and the key files each name their public key ("key=<name>"); OPENSSL_FAIL lists the commands that fail.
CONTAINER_OPENSSL = """import os, sys
args = sys.argv[1:]
def failing(name):
    return name in os.environ.get('OPENSSL_FAIL', '').split()
def public_key(path):
    return open(path).read().split('key=')[1].split()[0]
if args[0] == 'x509' and '-pubkey' in args:
    sys.exit(1) if failing('x509-pubkey') else print('PUBLIC ' + public_key(args[args.index('-in') + 1]))
elif args[0] == 'pkey':
    sys.exit(1) if failing('pkey') else print('PUBLIC ' + public_key(args[args.index('-in') + 1]))
elif '-checkhost' in args:
    sys.exit(1) if failing('checkhost') else print('Hostname ' + args[-1] + ' does match certificate')
elif '-fingerprint' in args:
    print('sha256 Fingerprint=%(new)s')
""" % {'new': NEW}


class TestRenewCertificate(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='bmh-certificate-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        for folder in ('scripts', 'bin', '.deploy', 'nginx/tls', 'state'):
            (self.root / folder).mkdir(parents=True)
        for name in ('renew-certificate.sh', 'lib.sh'):
            shutil.copy(ROOT / 'scripts' / name, self.root / 'scripts' / name)
        (self.root / '.env').write_text("DOMAIN='staging.example.test'\n")
        (self.root / '.deploy/environment').write_text('BMH_DOMAIN=staging.example.test\n')
        (self.root / 'nginx/tls/.placeholder').touch()
        (self.root / 'host.lock').touch()
        (self.root / 'state/served').write_text(OLD)
        self.log = self.root / 'commands.jsonl'
        self.environment = dict(os.environ, PATH=str(self.root / 'bin') + os.pathsep + os.environ['PATH'], BMH_COMMAND_LOG=str(self.log),
                                BMH_STATE=str(self.root / 'state'), BMH_LOCK_FILE=str(self.root / 'host.lock'))
        self.environment.pop('BMH_LOCK_HELD', None)
        self.environment.pop('BMH_ACME_SERVER', None)
        self.stub('docker', DOCKER)
        self.stub('openssl', OPENSSL)
        self.stub('sleep', 'pass\n')

    def stub(self, name, source):
        path = self.root / 'bin' / name
        path.write_text(f'#!{sys.executable}\n' + source)
        path.chmod(0o755)

    def run_script(self, **variables):
        return subprocess.run(['bash', str(self.root / 'scripts/renew-certificate.sh')], env=dict(self.environment, **variables),
                              text=True, capture_output=True, timeout=60)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def ran(self, *words):
        return [i for i, call in enumerate(self.calls()) if all(word in ' '.join(call) for word in words)]

    def test_a_new_certificate_is_obtained_published_served_and_ends_the_placeholder(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('The certificate bundle is published.', result.stdout)
        # Certbot runs first (no lock held during ACME), then the bundle is published, then Nginx is checked and reloaded.
        obtain, publish, check, reload = (self.ran(*words)[0] for words in (('certonly',), ('--entrypoint sh',), ('nginx -t',), ('nginx -s reload',)))
        self.assertLess(obtain, publish)
        self.assertLess(publish, check)
        self.assertLess(check, reload)
        options = self.calls()[obtain]
        self.assertIn('--keep-until-expiring', options)
        self.assertIn('--cert-name', options)
        self.assertEqual((self.root / 'state/trust').read_text(), 'yes')
        self.assertFalse((self.root / 'nginx/tls/.placeholder').exists())
        # Only after Nginx served it does the bundle become the known-good one to fall back to.
        self.assertGreater(self.ran('.good.new')[0], self.ran('nginx -s reload')[0])

    def test_an_unchanged_bundle_that_is_already_served_does_nothing_more(self):
        (self.root / 'state/served').write_text(NEW)
        result = self.run_script(PUBLISH_RESULT='unchanged')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('The certificate bundle is unchanged.', result.stdout)
        self.assertEqual(self.ran('nginx -s reload'), [])

    def test_an_earlier_failed_reload_is_repaired_even_though_nothing_new_was_issued(self):
        # Certbot reports nothing due and the bundle is already published, but Nginx still serves the old certificate.
        result = self.run_script(PUBLISH_RESULT='unchanged')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.ran('nginx -s reload')), 1)
        self.assertEqual((self.root / 'state/served').read_text(), NEW)

    def test_a_reload_that_does_not_serve_the_new_certificate_puts_the_previous_bundle_back_and_fails(self):
        result = self.run_script(RELOAD_APPLIES='0')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('did not serve the new certificate bundle', result.stderr)
        self.assertTrue(self.ran('.bundle.restore'), 'the last known-good bundle is put back')
        self.assertEqual(self.ran('.good.new'), [], 'an unverified bundle never becomes the known-good one')
        self.assertGreaterEqual(len(self.ran('nginx -s reload')), 2, 'and Nginx reloads it')
        self.assertTrue((self.root / 'nginx/tls/.placeholder').exists(), 'a real certificate was never served')

    def test_a_configuration_that_does_not_validate_is_never_reloaded(self):
        result = self.run_script(NGINX_T_RC='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.ran('nginx -s reload'), [])
        self.assertTrue(self.ran('.bundle.restore'))

    def test_a_certificate_that_fails_validation_is_not_published_or_loaded(self):
        result = self.run_script(PUBLISH_RC='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('expires within a day', result.stderr)
        self.assertEqual(self.ran('nginx -t'), [])
        self.assertTrue((self.root / 'nginx/tls/.placeholder').exists())

    def publish_with(self, certificate_key, private_key, failing=''):
        """Runs the real publication script against a certificate and a key with these public keys."""
        live = self.root / 'letsencrypt/live/staging.example.test'
        live.mkdir(parents=True)
        (self.root / 'published').mkdir()
        (live / 'fullchain.pem').write_text(f'certificate key={certificate_key}\n')
        (live / 'privkey.pem').write_text(f'private key={private_key}\n')
        (self.root / 'cbin').mkdir()
        path = self.root / 'cbin/openssl'
        path.write_text(f'#!{sys.executable}\n' + CONTAINER_OPENSSL)
        path.chmod(0o755)
        return self.run_script(CERTBOT_LIVE=str(self.root / 'letsencrypt'), CERTBOT_PUBLISHED=str(self.root / 'published'),
                               CERTBOT_BIN=str(self.root / 'cbin'), OPENSSL_FAIL=failing)

    def test_a_certificate_with_its_own_key_is_published_and_served(self):
        result = self.publish_with('one', 'one')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('The certificate bundle is published.', result.stdout)
        self.assertTrue((self.root / 'published/bundle.pem').exists())

    def test_a_key_that_does_not_belong_or_cannot_be_read_is_never_published(self):
        # Before, both openssl commands failing compared two empty results as equal.
        for certificate_key, private_key, failing, message in [
                ('one', 'two', '', 'The private key does not belong to the certificate.'),
                ('one', 'one', 'x509-pubkey', 'The certificate could not be read.'),
                ('one', 'one', 'pkey', 'The private key could not be read.'),
                ('one', 'one', 'x509-pubkey pkey', 'The certificate could not be read.'),
                ('one', 'one', 'checkhost', 'The certificate could not be read.')]:
            with self.subTest(failing=failing or 'mismatch'):
                self.setUp()
                result = self.publish_with(certificate_key, private_key, failing)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse((self.root / 'published/bundle.pem').exists())
                self.assertEqual(self.ran('nginx'), [])

    def test_a_failed_issue_stops_before_anything_is_published(self):
        result = self.run_script(CERTBOT_RC='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.ran('--entrypoint sh'), [])
        self.assertEqual(self.ran('nginx'), [])

    def test_publication_waits_for_the_host_lock_and_fails_without_publishing_when_it_is_held(self):
        (self.root / 'bin/flock').write_text('#!/bin/sh\nexit 1\n')
        (self.root / 'bin/flock').chmod(0o755)
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('holds the host lock', result.stderr)
        self.assertTrue(self.ran('certonly'), 'ACME ran without the lock')
        self.assertEqual(self.ran('--entrypoint sh'), [])

    def test_a_test_ca_is_passed_on_and_its_certificate_never_counts_as_trusted(self):
        result = self.run_script(BMH_ACME_SERVER='https://localhost:14000/dir')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--server', self.calls()[self.ran('certonly')[0]])
        self.assertEqual((self.root / 'state/trust').read_text(), 'no')
        self.assertTrue((self.root / 'nginx/tls/.placeholder').exists(), 'the strict HTTPS check stays off the test certificate')

    def test_an_invalid_domain_is_refused_before_docker(self):
        (self.root / '.deploy/environment').write_text('BMH_DOMAIN=bad_domain\n')
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn('Invalid certificate domain', result.stderr)
        self.assertEqual(self.calls(), [])

    def test_the_container_is_hardened_the_way_the_compose_service_is(self):
        compose = (ROOT / 'docker-compose.prod.yml').read_text()
        service = compose[compose.index('  certbot:'):compose.index('secrets:\n  app_db_password')]
        for setting in ('profiles: [certificates]', 'read_only: true', 'cap_drop: [ALL]', 'no-new-privileges:true', './.deploy/letsencrypt:/etc/letsencrypt'):
            self.assertIn(setting, service)
        self.assertNotIn('restart:', service, 'no loop: systemd starts it')
        # Nginx gets only the published folder, never Certbot's account key and archive.
        nginx = compose[compose.index('  nginx:'):compose.index('  # Run the app, allowing')]
        self.assertIn('./nginx/tls:/etc/nginx/tls:ro', nginx)
        self.assertNotIn('letsencrypt', nginx)


if __name__ == '__main__':
    unittest.main()
