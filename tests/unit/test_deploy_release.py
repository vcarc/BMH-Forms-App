"""Exercise the real release coordinator against isolated Docker/Compose doubles."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

FAKE = r'''import json, os, sys
from pathlib import Path
import re
args=sys.argv[2:]; tool=sys.argv[1]; root=Path.cwd()
state=json.loads((root/'state.json').read_text())
with (root/'calls.jsonl').open('a') as log: log.write(json.dumps([tool,*args])+'\n')
def finish(code=0):
    (root/'state.json').write_text(json.dumps(state)); sys.exit(code)
def operation(name):
    state.setdefault('counts',{})[name]=state.get('counts',{}).get(name,0)+1
    faults=state.get('faults',{}).get(name,[])
    code=faults.pop(0) if faults else 0
    if code:
        print('Injected '+name+' failure',file=sys.stderr)
        finish(code)
if tool=='curl':
    served=state.get('live_release','a')
    if os.getenv('BMH_ROUTE_MISMATCH')=='1': served='unexpected'
    if state.get('probe_fail_after_cutover') and served!='a': finish(17)
    Path(args[args.index('-D')+1]).write_text('HTTP/1.1 200 OK\r\nX-BMH-Release: '+served+'\r\n')
elif tool=='docker':
    if args[0]=='inspect':
        name=args[-1]
        if 'Health.Status' in args[2]:
            print('unhealthy' if state.get('unhealthy_scheduler')==state.get('scheduler_image') else 'healthy')
        elif name in state['containers']: print(name)
        else: finish(1)
    elif args[0]=='ps':
        if state.get('list_fail'): finish(17)
        for name,c in state['containers'].items():
            if c.get('managed') and ('-aq' in args or c['running']): print(name)
    elif args[0]=='stop':
        name=args[-1]
        if state.get('stop_fail')==name: finish(17)
        state['containers'][name]['running']=False
    elif args[0]=='start': state['containers'][args[-1]]['running']=True
    elif args[0]=='rm': state['containers'].pop(args[-1],None)
    elif args[:2]==['image','inspect']: finish(0 if args[-1] in state['images'] else 1)
    elif args[:2]==['image','ls']: print('\n'.join(state['images']))
    elif args[:2]==['image','rm']:
        if args[-1] in state['images']: state['images'].remove(args[-1])
    elif args[:2]==['buildx','build']: state['images'].append(args[args.index('-t')+1])
    elif args[0]=='exec' and state.get('readiness_fail')==args[1]: finish(17)
elif tool=='compose':
    args=args[2:]
    if args[:2]==['ps','-q']:
        if args[-1]=='scheduler': print('scheduler')
        else:
            for name,c in state['containers'].items():
                if c.get('legacy') and c['running']: print(name)
    elif args[:2]==['run','-d']:
        name=args[args.index('--name')+1]
        state['containers'][name]={'running':True,'managed':True}
        running=sum(c['running'] and (c.get('managed') or c.get('legacy',False)) for c in state['containers'].values())
        state['peak_running']=max(state.get('peak_running',0),running)
    elif args[:1]==['up'] and args[-1]=='scheduler':
        image=os.getenv('BMH_APP_IMAGE')
        state.setdefault('scheduler_history',[]).append(image)
        state['scheduler_image']=image
        operation('scheduler_up')
    elif args[-3:]==['nginx','nginx','-t']:
        if state.get('counts',{}).get('nginx_test',0): (root/'recovering').touch()
        operation('nginx_test')
    elif args[-3:]==['nginx','-s','reload']:
        operation('nginx_reload')
        route=(root/'.deploy/routing/active.conf').read_text()
        match=re.search(r'default ([a-z0-9_-]+);',route)
        state['live_release']=match.group(1) if match else 'a'
        (root/'reloaded').touch()
finish()
'''


class TestDeployRelease(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory(prefix='bmh-release-coordinator-')
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        (self.root/'scripts/lib').mkdir(parents=True)
        shutil.copy(ROOT/'scripts/deploy_release.sh',self.root/'scripts/deploy_release.sh')
        (self.root/'scripts/run_migrations_safe.sh').write_text('exit 0\n')
        (self.root/'fake.py').write_text(FAKE)
        (self.root/'scripts/lib/production.sh').write_text('''
release_deployment_lock() { if [ ! -e "$1/lock/retain" ]; then rm -f "$1/lock/pid"; rmdir "$1/lock"; fi; }
refresh_installed_backup_units() { echo refresh >> refresh-calls; return "${BMH_FAIL_BACKUP_REFRESH:-0}"; }
load_production_secrets() { export DOMAIN=synthetic.invalid; }
compose() {
    if [[ "$*" == *"exec -T nginx ps -o args" ]]; then
        if [[ "${BMH_DRAIN_BUSY:-}" = all || ( "${BMH_DRAIN_BUSY:-}" = after && -f reloaded ) || ( "${BMH_RECOVERY_DRAIN_BUSY:-}" = 1 && -f recovering ) ]]; then
            echo 'nginx: worker process is shutting down'
        else echo 'nginx: worker process'; fi
    else "$TEST_PYTHON" fake.py compose "$@"; fi
}
docker() { "$TEST_PYTHON" fake.py docker "$@"; }
assert_release_memory() { :; }
assert_release_disk() { :; }
prepare_release_builder() { :; }
finish_release_build() { :; }
sleep() { :; }
curl() { "$TEST_PYTHON" fake.py curl "$@"; }
''')
        (self.root/'.deploy/routing').mkdir(parents=True)
        (self.root/'.deploy/assets/a').mkdir(parents=True)
        (self.root/'.deploy/assets/p').mkdir()
        (self.root/'.deploy/active').write_text('a bmh-fixture-app:a a\n')
        (self.root/'.deploy/previous').write_text('p bmh-fixture-app:p p\n')
        (self.root/'.deploy/routing/active.conf').write_text('original route\n')
        self.state={'containers':{'a':{'running':True,'managed':True},
                                  'p':{'running':True,'managed':True},
                                  'unrelated':{'running':True,'managed':False}},
                    'images':['bmh-fixture-app:a','bmh-fixture-app:p']}
        self.save()
        self.environment=dict(os.environ,TEST_PYTHON=sys.executable,COMPOSE_PROJECT_NAME='fixture',BMH_READY_TIMEOUT='1')

    def save(self): (self.root/'state.json').write_text(json.dumps(self.state))
    def load(self): return json.loads((self.root/'state.json').read_text())
    def calls(self): return [json.loads(line) for line in (self.root/'calls.jsonl').read_text().splitlines()]
    def release(self, identity='c', mode=None, **environment):
        (self.root/'reloaded').unlink(missing_ok=True)
        (self.root/'recovering').unlink(missing_ok=True)
        return subprocess.run(['bash','scripts/deploy_release.sh',*([mode] if mode else [])],cwd=self.root,
                              env=dict(self.environment,BMH_RELEASE_ID=identity,**environment),capture_output=True,text=True,timeout=30)

    def test_inactive_app_stops_before_build_and_previous_is_retained_stopped(self):
        result=self.release()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        calls=self.calls()
        retirement=next(i for i,c in enumerate(calls) if c[:2]==['docker','stop'] and c[-1]=='p')
        build=next(i for i,c in enumerate(calls) if c[:3]==['docker','buildx','build'])
        self.assertLess(retirement,build)
        state=self.load()
        self.assertFalse(state['containers']['a']['running'])
        self.assertTrue(state['containers']['bmh-fixture-c']['running'])
        self.assertLessEqual(state['peak_running'],2)
        self.assertTrue(state['containers']['unrelated']['running'])
        self.assertIn('bmh-fixture-app:a',state['images'])
        self.assertEqual((self.root/'.deploy/previous').read_text(),'a bmh-fixture-app:a a\n')

    def test_delayed_drain_is_retired_before_following_release(self):
        result=self.release(BMH_DRAIN_BUSY='after')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        state=self.load()
        self.assertTrue(state['containers']['a']['running'])
        self.assertTrue(state['containers']['bmh-fixture-c']['running'])
        self.assertLessEqual(state['peak_running'],2)
        before=len(self.calls())
        result=self.release('d')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        calls=self.calls()[before:]
        retirement=next(i for i,c in enumerate(calls) if c[:2]==['docker','stop'] and c[-1]=='a')
        build=next(i for i,c in enumerate(calls) if c[:3]==['docker','buildx','build'])
        self.assertLess(retirement,build)
        self.assertFalse(self.load()['containers']['bmh-fixture-c']['running'])
        self.assertLessEqual(self.load()['peak_running'],2)

    def test_unfinished_drain_or_retirement_error_blocks_new_build(self):
        for failure in ('drain','stop','listing'):
            with self.subTest(failure=failure):
                self.state['stop_fail']='p' if failure=='stop' else None
                self.state['list_fail']=failure=='listing'
                self.save()
                (self.root/'calls.jsonl').unlink(missing_ok=True)
                result=self.release(BMH_DRAIN_BUSY='all' if failure=='drain' else '')
                self.assertNotEqual(result.returncode,0)
                self.assertFalse(any(c[:3]==['docker','buildx','build'] for c in self.calls()))
                self.assertTrue(self.load()['containers']['a']['running'])
                self.assertEqual((self.root/'.deploy/active').read_text(),'a bmh-fixture-app:a a\n')

    def test_legacy_web_is_stopped_before_build(self):
        self.state['containers']['legacy']={'running':True,'managed':False,'legacy':True}
        self.save()
        result=self.release()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        calls=self.calls()
        stop=next(i for i,c in enumerate(calls) if c[:2]==['docker','stop'] and c[-1]=='legacy')
        build=next(i for i,c in enumerate(calls) if c[:3]==['docker','buildx','build'])
        self.assertLess(stop,build)

    def test_failed_candidate_keeps_active_app_and_removes_candidate(self):
        self.state['readiness_fail']='bmh-fixture-c'; self.save()
        result=self.release()
        self.assertNotEqual(result.returncode,0)
        state=self.load()
        self.assertTrue(state['containers']['a']['running'])
        self.assertNotIn('bmh-fixture-c',state['containers'])
        self.assertEqual((self.root/'.deploy/active').read_text(),'a bmh-fixture-app:a a\n')

    def test_uncertain_live_route_blocks_retirement_and_new_build(self):
        result=self.release(BMH_ROUTE_MISMATCH='1')
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(any(c[:2]==['docker','stop'] for c in self.calls()))
        self.assertFalse(any(c[:3]==['docker','buildx','build'] for c in self.calls()))
        self.assertTrue(self.load()['containers']['a']['running'])
        self.assertTrue(self.load()['containers']['p']['running'])

    def test_post_cutover_stop_failure_keeps_new_active_and_blocks_next_build(self):
        self.state['stop_fail']='a'; self.save()
        result=self.release()
        self.assertNotEqual(result.returncode,0)
        self.assertTrue((self.root/'.deploy/active').read_text().startswith('c '))
        self.assertTrue(self.load()['containers']['bmh-fixture-c']['running'])
        before=len(self.calls())
        result=self.release('d')
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(any(c[:3]==['docker','buildx','build'] for c in self.calls()[before:]))
        self.assertNotIn('bmh-fixture-d',self.load()['containers'])

    def test_rollback_restarts_retained_app_and_stops_replaced_app(self):
        result=self.release('p','--rollback')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        state=self.load()
        self.assertTrue(state['containers']['p']['running'])
        self.assertFalse(state['containers']['a']['running'])
        self.assertTrue(state['containers']['unrelated']['running'])
        self.assertFalse(any(c[:3]==['docker','buildx','build'] for c in self.calls()))

    def assert_old_release_preserved(self, candidate_retained=False):
        state=self.load()
        self.assertEqual((self.root/'.deploy/active').read_text(),'a bmh-fixture-app:a a\n')
        self.assertEqual((self.root/'.deploy/previous').read_text(),'p bmh-fixture-app:p p\n')
        self.assertEqual((self.root/'.deploy/routing/active.conf').read_text(),'original route\n')
        self.assertTrue(state['containers']['a']['running'])
        self.assertTrue(state['containers']['unrelated']['running'])
        self.assertFalse((self.root/'.deploy/lock').exists())
        self.assertEqual('bmh-fixture-c' in state['containers'],candidate_retained)
        self.assertEqual('bmh-fixture-app:c' in state['images'],candidate_retained)
        self.assertEqual((self.root/'.deploy/assets/c').exists(),candidate_retained)
        self.assertEqual(state['scheduler_history'][-1],'bmh-fixture-app:a')

    def test_cutover_failures_restore_route_scheduler_and_remove_candidate_after_reload(self):
        for failure in ('nginx_test','nginx_reload','probe'):
            with self.subTest(failure=failure):
                self.state['faults']={failure:[17,0]} if failure!='probe' else {}
                self.state['probe_fail_after_cutover']=failure=='probe'
                self.save()
                (self.root/'calls.jsonl').unlink(missing_ok=True)
                result=self.release()
                self.assertNotEqual(result.returncode,0)
                self.assert_old_release_preserved()
                self.assertEqual(self.load()['live_release'],'a')
                self.assertEqual(self.load()['scheduler_history'],['bmh-fixture-app:c','bmh-fixture-app:a'])
                calls=self.calls()
                reloads=[i for i,c in enumerate(calls) if c[0]=='compose' and c[-3:]==['nginx','-s','reload']]
                stopped=next(i for i,c in enumerate(calls) if c[:2]==['docker','stop'] and c[-1]=='bmh-fixture-c')
                self.assertLess(reloads[-1],stopped)
                self.assertNotIn('Release ready:',result.stdout)

    def test_scheduler_start_or_health_failure_never_switches_route(self):
        for failure in ('start','health'):
            with self.subTest(failure=failure):
                self.state['faults']={'scheduler_up':[17,0]} if failure=='start' else {}
                self.state['unhealthy_scheduler']='bmh-fixture-app:c' if failure=='health' else None
                self.save()
                (self.root/'calls.jsonl').unlink(missing_ok=True)
                result=self.release()
                self.assertNotEqual(result.returncode,0)
                self.assert_old_release_preserved()
                self.assertFalse(any(c[0]=='compose' and 'reload' in c for c in self.calls()))

    def test_failed_proxy_recovery_retains_candidate_and_its_assets(self):
        for failure in ('nginx_test','nginx_reload'):
            with self.subTest(failure=failure):
                self.state['faults']={failure:[0,17]}
                self.state['probe_fail_after_cutover']=True
                self.save()
                result=self.release()
                self.assertNotEqual(result.returncode,0)
                self.assert_old_release_preserved(candidate_retained=True)
                self.assertTrue(self.load()['containers']['bmh-fixture-c']['running'])
                self.assertEqual(self.load()['live_release'],'c')
                self.assertIn('candidate retained',result.stderr)

    def test_failed_recovery_drain_retains_candidate_after_restoring_route(self):
        self.state['probe_fail_after_cutover']=True; self.save()
        result=self.release(BMH_RECOVERY_DRAIN_BUSY='1')
        self.assertNotEqual(result.returncode,0)
        self.assert_old_release_preserved(candidate_retained=True)
        self.assertEqual(self.load()['live_release'],'a')
        self.assertTrue(self.load()['containers']['bmh-fixture-c']['running'])
        self.assertIn('candidate retained',result.stderr)

    def test_scheduler_restore_failure_is_not_reported_as_success(self):
        self.state['faults']={'scheduler_up':[0,17]}
        self.state['probe_fail_after_cutover']=True; self.save()
        result=self.release()
        self.assertNotEqual(result.returncode,0)
        self.assert_old_release_preserved()
        self.assertIn('Injected scheduler_up failure',result.stderr)
        self.assertNotIn('Release ready:',result.stdout)

    def test_rollback_scheduler_start_failure_restores_current_scheduler(self):
        self.state['faults']={'scheduler_up':[17,0]}; self.save()
        result=self.release('p','--rollback')
        self.assertNotEqual(result.returncode,0)
        state=self.load()
        self.assertEqual(state['scheduler_history'],['bmh-fixture-app:p','bmh-fixture-app:a'])
        self.assertTrue(state['containers']['a']['running'])
        self.assertFalse(state['containers']['p']['running'])
        self.assertIn('bmh-fixture-app:p',state['images'])
        self.assertEqual((self.root/'.deploy/active').read_text(),'a bmh-fixture-app:a a\n')

    def test_backup_failure_restores_scheduler_and_preserves_retained_lock(self):
        (self.root / 'scripts/run_migrations_safe.sh').write_text(
            '[ "$BMH_DEPLOY_LOCK_PID" = "$PPID" ] || exit 98\n'
            'touch .deploy/lock/retain\nexit 1\n')
        result = self.release()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.root / '.deploy/lock/retain').exists())
        self.assertEqual((self.root / '.deploy/active').read_text(), 'a bmh-fixture-app:a a\n')
        self.assertEqual(self.load()['scheduler_history'][-1], 'bmh-fixture-app:a')
        self.assertFalse(any(c[0] == 'compose' and 'scripts/init_database.py' in c and
                             '--validate-only' not in c for c in self.calls()))

    def test_successful_release_refreshes_backups_without_rolling_back_on_failure(self):
        result = self.release(BMH_FAIL_BACKUP_REFRESH='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Release ready:', result.stdout)
        self.assertIn('backup unit refresh needs attention', result.stderr)
        self.assertTrue((self.root / 'refresh-calls').exists())
        self.assertTrue((self.root / '.deploy/active').read_text().startswith('c '))
        self.assertTrue(self.load()['containers']['bmh-fixture-c']['running'])

    def test_failed_release_never_refreshes_backup_units(self):
        result = self.release(BMH_ROUTE_MISMATCH='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'refresh-calls').exists())
