"""Exercise infrastructure workflow guards without AWS or Terraform access."""
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_host
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[2]
try:
    import yaml
except ImportError:
    yaml = None
WORKFLOW_TOOLS = yaml is not None and shutil.which('jq')


class TestInfrastructureWorkflow(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='bmh-infrastructure-test-')
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def test_certificate_archive_restores_symlinks_permissions_and_rejects_traversal(self):
        import io
        import subprocess
        import sys
        import tarfile
        destination = self.folder / 'app/nginx/ssl'
        program = (ROOT / 'infra/ansible/templates/certificates.py.j2').read_text().replace('/opt/bmh-forms-app/nginx/ssl', str(destination)).replace("pwd.getpwnam('ubuntu')", 'pwd.getpwuid(os.getuid())')
        def archive(unsafe=False):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode='w:gz') as stream:
                if unsafe:
                    info = tarfile.TarInfo('../outside')
                    info.size = 1
                    stream.addfile(info, io.BytesIO(b'x'))
                else:
                    for name, contents in [('archive/staging.example.test/fullchain1.pem', b'synthetic cert'), ('archive/staging.example.test/privkey1.pem', b'synthetic key')]:
                        info = tarfile.TarInfo(name)
                        info.size = len(contents)
                        info.mode = 0o644
                        stream.addfile(info, io.BytesIO(contents))
                    for name, target in [('live/staging.example.test/fullchain.pem', '../../archive/staging.example.test/fullchain1.pem'), ('live/staging.example.test/privkey.pem', '../../archive/staging.example.test/privkey1.pem'), ('cert.pem', 'live/staging.example.test/fullchain.pem'), ('key.pem', 'live/staging.example.test/privkey.pem')]:
                        info = tarfile.TarInfo(name)
                        info.type = tarfile.SYMTYPE
                        info.linkname = target
                        stream.addfile(info)
            return data.getvalue()
        result = subprocess.run([sys.executable, '-c', program, 'restore', 'staging.example.test'], input=archive(), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((destination / 'key.pem').read_bytes(), b'synthetic key')
        self.assertEqual((destination / 'key.pem').stat().st_mode & 0o777, 0o600)
        self.assertEqual(os.readlink(destination / 'cert.pem'), 'live/staging.example.test/fullchain.pem')
        saved = subprocess.run([sys.executable, '-c', program, 'save', 'staging.example.test'], capture_output=True)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        with tarfile.open(fileobj=io.BytesIO(saved.stdout), mode='r:gz') as stream:
            self.assertTrue(any(member.name.endswith('privkey1.pem') for member in stream))
        rejected = subprocess.run([sys.executable, '-c', program, 'restore', 'staging.example.test'], input=archive(unsafe=True), capture_output=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertFalse((destination.parent / 'outside').exists())


    def workflow_step(self, name, workflow='infrastructure.yml'):
        document = yaml.safe_load((ROOT / '.github/workflows' / workflow).read_text())
        return next(step['run'] for job in document['jobs'].values()
                    for step in job.get('steps', []) if step.get('name') == name)

    def staging_command(self, operation):
        import shlex
        return 'bash ' + shlex.quote(str(ROOT / 'scripts/ci/staging.sh')) + ' ' + operation

    def workflow_environment(self):
        directory = self.folder / 'terraform'
        directory.mkdir(exist_ok=True)
        config = dict(aws_account_id='000000000000', manage_environment=True,
                      aws_region='eu-west-1', ssm_region='eu-central-1',
                      host_user_name='bmh-app-staging', instance_name='synthetic-staging',
                      dns_record=dict(zone_id='ZSYNTHETIC', name='staging.example.test'),
                      app_parameters=dict(domain='staging.example.test'))
        (directory / 'environment.tfvars.json').write_text(json.dumps(config))
        (directory / 'backend.config.json').write_text(json.dumps(dict(
            bucket='synthetic-state', key='bmh/staging/terraform.tfstate', region='us-east-1',
            encrypt=True, use_lockfile=True)))
        (self.folder / 'staging-inputs.json').write_text(json.dumps(config))
        env = dict(os.environ,
                   TF_DIR=str(directory), TF_STATE_BUCKET='synthetic-state', TF_STATE_REGION='us-east-1',
                   TF_STATE_KEY='bmh/staging/terraform.tfstate',
                   AWS_ROLE='arn:aws:iam::000000000000:role/bmh-github-staging',
                   RUNNER_TEMP=str(self.folder), GITHUB_OUTPUT=str(self.folder / 'output'),
                   GITHUB_ENV=str(self.folder / 'github-environment'),
                   GITHUB_SHA='a' * 40, PLAN_RUN='123')
        return config, env

    def execute(self, code, env, success=True):
        result = subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', code],
                                cwd=self.folder, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_staging_inputs_reject_wrong_identity_and_secret_values(self):
        config, env = self.workflow_environment()
        code = self.staging_command('prepare_terraform_backend')
        self.execute(code, env)
        backend = (Path(env['TF_DIR']) / 'backend.hcl').read_text()
        self.assertIn('use_lockfile = true', backend)
        self.assertIn('allowed_account_ids = ["000000000000"]', backend)
        self.assertEqual((self.folder / 'staging-inputs.json').stat().st_mode & 0o777, 0o600)
        exported = Path(env['GITHUB_ENV']).read_text()
        self.assertIn('AWS_ROLE=arn:aws:iam::000000000000:role/bmh-github-staging\n', exported)
        self.assertIn('AWS_REGION=eu-west-1\n', exported)
        self.assertIn('TF_STATE_REGION=us-east-1\n', exported)
        source = Path(env['TF_DIR']) / 'environment.tfvars.json'
        for change in [dict(manage_environment=False), dict(host_user_name='bmh-app-prod'),
                       dict(secret_values={'password': 'synthetic'}), dict(secret_versions={'password': 1}),
                       dict(app_parameters={'domain': 'production.example.test'}), dict(aws_region=''),
                       dict(ssm_region='')]:
            with self.subTest(change=change):
                source.write_text(json.dumps(dict(config, **change)))
                self.execute(code, env, False)
        source.write_text(json.dumps(config))
        # Obsolete GitHub variables cannot override the versioned configuration.
        self.execute(code, dict(env, STAGING_TFVARS='invalid', AWS_ROLE='invalid',
                               TF_STATE_BUCKET='invalid', TF_STATE_REGION='invalid'))
        backend_source = Path(env['TF_DIR']) / 'backend.config.json'
        original_backend = json.loads(backend_source.read_text())
        for change in [dict(region=''), dict(bucket='invalid bucket'),
                       dict(key='bmh/production/terraform.tfstate'), dict(encrypt=False),
                       dict(use_lockfile=False), dict(access_key='private-value')]:
            with self.subTest(backend_change=change):
                backend_source.write_text(json.dumps(dict(original_backend, **change)))
                self.execute(code, env, False)
        application = self.workflow_step('Prepare staging inputs and state backend', 'application.yml')
        self.assertIn('bash scripts/ci/staging.sh prepare_terraform_backend', application)
        self.assertIn('bash scripts/ci/staging.sh prepare_terraform_backend',
                      self.workflow_step('Prepare staging inputs and state backend'))

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_cleanup_rejects_durable_resources_and_wrong_staging_identity(self):
        config, env = self.workflow_environment()
        code = self.workflow_step('Check staging changes before applying them')
        prefix = 'module.environment[0].'
        plan = dict(variables={'instance_enabled': {'value': False}}, resource_changes=[
            dict(address=prefix + 'aws_lightsail_instance.staging[0]', type='aws_lightsail_instance',
                 change=dict(actions=['delete'], before=dict(name='synthetic-staging',
                     tags_all=dict(Project='BMH', Environment='staging')))),
            dict(address=prefix + 'aws_route53_record.app[0]', type='aws_route53_record',
                 change=dict(actions=['delete'], before=dict(name='staging.example.test',
                     zone_id='ZSYNTHETIC', type='A')))])
        path = self.folder / 'plan.json'
        path.write_text(json.dumps(plan))
        self.execute(code, env)
        for resource in ['aws_s3_bucket.backups[0]', 'aws_ssm_parameter.app["domain"]',
                         'aws_lightsail_instance.app[0]']:
            changed = copy.deepcopy(plan)
            changed['resource_changes'][0]['address'] = prefix + resource
            path.write_text(json.dumps(changed))
            self.execute(code, env, False)
        for actions in [['create'], ['update'], ['delete', 'create']]:
            changed = copy.deepcopy(plan)
            changed['resource_changes'][0]['change']['actions'] = actions
            path.write_text(json.dumps(changed))
            self.execute(code, env, False)
        changed = copy.deepcopy(plan)
        changed['resource_changes'][0]['change']['before']['tags_all']['Environment'] = 'prod'
        path.write_text(json.dumps(changed))
        self.execute(code, env, False)
        changed = copy.deepcopy(plan)
        changed['resource_changes'][1]['change']['before']['name'] = 'production.example.test'
        path.write_text(json.dumps(changed))
        self.execute(code, env, False)

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_enable_plan_rejects_durable_deletions_and_replacements(self):
        _, env = self.workflow_environment()
        code = self.workflow_step('Check staging changes before applying them')
        resource = dict(address='module.environment[0].aws_lightsail_instance.staging[0]',
                        type='aws_lightsail_instance', change=dict(actions=['delete', 'create'],
                        before=dict(name='synthetic-staging', tags_all=dict(Project='BMH', Environment='staging'))))
        plan = dict(variables={'instance_enabled': {'value': True}}, resource_changes=[resource])
        path = self.folder / 'plan.json'
        for actions in (['create'], ['update'], ['delete'], ['delete', 'create'], ['create', 'delete']):
            resource['change']['actions'] = actions
            path.write_text(json.dumps(plan))
            self.execute(code, env)
        for address, kind in [('aws_s3_bucket.backups[0]', 'aws_s3_bucket'),
                              ('aws_ssm_parameter.app["domain"]', 'aws_ssm_parameter'),
                              ('aws_cloudwatch_log_group.app["app"]', 'aws_cloudwatch_log_group'),
                              ('aws_lightsail_instance.app[0]', 'aws_lightsail_instance')]:
            for actions in (['delete'], ['delete', 'create'], ['create', 'delete']):
                changed = copy.deepcopy(plan)
                changed['resource_changes'][0].update(address='module.environment[0].' + address, type=kind)
                changed['resource_changes'][0]['change']['actions'] = actions
                path.write_text(json.dumps(changed))
                self.execute(code, env, False)
        for identity in (dict(name='production-server'), dict(tags_all=dict(Project='BMH', Environment='prod'))):
            changed = copy.deepcopy(plan)
            changed['resource_changes'][0]['change']['before'].update(identity)
            path.write_text(json.dumps(changed))
            self.execute(code, env, False)

    @unittest.skipUnless(yaml is not None, 'Requires PyYAML on the workflow runner')
    def test_infrastructure_operations_keep_their_own_jobs_and_guards(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/infrastructure.yml').read_text())['jobs']
        self.assertEqual(set(jobs), {'validate', 'plan', 'apply', 'expire'})
        plan = jobs['plan']
        apply = jobs['apply']
        expire = jobs['expire']
        self.assertNotIn('id-token', jobs['validate']['permissions'])
        for job in (plan, apply, expire):
            self.assertEqual(job['environment'], 'staging')
            self.assertEqual(job['concurrency'], {'group': 'staging-host', 'cancel-in-progress': False})
            self.assertIn('refs/heads/main', job['if'])
        self.assertNotIn('vars.STAGING_AWS_ROLE', expire['if'])
        application = yaml.safe_load((ROOT / '.github/workflows/application.yml').read_text())['jobs']
        self.assertEqual(application['staging']['environment'], 'staging')
        self.assertNotIn('environment', application['release_current'])
        self.assertIn('vars.STAGING_DEPLOYMENT_ENABLED', application['release_current']['if'])
        for job, before in ((plan, 'Plan staging changes'), (apply, 'Apply the saved staging plan')):
            names = [step.get('name') for step in job['steps']]
            self.assertLess(names.index('Check external parameters before provisioning'), names.index(before))
            check = next(step for step in job['steps'] if step.get('name') == 'Check external parameters before provisioning')
            self.assertIn("inputs.operation == 'Terraform: plan staging'", check['if'])
            self.assertIn("inputs.operation == 'Terraform: apply reviewed plan'", check['if'])
        credentials = next(step for step in apply['steps'] if step.get('name') == 'Set up host credentials')
        self.assertNotIn('STAGING_SECRETS', str(credentials))
        self.assertIn('--existing-parameters-only', credentials['run'])
        for job in (plan, apply, expire, application['staging']):
            for variable in ('STAGING_TFVARS', 'TF_STATE_REGION', 'TF_STATE_BUCKET', 'AWS_ROLE'):
                self.assertNotIn(variable, job['env'])
            login = next(step for step in job['steps'] if step.get('name') == 'Sign in to AWS')
            self.assertEqual(login['with']['aws-region'], '${{ env.AWS_REGION }}')
            self.assertEqual(login['with']['role-to-assume'], '${{ env.AWS_ROLE }}')
            names = [step.get('name') for step in job['steps']]
            self.assertLess(names.index('Prepare staging inputs and state backend'), names.index('Sign in to AWS'))
        self.assertFalse(any(step.get('name') == 'Apply the saved staging plan' for step in plan['steps']))
        for job in (plan, apply, expire):
            guard = next(step for step in job['steps'] if step.get('name') == 'Check staging changes before applying them')
            self.assertEqual(guard['run'], self.workflow_step('Check staging changes before applying them'))
            if job is not plan:
                names = [step.get('name') for step in job['steps']]
                self.assertLess(names.index('Check staging changes before applying them'), names.index('Apply the saved staging plan'))
        for name in ('Check the selected plan run', 'Download the reviewed plan', 'Verify the reviewed plan',
                     'Check staging changes before applying them', 'Apply the saved staging plan', 'Set up host credentials'):
            step = next(step for step in apply['steps'] if step.get('name') == name)
            self.assertIn("inputs.operation == 'Terraform: apply reviewed plan'", step['if'])
        self.assertFalse(any(step.get('name') == 'Plan staging changes' for step in apply['steps']))
        self.assertIn("inputs.operation == 'Ansible: configure staging'", apply['if'])
        require_host = next(step for step in apply['steps'] if step.get('name') == 'Require an active host for configure-only runs')
        self.assertIn("inputs.operation == 'Ansible: configure staging'", require_host['if'])
        for name in ('Install Terraform', 'Initialize staging state', 'Plan staging changes',
                     'Check staging changes before applying them', 'Apply the saved staging plan'):
            step = next(step for step in expire['steps'] if step.get('name') == name)
            self.assertIn("steps.expiry.outputs.cleanup_due == 'true'", step['if'])

    def terraform_fixture(self, env):
        import sys
        tools = self.folder / 'bin'
        tools.mkdir(exist_ok=True)
        executable = tools / 'terraform'
        executable.write_text('#!' + sys.executable + '\n' +
            'import os\nfrom pathlib import Path\nprint(Path(os.environ["TF_FIXTURE"]).read_text())\n')
        executable.chmod(0o755)
        return dict(env, PATH=str(tools) + ':' + env['PATH'], TF_FIXTURE=str(self.folder / 'terraform.json'))

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_deployment_rejects_expired_or_mismatched_hosts(self):
        config, env = self.workflow_environment()
        env = self.terraform_fixture(env)
        code = self.staging_command('validate_staging_instance')
        for name, workflow in [('Read the provisioned staging host', 'infrastructure.yml'),
                               ('Read the commissioned staging instance', 'application.yml')]:
            self.assertIn('bash scripts/ci/staging.sh validate_staging_instance', self.workflow_step(name, workflow))
        expires = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        host = dict(bmh_environment='staging', bmh_account_id='000000000000',
                    bmh_region='us-east-1', bmh_enable_backups=False, bmh_enable_backup_monitoring=False)
        outputs = dict(instance_enabled=dict(value=True), staging_expires_at=dict(value=expires),
                       host_configuration=dict(value=host), instance_name=dict(value='synthetic-staging'),
                       domain=dict(value='staging.example.test'))
        fixture = self.folder / 'terraform.json'
        fixture.write_text(json.dumps(outputs))
        self.execute(code, env)
        self.assertIn('active=true', (self.folder / 'output').read_text())
        for change in [dict(bmh_environment='prod'), dict(bmh_account_id='111111111111'),
                       dict(bmh_enable_backup_monitoring=True)]:
            changed = copy.deepcopy(outputs)
            changed['host_configuration']['value'].update(change)
            fixture.write_text(json.dumps(changed))
            self.execute(code, env, False)
        changed = copy.deepcopy(outputs)
        changed['staging_expires_at']['value'] = '2000-01-01T00:00:00Z'
        fixture.write_text(json.dumps(changed))
        self.execute(code, env, False)
        fixture.write_text('{}')
        self.execute(code, env)
        self.assertTrue((self.folder / 'output').read_text().endswith('active=false\n'))

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_reviewed_plan_rejects_tampering_and_expiry(self):
        import hashlib
        _, env = self.workflow_environment()
        self.execute(self.staging_command('prepare_terraform_backend'), env)
        env = self.terraform_fixture(env)
        report = self.folder / 'test-artifacts/staging-plan'
        report.mkdir(parents=True)
        (report / 'staging.tfplan').write_bytes(b'synthetic saved plan')
        configuration = ((self.folder / 'staging-inputs.json').read_bytes() +
                         (Path(env['TF_DIR']) / 'backend.hcl').read_bytes())
        metadata = dict(revision=env['GITHUB_SHA'], run=env['PLAN_RUN'],
                        configuration=hashlib.sha256(configuration).hexdigest(),
                        sha256=hashlib.sha256(b'synthetic saved plan').hexdigest())
        (report / 'metadata.json').write_text(json.dumps(metadata))
        expires = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        fixture = self.folder / 'terraform.json'
        fixture.write_text(json.dumps(dict(variables=dict(instance_enabled=dict(value=True),
                                                        staging_expires_at=dict(value=expires)))))
        code = self.workflow_step('Verify the reviewed plan')
        self.execute(code, dict(env, GITHUB_WORKSPACE=str(self.folder)))
        for key, value in [('revision', 'b' * 40), ('run', '456'), ('configuration', 'changed'), ('sha256', 'changed')]:
            (report / 'metadata.json').write_text(json.dumps(dict(metadata, **{key: value})))
            self.execute(code, dict(env, GITHUB_WORKSPACE=str(self.folder)), False)
        (report / 'metadata.json').write_text(json.dumps(metadata))
        fixture.write_text(json.dumps(dict(variables=dict(instance_enabled=dict(value=True),
                                                        staging_expires_at=dict(value='2000-01-01T00:00:00Z')))))
        self.execute(code, dict(env, GITHUB_WORKSPACE=str(self.folder)), False)

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_plan_run_must_be_successful_infrastructure_from_this_main_commit(self):
        import sys
        _, env = self.workflow_environment()
        tools = self.folder / 'bin'
        tools.mkdir()
        gh = tools / 'gh'
        gh.write_text('#!' + sys.executable + '\n' +
                      'import os\nprint(os.environ["GH_FIXTURE"])\n')
        gh.chmod(0o755)
        env['PATH'] = str(tools) + ':' + env['PATH']
        data = dict(conclusion='success', head_branch='main', head_sha=env['GITHUB_SHA'],
                    event='workflow_dispatch', path='.github/workflows/infrastructure.yml')
        code = self.workflow_step('Check the selected plan run')
        self.execute(code, dict(env, GH_FIXTURE=json.dumps(data)))
        for change in [dict(conclusion='failure'), dict(head_branch='feature'),
                       dict(head_sha='b' * 40), dict(event='pull_request'),
                       dict(path='.github/workflows/application.yml')]:
            self.execute(code, dict(env, GH_FIXTURE=json.dumps(dict(data, **change))), False)

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_expiry_check_distinguishes_missing_state_from_access_denied(self):
        import sys
        _, env = self.workflow_environment()
        tools = self.folder / 'bin'
        tools.mkdir()
        aws = tools / 'aws'
        aws.write_text('#!' + sys.executable + '\n' +
            'import os,sys\nfrom pathlib import Path\n' +
            'mode=os.environ["AWS_FIXTURE"]\n' +
            'if mode in ("missing", "denied"):\n' +
            '    print("(NoSuchKey)" if mode == "missing" else "(AccessDenied)", file=sys.stderr)\n' +
            '    sys.exit(1)\n' +
            'Path(sys.argv[-1]).write_text(mode)\n')
        aws.chmod(0o755)
        env['PATH'] = str(tools) + ':' + env['PATH']
        code = self.workflow_step('Check whether staging has expired')
        for mode, due in [('missing', False),
                          (json.dumps({'outputs': {'instance_enabled': {'value': False}}}), False),
                          (json.dumps({'outputs': {'instance_enabled': {'value': True},
                              'staging_expires_at': {'value': '2000-01-01T00:00:00Z'}}}), True)]:
            self.execute(code, dict(env, AWS_FIXTURE=mode))
            self.assertTrue((self.folder / 'output').read_text().endswith(
                'cleanup_due=' + str(due).lower() + '\n'))
            self.assertFalse((self.folder / 'staging-state.json').exists())
        self.execute(code, dict(env, AWS_FIXTURE='denied'), False)

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_release_input_rejects_wrong_repository_or_commit(self):
        _, env = self.workflow_environment()
        (self.folder / 'configuration.json').write_text('{}')
        code = self.workflow_step('Prepare the selected release', 'application.yml')
        env.update(APP_REVISION=env['GITHUB_SHA'], GITHUB_REPOSITORY='Example/App',
                   APP_IMAGE='ghcr.io/example/app@sha256:' + 'c' * 64,
                   NGINX_IMAGE='ghcr.io/example/app-nginx@sha256:' + 'd' * 64)
        self.execute(code, env)
        release = json.loads((self.folder / 'release.json').read_text())
        self.assertEqual(release['bmh_image'], env['APP_IMAGE'])
        self.assertEqual(release['bmh_commit'], env['GITHUB_SHA'])
        for change in [dict(APP_REVISION='b' * 40),
                       dict(APP_IMAGE='ghcr.io/other/app@sha256:' + 'c' * 64),
                       dict(APP_IMAGE='ghcr.io/example/app:latest')]:
            self.execute(code, dict(env, **change), False)

    @unittest.skipUnless(WORKFLOW_TOOLS, 'Requires PyYAML and jq on the workflow runner')
    def test_superseded_deployments_skip_but_api_failures_block(self):
        tools = self.folder / 'bin'
        tools.mkdir()
        gh = tools / 'gh'
        gh.write_text('#!/bin/sh\n[ "${API_FAILURE:-}" != 1 ] || exit 1\nprintf "%s\\n" "$REMOTE_SHA"\n')
        gh.chmod(0o755)
        _, env = self.workflow_environment()
        output = self.folder / 'output'
        env.update(PATH=str(tools) + os.pathsep + env['PATH'], APP_REVISION=env['GITHUB_SHA'],
                   GITHUB_REPOSITORY='synthetic-owner/synthetic-repo', GITHUB_OUTPUT=str(output))
        for name in ('Check whether the release is current', 'Check the release before deployment'):
            code = self.workflow_step(name, 'application.yml')
            for revision, expected in [(env['GITHUB_SHA'], 'true'), ('b' * 40, 'false')]:
                output.unlink(missing_ok=True)
                result = self.execute(code, dict(env, REMOTE_SHA=revision))
                self.assertEqual(output.read_text().strip(), 'deploy=' + expected)
                if expected == 'false':
                    self.assertIn('::notice::', result.stdout)
            for change in (dict(API_FAILURE='1'), dict(REMOTE_SHA='invalid-response')):
                output.unlink(missing_ok=True)
                self.execute(code, dict(dict(env, REMOTE_SHA=env['GITHUB_SHA']), **change), False)
                self.assertFalse(output.exists())
        import yaml
        jobs = yaml.safe_load((ROOT / '.github/workflows/application.yml').read_text())['jobs']
        job = jobs['staging']
        self.assertIn("needs.release_current.outputs.deploy == 'true'", job['if'])
        self.assertEqual(set(job['needs']), {'release', 'release_current'})
        self.assertEqual(jobs['release_current']['needs'], 'release')
        self.assertNotIn('id-token', jobs['release_current']['permissions'])
        deploy = next(step for step in job['steps'] if step.get('name') == 'Deploy the staging release')
        acceptance = next(step for step in job['steps'] if step.get('name') == 'Check staging HTTPS, assets and deployed version')
        for step in (deploy, acceptance):
            self.assertIn("steps.deploy_ready.outputs.deploy == 'true'", step['if'])

    @unittest.skipUnless(yaml is not None, 'Requires PyYAML on the workflow runner')
    def test_excluded_resource_tests_have_a_pr_execution_command(self):
        """A resource marker must never remove a module from every required job."""
        import ast
        import configparser
        import re
        import shlex

        application = yaml.safe_load((ROOT / '.github/workflows/application.yml').read_text())['jobs']
        infrastructure = yaml.safe_load((ROOT / '.github/workflows/infrastructure.yml').read_text())['jobs']
        required = set(application['checks']['needs']) - {'changes'}
        self.assertEqual(required, {'unit', 'integration', 'recovery', 'visual', 'infrastructure'})
        parser = configparser.ConfigParser()
        parser.read(ROOT / 'pytest.ini')
        self.assertIn('--strict-markers', parser['pytest']['addopts'])
        registered = {line.split(':', 1)[0].strip() for line in parser['pytest']['markers'].splitlines()
                      if line.strip().startswith('needs_')}
        source = next(step['run'] for step in application['unit']['steps']
                      if step.get('name') == 'Run Python unit and Flask tests')
        self.assertEqual(set(re.findall(r'needs_\w+', source)), registered)

        # Read the actual PR commands, including the browser command supplied by Compose.
        commands = [step['run'] for name in required - {'infrastructure'}
                    for step in application[name].get('steps', []) if 'run' in step]
        commands += [step['run'] for step in infrastructure['validate']['steps'] if 'run' in step]
        compose = yaml.safe_load((ROOT / 'docker-compose.test.yml').read_text())
        if any('docker compose run --rm --no-deps browser' in command for command in commands):
            commands.append(shlex.join(compose['services']['browser']['command']))
        routes = []
        for command in commands:
            for line in command.replace('\\\n', ' ').splitlines():
                if not re.search(r'-m (pytest|unittest)\b', line):
                    continue
                tokens = shlex.split(line, comments=True)
                runner = next(index for index in range(len(tokens) - 1)
                              if tokens[index] == '-m' and tokens[index + 1] in ('pytest', 'unittest'))
                arguments = tokens[runner + 2:]
                selection = arguments[arguments.index('-m') + 1] if '-m' in arguments else None
                # Only positive group selection or a whole-module run covers an excluded module.
                if selection is not None and selection not in registered:
                    continue
                paths = [arg for arg in arguments if arg.startswith('tests/') and '::' not in arg]
                paths += [arg.replace('.', '/') + '.py' for arg in arguments if arg.startswith('tests.')]
                routes.append((selection, paths))

        for path in sorted((ROOT / 'tests').rglob('test_*.py')):
            tree = ast.parse(path.read_text(), filename=str(path))
            markers = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                       and isinstance(node.value, ast.Attribute) and node.value.attr == 'mark'
                       and node.attr.startswith('needs_')}
            relative = path.relative_to(ROOT).as_posix()
            for marker in markers:
                with self.subTest(module=relative, marker=marker):
                    self.assertIn(marker, registered)
                    self.assertTrue(any(selection in (None, marker) and any(
                        relative == target or relative.startswith(target.rstrip('/') + '/') for target in paths)
                        for selection, paths in routes),
                        f'{relative} is excluded by {marker}, but no required PR command runs it')

    @unittest.skipUnless(yaml is not None, 'Requires PyYAML on the workflow runner')
    def test_compose_settings_stay_out_of_host_recovery(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/application.yml').read_text())['jobs']
        compose_keys = {'COMPOSE_FILE', 'COMPOSE_PROJECT_NAME', 'COMPOSE_ENV_FILES'}
        for name in ('unit', 'recovery'):
            job = jobs[name]
            self.assertFalse(compose_keys.intersection(job.get('env', {})))
            for step in job['steps']:
                self.assertFalse(compose_keys.intersection(step.get('env', {})))
        action = yaml.safe_load((ROOT / '.github/actions/build-images/action.yml').read_text())
        for step in action['runs']['steps']:
            self.assertFalse(compose_keys.intersection(step.get('env', {})))
            if '$GITHUB_ENV' in step.get('run', ''):
                self.assertEqual(step['name'], 'Load runtime versions')
        dev = next(step for step in action['runs']['steps']
                   if step.get('with', {}).get('target') == 'dev')
        self.assertNotIn('BMH_VERSION', dev['with']['build-args'])
