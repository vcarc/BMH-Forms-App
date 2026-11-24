"""The shell of infra/ansible/tasks/https.yml against a recording docker stub, never real Docker or Certbot.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TestHttpsCertificate(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bmh-certificate-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands.jsonl"
        self.environment = dict(
            os.environ,
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            BMH_COMMAND_LOG=str(self.log),
        )
        self.stub(
            "docker",
            """import json, os, sys
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')
if os.getenv('BMH_FAIL_COMMAND') and os.environ['BMH_FAIL_COMMAND'] in ' '.join(sys.argv):
    sys.exit(19)
if 'bmh-certificates' in sys.argv:
    import subprocess
    from pathlib import Path
    args = sys.argv[sys.argv.index('-ec') + 1:]
    args[2] = str(Path.cwd() / 'nginx/ssl')
    sys.exit(subprocess.run(['sh', '-ec', *args]).returncode)
""",
        )

    def stub(self, name, source):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n" + source)
        path.chmod(0o755)

    def run_script(self, path, *args):
        return subprocess.run(
            ["bash", str(path), *args],
            cwd=self.bin,
            env=self.environment,
            text=True,
            capture_output=True,
            timeout=15,
        )

    def certificate_task(self):
        task = (ROOT / 'infra/ansible/tasks/https.yml').read_text()
        program = textwrap.dedent(task.split('  ansible.builtin.shell: |\n', 1)[1].split('  args:', 1)[0])
        script = self.root / 'certificate-task.sh'
        script.write_text('cd "' + str(self.root) + '"\nDOMAIN=${DOMAIN-synthetic.example.test}\n' + program)
        return script

    def commands(self):
        return (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )

    def test_issued_certificate_replaces_the_placeholder_and_renewal_preserves_symlinks(self):
        script = self.certificate_task()
        self.stub(
            "docker",
            """import json, os, sys
from pathlib import Path
with open(os.environ['BMH_COMMAND_LOG'], 'a') as output:
    output.write(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}) + '\\n')
if 'bmh-certificates' in sys.argv:
    import subprocess
    args = sys.argv[sys.argv.index('-ec') + 1:]
    args[2] = str(Path.cwd() / 'nginx/ssl')
    sys.exit(subprocess.run(['sh', '-ec', *args]).returncode)
if 'certonly' in sys.argv:
    assert Path('nginx/ssl/cert.pem').is_file()
    assert Path('nginx/ssl/key.pem').is_file()
    target = Path('nginx/ssl/live/synthetic.example.test')
    target.mkdir(parents=True, exist_ok=True)
    for name in ('fullchain.pem', 'privkey.pem'):
        (target / name).write_text('synthetic issued certificate')
""",
        )
        # The deploy playbook leaves the placeholder pair and its marker before Certbot runs.
        (self.root / "nginx/ssl").mkdir(parents=True, exist_ok=True)
        for name in ("cert.pem", "key.pem", ".placeholder"):
            (self.root / "nginx/ssl" / name).write_text("")
        for _ in range(2):
            result = self.run_script(script, "synthetic.example.test")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for name, target in (
                ("cert.pem", "fullchain.pem"),
                ("key.pem", "privkey.pem"),
            ):
                path = self.root / "nginx/ssl" / name
                self.assertEqual(
                    os.readlink(path), "live/synthetic.example.test/" + target
                )
                self.assertEqual(path.read_text(), "synthetic issued certificate")
        self.assertTrue(all(item["cwd"] == str(self.root) for item in self.commands()))
        calls = [item["args"] for item in self.commands()]
        self.assertFalse(any("up" in args for args in calls))
        self.assertFalse(any("restart" in args for args in calls))
        checks = [i for i, args in enumerate(calls) if args[-3:] == ["nginx", "nginx", "-t"]]
        reloads = [i for i, args in enumerate(calls) if args[-2:] == ["-s", "reload"]]
        self.assertEqual(len(checks), 2)
        self.assertEqual(len(reloads), 2)
        self.assertTrue(all(check < reload for check, reload in zip(checks, reloads)))
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("/health", result.stdout)
        # Installing the real certificate ends the placeholder state that deploy.sh remembers.
        self.assertFalse((self.root / "nginx/ssl/.placeholder").exists())

    def test_missing_issued_pair_fails_without_reload(self):
        ssl = self.root / "nginx/ssl"
        ssl.mkdir(parents=True)
        for name in ("cert.pem", "key.pem"):
            (ssl / name).write_text("existing bootstrap pair")
        result = self.run_script(self.certificate_task(), "synthetic.example.test")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Certbot returned without", result.stderr)
        self.assertFalse(any("reload" in call["args"] for call in self.commands()))

    def test_invalid_certificate_domain_is_refused_before_docker(self):
        for domain in ("-bad.example.test", "bad..example.test", "bad;touch-x"):
            with self.subTest(domain=domain):
                self.environment["DOMAIN"] = domain
                result = self.run_script(self.certificate_task())
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Invalid certificate domain", result.stderr)
                self.assertEqual(self.commands(), [])

    def test_invalid_nginx_config_prevents_certificate_reload(self):
        target = self.root / "nginx/ssl/live/synthetic.example.test"
        target.mkdir(parents=True)
        for name in ("fullchain.pem", "privkey.pem"):
            (target / name).write_text("existing synthetic certificate")
        self.environment["BMH_FAIL_COMMAND"] = "exec -T nginx nginx -t"
        result = self.run_script(
            self.certificate_task(), "synthetic.example.test"
        )
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertFalse(any("reload" in item["args"] for item in self.commands()))
        self.assertFalse(any("restart" in item["args"] for item in self.commands()))
        self.assertNotIn("SSL setup completed", result.stdout)

    def test_failed_certificate_request_never_restarts_nginx_or_claims_success(self):
        ssl = self.root / "nginx/ssl"
        ssl.mkdir(parents=True)
        for name in ("cert.pem", "key.pem"):
            (ssl / name).write_text("synthetic existing certificate")
        self.environment["BMH_FAIL_COMMAND"] = "certonly"
        result = self.run_script(
            self.certificate_task(), "synthetic.example.test"
        )
        self.assertEqual(result.returncode, 19, result.stdout + result.stderr)
        self.assertFalse(any("restart" in item["args"] for item in self.commands()))
        self.assertFalse(any("reload" in item["args"] for item in self.commands()))
        self.assertNotIn("SSL setup completed", result.stdout)
