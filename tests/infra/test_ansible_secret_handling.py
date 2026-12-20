"""Credentials stay out of what the Ansible playbooks print, and out of the places a failure could copy them to.

Two kinds of check, neither tied to a version of Ansible or to the wording of its messages:
- real `ansible-playbook` runs on localhost with synthetic credentials, in the shapes our playbooks use (a command given a credential on stdin,
  an invalid module argument, a failure handled in a rescue); no AWS, no network, nothing real;
- rules on the playbooks themselves: what a message, a task name or a loop label may show, what may go on a command line, and which tasks must be no_log.

The upstream advisory CVE-2026-123036 (a failed no_log task printing its `fail`/`assert` message and the lines around a failing template) is not
tested here: it is unresolved in ansible-core 2.22.1 and these rules reduce our exposure to it without removing it. Its reproduction is kept in
docs/CONFIGURATION_AUDIT.md to be repeated when an upstream fix is released.
Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = ROOT / 'infra/ansible'
PLAYBOOK = Path(sys.executable).with_name('ansible-playbook')
SECRET = 'SYNTHETIC-SECRET-do-not-print-4f9a'


class TestFailuresDoNotPrintCredentials(unittest.TestCase):
    def run_play(self, tasks, files=()):
        """Run `tasks` (YAML text) on localhost; return the result and the fake command's call log."""
        with tempfile.TemporaryDirectory(prefix='bmh-secrets-') as directory:
            folder = Path(directory)
            fake = folder / 'fake-command'
            # Reads the credential from stdin and repeats it on stderr, as a failing login or a failing API call can.
            fake.write_text('#!/bin/sh\necho ran >> "$FAKE_LOG"\ncat >&2\nexit 1\n')
            fake.chmod(0o755)
            (folder / 'playbook.yml').write_text('- hosts: localhost\n  connection: local\n  gather_facts: false\n  tasks:\n' + tasks.replace('FAKE', str(fake)))
            for name, text in files:
                (folder / name).write_text(text)
            result = subprocess.run([str(PLAYBOOK), '-i', 'localhost,', 'playbook.yml', *[a for name, _ in files for a in ('-e', '@' + name)]], cwd=folder,
                                    capture_output=True, text=True, timeout=120,
                                    env={'PATH': '/usr/bin:/bin', 'HOME': directory, 'ANSIBLE_NOCOLOR': '1', 'FAKE_LOG': str(folder / 'calls')})
            calls = (folder / 'calls').read_text().split() if (folder / 'calls').exists() else []
            return result, calls

    def assert_failed_without_the_secret(self, result, calls=None):
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertNotIn(SECRET, output)
        if calls is not None:
            self.assertEqual(calls, ['ran'], 'the command did not run once, so the failure was not the one under test')

    def test_a_command_given_a_credential_on_stdin_prints_nothing_of_it_when_it_fails(self):
        result, calls = self.run_play(f'''
    - name: Run a command with a credential on stdin
      ansible.builtin.command:
        argv: [FAKE, login]
        stdin: "{SECRET}"
      no_log: true
''')
        self.assert_failed_without_the_secret(result, calls)

    def test_a_failure_handled_in_a_rescue_that_names_the_failed_step_prints_nothing_of_the_credential(self):
        # The shape of create-iam-key.yml: a secret-bearing command fails, a rescue stops naming the failed step (never its result).
        result, calls = self.run_play(f'''
    - block:
        - name: Run a command with a credential on stdin
          ansible.builtin.command:
            argv: [FAKE, create]
            stdin: "{SECRET}"
          register: created
          no_log: true
      rescue:
        - name: Stop with the original reason
          ansible.builtin.fail:
            msg: "The step {{{{ ansible_failed_task.name | default('unknown') }}}} failed."
''')
        self.assert_failed_without_the_secret(result, calls)

    def test_a_credential_in_a_module_argument_is_not_printed_when_the_module_rejects_it(self):
        result, _ = self.run_play(f'''
    - name: Give a module an argument it rejects
      ansible.builtin.file:
        path: /nonexistent/bmh-secret-handling
        mode: "{SECRET}"
      no_log: true
''')
        self.assert_failed_without_the_secret(result)

    def test_a_credential_from_a_variables_file_is_not_printed_when_its_command_fails(self):
        # The shape of the registry login: the credential reaches the task through a variable.
        result, calls = self.run_play('''
    - name: Run a command with a credential from a variable
      ansible.builtin.command:
        argv: [FAKE, login]
        stdin: "{{ credential }}"
      no_log: true
''', files=[('variables.yml', f'credential: {SECRET}\n')])
        self.assert_failed_without_the_secret(result, calls)


def tasks_of(items):
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if any(key in item for key in ('tasks', 'pre_tasks', 'post_tasks', 'handlers')) and 'hosts' in item:
            for key in ('pre_tasks', 'tasks', 'post_tasks', 'handlers'):
                yield from tasks_of(item.get(key))
            continue
        yield item
        for key in ('block', 'rescue', 'always'):
            yield from tasks_of(item.get(key))


def all_tasks():
    for path in sorted(ANSIBLE.rglob('*.yml')):
        if path.name in ('inventory.yml', 'requirements.yml') or '.ansible-lint' in path.name:
            continue
        data = yaml.safe_load(path.read_text())
        if isinstance(data, list):
            for task in tasks_of(data):
                yield path.relative_to(ROOT), task


def module_of(task):
    return next((key.split('.')[-1] for key in task if key.startswith('ansible.builtin.')), None)


def shown_text(task):
    """What a task puts in front of a person: its name, its loop label and, for fail/assert/debug, its messages."""
    parts = [task.get('name'), (task.get('loop_control') or {}).get('label')]
    if module_of(task) in ('fail', 'assert', 'debug'):
        arguments = next(value for key, value in task.items() if key.startswith('ansible.builtin.')) or {}
        parts += [arguments.get(key) for key in ('msg', 'fail_msg', 'success_msg', 'var')] if isinstance(arguments, dict) else []
    return ' '.join(str(part) for part in parts if part)


# Tasks that show data from a no_log task on purpose, and why. A new entry needs a reason a reviewer can accept.
SHOWN_ON_PURPOSE = {
    'Stop when Parameter Store could not be read': 'only the AWS error codes, cut out of the error text by a pattern in a no_log task',
    'Fail once with the full list': 'the list holds parameter names and what is wrong (missing, wrong type, empty), never a value',
    'Stop with the AWS error code of each parameter that was not stored': 'the parameter name and the AWS error code only; the error text is cut to the code',
    'Check the domain parameter is the domain Terraform manages': 'the domain is a public host name, and the mismatch is what the message must say',
    'Stop the deploy, saying only the return code and the class': 'a number and one word from a fixed list, whatever Docker printed',
}
HARMLESS_ATTRIBUTES = r'\.(rc|changed|failed|skipped)\b'


class TestPlaybooksKeepCredentialsOutOfWhatTheyShow(unittest.TestCase):
    def secret_data(self):
        """The names of the results and facts made by tasks that are no_log: the data that may hold a credential."""
        names = {'ansible_failed_result'}
        for _, task in all_tasks():
            if task.get('no_log') is True:
                if task.get('register'):
                    names.add(task['register'])
                facts = task.get('ansible.builtin.set_fact')
                if isinstance(facts, dict):
                    names.update(key for key in facts if key != 'cacheable')
        return names

    def test_no_task_name_loop_label_or_message_shows_data_of_a_no_log_task(self):
        names = self.secret_data()
        self.assertIn('bmh_created', names, 'the rule found no secret-bearing results: the playbooks changed shape, update this test')
        found = []
        for path, task in all_tasks():
            text = shown_text(task)
            # Reading a result's return code, or whether it changed or failed, shows nothing of it: drop `name.rc` as a whole, not just `.rc`.
            shown = sorted(name for name in names
                           if re.search(rf'\b{re.escape(name)}\b', re.sub(rf'\b{re.escape(name)}{HARMLESS_ATTRIBUTES}', '', text)))
            if shown and task.get('name') not in SHOWN_ON_PURPOSE:
                found.append(f'{path}: "{task.get("name")}" shows {shown}')
        self.assertEqual(found, [], 'A name, label or message must not show data from a no_log task: ' + '; '.join(found))

    def test_the_exceptions_are_still_needed(self):
        names = {task.get('name') for _, task in all_tasks()}
        self.assertEqual(sorted(set(SHOWN_ON_PURPOSE) - names), [], 'An exception names a task that no longer exists: remove it')

    def test_no_credential_goes_on_a_command_line(self):
        # A credential is passed on stdin, in a private file or in the environment, never as an argument: arguments show in process lists and logs.
        pattern = re.compile(r"SecretAccessKey|\]\.Value\b|lookup\(\s*'ansible\.builtin\.env'\s*,\s*'[A-Z_]*(TOKEN|PASSWORD|SECRET)")
        found = []
        for path, task in all_tasks():
            if module_of(task) in ('command', 'shell'):
                arguments = task[next(key for key in task if key.startswith('ansible.builtin.'))]
                command = arguments if isinstance(arguments, str) else str(arguments.get('argv') or arguments.get('cmd') or '')
                if pattern.search(command):
                    found.append(f'{path}: "{task.get("name")}"')
        self.assertEqual(found, [], 'These tasks put a credential on a command line: ' + '; '.join(found))

    def test_every_task_that_handles_a_credential_is_no_log(self):
        # Decrypting parameters, using a secret access key, the registry token or a decrypted value (bmh_ssm[...].Value). A fail/assert/debug
        # only shows its own message, covered by the rule on messages above.
        pattern = re.compile(r"SecretAccessKey|\]\.Value\b|--with-decryption|GHCR_TOKEN")
        found = []
        for path, task in all_tasks():
            body = {key: value for key, value in task.items() if key not in ('block', 'rescue', 'always')}
            if pattern.search(str(body)) and module_of(task) not in ('fail', 'assert', 'debug') and task.get('no_log') is not True:
                found.append(f'{path}: "{task.get("name")}"')
        self.assertEqual(found, [], 'These tasks handle a credential without no_log: ' + '; '.join(found))

    def test_the_variable_files_the_deploy_hands_to_ansible_hold_no_secret_context(self):
        # CD writes release.json from Terraform's outputs, the release's image digests, the revision and the account ID, and passes it with --extra-vars.
        workflow = yaml.safe_load((ROOT / '.github/workflows/deploy-environment.yml').read_text())
        steps = [step for job in workflow['jobs'].values() for step in job.get('steps', [])]
        writer = next(step for step in steps if step.get('name') == 'Write the release settings')
        self.assertNotIn('secrets.', str(writer))
        # ALLOW_PLANNED_DOWNTIME is the CD checkbox, true or false.
        self.assertEqual(sorted(writer['env']), ['ALLOW_PLANNED_DOWNTIME', 'HOST_CONFIGURATION', 'IMAGE', 'NGINX_IMAGE'])
        for step in steps:
            for variables in re.findall(r'--extra-vars\s+"?@(\S+?)"?(?:\s|$)', step.get('run', '')):
                self.assertEqual(variables, '$RUNNER_TEMP/release.json', 'a new variables file: check it holds nothing secret and add it here')


if __name__ == '__main__':
    unittest.main()
