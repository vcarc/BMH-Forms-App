"""Staging plan integrity and commissioning guards; no AWS calls."""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('infra_pipeline', ROOT / 'infra/pipeline.py')
pipeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipeline)


class TestStagingPipeline(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='bmh-pipeline-test-')
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.config = dict(aws_account_id='000000000000', manage_environment=True,
            host_user_name='bmh-app-staging', instance_name='synthetic-staging',
            dns_record=dict(zone_id='ZSYNTHETIC', name='staging.example.test'),
            app_parameters=dict(domain='staging.example.test'))
        self.env = dict(STAGING_TFVARS=json.dumps(self.config),
            AWS_ROLE='arn:aws:iam::000000000000:role/bmh-github-staging',
            TF_STATE_BUCKET='synthetic-state', GITHUB_SHA='a' * 40, OPERATION='plan',
            GITHUB_REPOSITORY='example/app', GITHUB_RUN_ID='123', PLAN_RUN='123')
        context = patch.dict(os.environ, self.env)
        context.start()
        self.addCleanup(context.stop)
        for name in ('STAGING', 'PLAN'):
            context = patch.object(pipeline, name, self.folder)
            context.start()
            self.addCleanup(context.stop)

    def test_staging_backend_and_private_inputs(self):
        pipeline.configure()
        backend = (self.folder / 'backend.hcl').read_text()
        self.assertIn('key = "bmh/staging/terraform.tfstate"', backend)
        self.assertIn('use_lockfile = true', backend)
        self.assertEqual((self.folder / 'terraform.tfvars.json').stat().st_mode & 0o777, 0o600)
        self.assertNotIn('production', backend)

    def test_reject_wrong_role_disabled_environment_secret_values_and_domain(self):
        for values in [dict(manage_environment=False), dict(secret_values={'password': 'synthetic'}),
                       dict(secret_versions={'db-password': 1}), dict(host_user_name='bmh-app-prod'),
                       dict(app_parameters={'domain': 'production.example.test'})]:
            with self.subTest(values=values), patch.dict(os.environ,
                    STAGING_TFVARS=json.dumps(dict(self.config, **values))):
                with self.assertRaises(ValueError):
                    pipeline.configuration()
        with patch.dict(os.environ, AWS_ROLE='arn:aws:iam::000000000000:role/admin'):
            with self.assertRaises(ValueError):
                pipeline.configuration()

    def test_saved_plan_rejects_changed_bytes_commit_config_and_run(self):
        plan = self.folder / 'staging.tfplan'
        plan.write_bytes(b'synthetic saved plan')
        pipeline.configure()
        pipeline.record_plan()
        pipeline.check_plan()
        for key, value in [('GITHUB_SHA', 'b' * 40), ('PLAN_RUN', '456'),
                           ('TF_STATE_BUCKET', 'different-state')]:
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                with self.assertRaises(ValueError):
                    pipeline.check_plan()
        plan.write_bytes(b'replaced plan')
        with self.assertRaises(ValueError):
            pipeline.check_plan()

    def lifecycle_outputs(self, expired=False):
        stamp = (pipeline.now() + timedelta(hours=-1 if expired else 1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        return dict(instance_enabled=dict(value=True), staging_expires_at=dict(value=stamp))

    def cleanup_plan(self):
        prefix = 'module.environment[0].'
        return dict(variables={'instance_enabled': {'value': False}}, resource_changes=[
            dict(address=prefix + 'aws_lightsail_instance.staging[0]', type='aws_lightsail_instance',
                 change=dict(actions=['delete'], before=dict(name='synthetic-staging',
                     tags_all={'Project': 'BMH', 'Environment': 'staging'}))),
            dict(address=prefix + 'aws_route53_record.app[0]', type='aws_route53_record',
                 change=dict(actions=['delete'], before=dict(name='staging.example.test',
                     zone_id='ZSYNTHETIC', type='A'))),
        ])

    def test_creation_deadline_and_inactive_inputs(self):
        fixed = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
        with patch.object(pipeline, 'now', return_value=fixed), patch.dict(os.environ, STAGING_HOURS='8'):
            pipeline.configure()
        values = json.loads((self.folder / 'terraform.tfvars.json').read_text())
        self.assertTrue(values['instance_enabled'])
        self.assertEqual(values['staging_expires_at'], '2030-01-01T20:00:00Z')
        with patch.dict(os.environ, OPERATION='cleanup'):
            pipeline.configure()
        values = json.loads((self.folder / 'terraform.tfvars.json').read_text())
        self.assertFalse(values['instance_enabled'])
        self.assertIsNone(values['staging_expires_at'])
        with patch.dict(os.environ, STAGING_HOURS='999'):
            with self.assertRaises(ValueError):
                pipeline.configure()

    def test_expired_plan_cannot_create_an_unbounded_server(self):
        (self.folder / 'staging.tfplan').write_bytes(b'synthetic plan')
        pipeline.configure()
        pipeline.record_plan()
        with patch.object(pipeline, 'now', return_value=pipeline.now() + timedelta(days=2)):
            with self.assertRaisesRegex(ValueError, 'expired'):
                pipeline.check_plan()

    def test_cleanup_guard_accepts_only_owned_transient_deletions(self):
        import copy
        accepted = self.cleanup_plan()
        bad = []
        for changes in [dict(address='module.environment[0].aws_s3_bucket.backups[0]'),
                        dict(address='module.environment[0].aws_ssm_parameter.app["domain"]'),
                        dict(address='module.environment[0].aws_lightsail_instance.app[0]')]:
            item = copy.deepcopy(accepted)
            item['resource_changes'][0].update(changes)
            bad.append(item)
        for actions in [['create'], ['update'], ['delete', 'create']]:
            item = copy.deepcopy(accepted)
            item['resource_changes'][0]['change']['actions'] = actions
            bad.append(item)
        for key, value in [('name', 'synthetic-production'), ('tags_all', {'Project': 'BMH', 'Environment': 'prod'})]:
            item = copy.deepcopy(accepted)
            item['resource_changes'][0]['change']['before'][key] = value
            bad.append(item)
        item = copy.deepcopy(accepted)
        item['resource_changes'][1]['change']['before']['name'] = 'production.example.test'
        bad.append(item)
        for plan in [accepted] + bad:
            with self.subTest(plan=plan), patch.object(pipeline, 'command', return_value=json.dumps(plan)):
                if plan is accepted:
                    pipeline.validate_cleanup_plan()
                else:
                    with self.assertRaises(ValueError):
                        pipeline.validate_cleanup_plan()

    def test_expiry_and_cleanup_are_idempotent_and_do_not_delete_early(self):
        self.assertFalse(pipeline.is_due({}))
        self.assertFalse(pipeline.is_due(self.lifecycle_outputs()))
        self.assertTrue(pipeline.is_due(self.lifecycle_outputs(expired=True)))
        for outputs in [{}, self.lifecycle_outputs()]:
            with patch.dict(os.environ, OPERATION='expire'), patch.object(pipeline, 'read_outputs', return_value=outputs), patch.object(pipeline.subprocess, 'run') as run:
                pipeline.cleanup()
                run.assert_not_called()

    def test_expired_cleanup_validates_plan_before_apply(self):
        with patch.dict(os.environ, OPERATION='expire'), patch.object(pipeline, 'read_outputs', return_value=self.lifecycle_outputs(expired=True)), patch.object(pipeline, 'state_outputs'), patch.object(pipeline.subprocess, 'run') as run:
            with patch.object(pipeline, 'validate_cleanup_plan', side_effect=ValueError('unsafe change')):
                with self.assertRaises(ValueError):
                    pipeline.cleanup()
                self.assertEqual(run.call_count, 1)
                self.assertIn('plan', run.call_args.args[0])
            run.reset_mock()
            with patch.object(pipeline, 'validate_cleanup_plan'):
                pipeline.cleanup()
                self.assertEqual([call.args[0][2] for call in run.call_args_list], ['plan', 'apply'])

    def test_scheduled_idle_check_reads_only_private_state_and_cleans_local_copy(self):
        from subprocess import CompletedProcess
        paths = []
        def aws(*args, **kwargs):
            argv = args[0]
            self.assertEqual(argv[:3], ['aws', 's3api', 'get-object'])
            self.assertIn('bmh/staging/terraform.tfstate', argv)
            path = Path(argv[-1])
            paths.append(path)
            path.write_text(json.dumps({'outputs': self.lifecycle_outputs(expired=True)}))
            return CompletedProcess(argv, 0, '', '')
        with patch.dict(os.environ, GITHUB_OUTPUT=str(self.folder / 'output')), patch.object(pipeline.subprocess, 'run', side_effect=aws):
            pipeline.check_expiry()
        self.assertEqual((self.folder / 'output').read_text(), 'cleanup_due=true\n')
        self.assertTrue(all(not path.exists() for path in paths))

    def test_missing_state_is_idle_but_access_denied_fails(self):
        from subprocess import CompletedProcess
        with patch.dict(os.environ, GITHUB_OUTPUT=str(self.folder / 'output')):
            for message in ['(NoSuchKey)', '(AccessDenied)']:
                with patch.object(pipeline.subprocess, 'run', return_value=CompletedProcess([], 1, '', message)):
                    if message == '(NoSuchKey)':
                        pipeline.check_expiry()
                        self.assertEqual((self.folder / 'output').read_text(), 'cleanup_due=false\n')
                    else:
                        with self.assertRaises(ValueError):
                            pipeline.check_expiry()

    def test_idle_deployment_skips_and_expired_deployment_is_rejected(self):
        with patch.dict(os.environ, GITHUB_OUTPUT=str(self.folder / 'output')):
            with patch.object(pipeline, 'read_outputs', return_value={}):
                pipeline.deployment_target()
            self.assertEqual((self.folder / 'output').read_text(), 'active=false\n')
            with patch.object(pipeline, 'read_outputs', return_value=self.lifecycle_outputs(expired=True)):
                with self.assertRaises(ValueError):
                    pipeline.deployment_target()

    def test_plan_run_must_be_successful_main_infrastructure_run(self):
        data = dict(conclusion='success', head_branch='main', head_sha='a' * 40,
                    event='workflow_dispatch', path='.github/workflows/infrastructure.yml')
        with patch.dict(os.environ, GH_TOKEN='synthetic-token'):
            for change in [{}, dict(conclusion='failure'), dict(head_branch='feature'),
                           dict(head_sha='b' * 40), dict(event='pull_request'),
                           dict(path='.github/workflows/other.yml')]:
                with self.subTest(change=change), patch.object(pipeline.urllib.request, 'urlopen') as fetch:
                    fetch.return_value.__enter__.return_value.read.return_value = json.dumps(dict(data, **change))
                    if change:
                        with self.assertRaises(ValueError):
                            pipeline.check_plan_run()
                    else:
                        pipeline.check_plan_run()

    def test_certificate_cache_is_encrypted_and_limited_to_staging(self):
        import io
        from subprocess import CompletedProcess
        from unittest.mock import MagicMock
        client = MagicMock()
        boto = MagicMock()
        boto.client.return_value = client
        client.get_object.return_value = {'Body': io.BytesIO(b'synthetic archive')}
        client.list_objects_v2.return_value = {'Contents': [{'Key': 'bmh/staging/certificates/staging.example.test.tar.gz'}]}
        with patch.dict('sys.modules', boto3=boto), patch.dict(os.environ, BMH_SSH_CONFIG='/tmp/test-ssh'), patch.object(pipeline.subprocess, 'run', return_value=CompletedProcess([], 0, b'synthetic archive', b'')) as run:
            pipeline.certificate_cache('restore', 'staging.example.test')
            self.assertEqual(run.call_args.kwargs['input'], b'synthetic archive')
            pipeline.certificate_cache('save', 'staging.example.test')
        options = client.put_object.call_args.kwargs
        self.assertEqual(options['Key'], 'bmh/staging/certificates/staging.example.test.tar.gz')
        self.assertEqual(options['ServerSideEncryption'], 'AES256')
        self.assertEqual(options['Bucket'], 'synthetic-state')

    def test_certificate_archive_restores_symlinks_permissions_and_rejects_traversal(self):
        import io
        import subprocess
        import sys
        import tarfile
        destination = self.folder / 'app/nginx/ssl'
        program = pipeline.CERTIFICATES.replace('/opt/bmh-forms-app/nginx/ssl', str(destination)).replace("pwd.getpwnam('ubuntu')", 'pwd.getpwuid(os.getuid())')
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

    def test_missing_certificate_cache_needs_no_download_or_ssh(self):
        from unittest.mock import MagicMock
        boto = MagicMock()
        boto.client.return_value.list_objects_v2.return_value = {}
        with patch.dict('sys.modules', boto3=boto), patch.dict(os.environ, BMH_SSH_CONFIG='/tmp/test-ssh'), patch.object(pipeline.subprocess, 'run') as run:
            pipeline.certificate_cache('restore', 'staging.example.test')
        run.assert_not_called()
        boto.client.return_value.get_object.assert_not_called()

    def test_no_managed_certificate_is_not_cached(self):
        from subprocess import CompletedProcess
        from unittest.mock import MagicMock
        boto = MagicMock()
        with patch.dict('sys.modules', boto3=boto), patch.dict(os.environ, BMH_SSH_CONFIG='/tmp/test-ssh'), patch.object(pipeline.subprocess, 'run', return_value=CompletedProcess([], 3, b'', b'')):
            pipeline.certificate_cache('save', 'staging.example.test')
        boto.client.return_value.put_object.assert_not_called()

    def test_host_readiness_retries_then_waits_for_cloud_init(self):
        from subprocess import CompletedProcess
        with patch.dict(os.environ, BMH_SSH_CONFIG='/tmp/synthetic-ssh-config'), patch.object(pipeline.time, 'sleep'), patch.object(pipeline.subprocess, 'run') as run:
            run.side_effect = [CompletedProcess([], 255), CompletedProcess([], 0), CompletedProcess([], 0)]
            pipeline.wait_for_host()
            self.assertEqual(run.call_count, 3)
            self.assertEqual(run.call_args_list[-1].args[0][-1], 'cloud-init status --wait')

    def test_deployment_rejects_wrong_state_before_credentials(self):
        host = dict(bmh_environment='prod', bmh_account_id='000000000000',
                    bmh_enable_backups=False, bmh_enable_backup_monitoring=False)
        outputs = dict(host_configuration=dict(value=host),
                       domain=dict(value='staging.example.test'), instance_name=dict(value='synthetic-staging'))
        with patch.object(pipeline, 'command', return_value=json.dumps(outputs)), patch.object(pipeline.subprocess, 'run') as run:
            with patch.dict(os.environ, BMH_SSH_ENVIRONMENT='staging'):
                with self.assertRaises(ValueError):
                    pipeline.deploy()
            run.assert_not_called()

    def test_deployment_passes_secrets_on_stdin_and_uses_applied_features(self):
        host = dict(bmh_environment='staging', bmh_account_id='000000000000',
            bmh_ssm_region='sa-east-1', bmh_enable_backups=False, bmh_enable_backup_monitoring=False)
        outputs = dict(host_configuration=dict(value=host), domain=dict(value='staging.example.test'),
            instance_name=dict(value='synthetic-staging'), backup_user_name=dict(value=None))
        with patch.object(pipeline, 'command', return_value=json.dumps(outputs)), patch.object(pipeline, 'wait_for_host'), patch.object(pipeline, 'certificate_cache'), patch.object(pipeline.subprocess, 'run') as run:
            with patch.dict(os.environ, BMH_SSH_ENVIRONMENT='staging', APP_IMAGE='ghcr.io/example/app@sha256:' + 'c' * 64,
                            APP_REVISION='a' * 40, STAGING_SECRETS='{"mail-password":"synthetic-password"}'):
                pipeline.deploy()
            self.assertEqual(run.call_count, 3)
            setup = run.call_args_list[0]
            self.assertEqual(json.loads(setup.kwargs['input']), {'mail-password': 'synthetic-password'})
            self.assertNotIn('synthetic-password', ' '.join(setup.args[0]))
            self.assertNotIn('--backup-user', setup.args[0])
            self.assertEqual(run.call_args_list[-1].args[0][-3:], ['https://staging.example.test', '--revision', 'a' * 40])


if __name__ == '__main__':
    unittest.main()
