"""A failed task marked no_log must not print its secret, whichever way the failure reaches the output.

Ansible Core 2.19 printed the `exception` of a failed no_log task and the failing line of the variables file with the lines before it
(CVE-2026-123036). Each case runs a real `ansible-playbook` on localhost with a synthetic secret; no AWS, no credentials, no network.
Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SECRET = 'SYNTHETIC-SECRET-do-not-print-4f9a'
NEIGHBOUR = 'SYNTHETIC-NEIGHBOUR-do-not-print-77c1'
ANSIBLE_PLAYBOOK = Path(sys.executable).with_name('ansible-playbook')

# A secret on the line before the failing template, as in a variables file passed with -e @file.
VARIABLES = f'neighbour_token: {NEIGHBOUR}\nbroken: "{{{{ no_such_variable }}}}"\n'

TASKS = {
    'fail message': f'ansible.builtin.fail:\n        msg: "token {SECRET}"',
    'invalid module argument': f'ansible.builtin.file:\n        path: /nonexistent/bmh-no-log\n        mode: "{SECRET}"',
    'template error with its source lines': 'ansible.builtin.fail:\n        msg: "{{ broken }}"',
    'assert message': f'ansible.builtin.assert:\n        that: [false]\n        fail_msg: "token {SECRET}"',
}


class TestNoLogFailures(unittest.TestCase):
    def run_failing_task(self, task):
        with tempfile.TemporaryDirectory(prefix='bmh-no-log-') as directory:
            folder = Path(directory)
            (folder / 'variables.yml').write_text(VARIABLES)
            (folder / 'playbook.yml').write_text(
                f'- hosts: localhost\n  connection: local\n  gather_facts: false\n  tasks:\n    - name: Fail with a secret\n      no_log: true\n      {task}\n')
            return subprocess.run([str(ANSIBLE_PLAYBOOK), '-i', 'localhost,', 'playbook.yml', '-e', '@variables.yml'], cwd=folder,
                                  capture_output=True, text=True, timeout=120, env={'PATH': '/usr/bin:/bin', 'HOME': directory, 'ANSIBLE_NOCOLOR': '1'})

    def test_no_secret_is_printed_when_a_no_log_task_fails(self):
        for name, task in TASKS.items():
            with self.subTest(name):
                result = self.run_failing_task(task)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, f'{name}: the task did not fail, so nothing was tested:\n{output}')
                self.assertIn('FAILED', output, f'{name}: the failure was not reported:\n{output}')
                self.assertNotIn(SECRET, output, f'{name}: the secret was printed')
                self.assertNotIn(NEIGHBOUR, output, f'{name}: a neighbouring secret was printed')


if __name__ == '__main__':
    unittest.main()
