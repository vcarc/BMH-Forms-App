"""Final gate of the CI workflow: every selected check must have succeeded.

Reads from the environment:
  CHECK_RESULTS  JSON of the workflow's `needs` context (toJSON(needs))
  APP_CHECKS     'true' when the unit, integration, recovery and visual jobs were selected
  INFRA_CHECKS   'true' when the infrastructure job was selected
A selected job that failed, was cancelled or was skipped fails the gate; jobs that were not selected may be skipped.
"""
import json
import os
import re
import sys

APP_JOBS = ('unit', 'integration', 'recovery', 'visual')
INFRA_JOB = 'infrastructure'


def problem(jobs, app_checks, infra_checks):
    """Return why the checks do not pass, or None when they do."""
    if jobs.get('select', {}).get('result') != 'success':
        return 'Select Checks must succeed before checks can be selected.'
    selected = list(APP_JOBS) if app_checks else []
    if infra_checks:
        selected.append(INFRA_JOB)
    failed = [name for name in selected if jobs.get(name, {}).get('result') != 'success']
    if failed:
        return 'Selected checks must succeed: ' + ', '.join(failed)
    if app_checks:
        css = jobs['integration'].get('outputs', {}).get('css_sha256', '')
        if not re.fullmatch(r'[0-9a-f]{64}', css) or css != jobs['visual'].get('outputs', {}).get('css_sha256'):
            return 'The screenshot CSS differs from the production image.'
    return None


def main():
    jobs = json.loads(os.environ['CHECK_RESULTS'])
    for name in sorted(jobs):
        print(f"{name}: {jobs[name].get('result', 'unknown')}", flush=True)
    error = problem(jobs, os.environ['APP_CHECKS'] == 'true', os.environ['INFRA_CHECKS'] == 'true')
    if error:
        sys.exit(error)
    print('Required checks passed.')


if __name__ == '__main__':
    main()
