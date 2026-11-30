"""infra/ansible/tasks/swap.yml against stand-in swapon, blkid, mkswap and fallocate; no real swap, and the files are in a temporary folder.

Run from the repo root with `python -m tests.infra` in a venv with infra/ansible/requirements.txt, as root.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
STUBS = {
    # The state lives in files: active (swap that is on, one path per line), signature (what the swapfile holds), log (every call).
    'swapon': '''echo "swapon $*" >> "$STATE/log"
case "$1" in --show*) cat "$STATE/active" 2>/dev/null || true ;; *) echo "$1" >> "$STATE/active" ;; esac''',
    'blkid': '''echo "blkid" >> "$STATE/log"
[ "$(cat "$STATE/blkid_rc" 2>/dev/null || echo 0)" = 0 ] || exit "$(cat "$STATE/blkid_rc")"
if [ -s "$STATE/signature" ]; then cat "$STATE/signature"; exit 0; fi
exit 2''',
    'mkswap': '''echo "mkswap $*" >> "$STATE/log"; echo swap > "$STATE/signature"''',
    'fallocate': '''echo "fallocate $*" >> "$STATE/log"; : > "$3"''',
}


class TestSwap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Like the other host tests: the Infra job runs as root, and a run that is not root fails instead of skipping.
        assert os.geteuid() == 0, 'The infrastructure tests must run as root'

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='bmh-swap-')
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        (self.folder / 'bin').mkdir()
        for name, body in STUBS.items():
            path = self.folder / 'bin' / name
            path.write_text('#!/bin/sh\n' + body + '\n')
            path.chmod(0o755)
        self.swapfile = self.folder / 'swapfile'
        self.fstab = self.folder / 'fstab'
        self.fstab.write_text('UUID=1 / ext4 defaults 0 1\n')

    def run_play(self):
        play = [{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                 'vars': {'bmh_swap_file': str(self.swapfile), 'bmh_fstab': str(self.fstab), 'bmh_swap_size_mb': 1},
                 'module_defaults': {'ansible.builtin.command': {'expand_argument_vars': False}},
                 'tasks': [{'name': 'Swap', 'ansible.builtin.import_tasks': str(ROOT / 'infra/ansible/tasks/swap.yml')}]}]
        path = self.folder / 'play.yml'
        path.write_text(yaml.safe_dump(play))
        (self.folder / 'ansible.cfg').write_text('[defaults]\n')
        env = dict(os.environ, PATH=f'{self.folder / "bin"}:{os.environ["PATH"]}', STATE=str(self.folder), ANSIBLE_CONFIG=str(self.folder / 'ansible.cfg'))
        return subprocess.run(['ansible-playbook', '-i', 'localhost,', str(path)], env=env, capture_output=True, text=True, timeout=120)

    def calls(self):
        """The stand-ins' calls without the read-only listing of the swap that is on."""
        log = self.folder / 'log'
        return [line for line in (log.read_text().splitlines() if log.exists() else []) if not line.startswith('swapon --show')]

    def ran(self, prefix):
        return any(call.startswith(prefix) for call in self.calls())

    def test_a_new_host_gets_a_swapfile_that_is_formatted_turned_on_and_kept_in_fstab(self):
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(oct(self.swapfile.stat().st_mode & 0o777), '0o600')
        self.assertTrue(self.ran('fallocate'))
        self.assertTrue(self.ran('mkswap'))
        self.assertTrue(self.ran(f'swapon {self.swapfile}'))
        self.assertIn(f'{self.swapfile} none swap sw 0 0', self.fstab.read_text().splitlines())

    def test_a_second_run_changes_nothing(self):
        self.assertEqual(self.run_play().returncode, 0)
        before = (self.folder / 'log').read_text()
        again = self.run_play()
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertRegex(again.stdout, r'changed=0\s')
        self.assertEqual(before.count('mkswap'), 1)
        self.assertEqual((self.folder / 'log').read_text().count('mkswap'), 1)
        self.assertEqual(self.fstab.read_text().count('none swap'), 1)

    def test_a_run_that_stopped_after_making_the_file_is_finished_without_making_it_again(self):
        self.swapfile.write_bytes(b'')
        self.swapfile.chmod(0o644)
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.ran('fallocate'))
        self.assertTrue(self.ran('mkswap'))
        self.assertEqual(oct(self.swapfile.stat().st_mode & 0o777), '0o600')

    def test_a_formatted_file_that_is_not_on_is_turned_on_without_formatting_again(self):
        self.swapfile.write_bytes(b'')
        (self.folder / 'signature').write_text('swap\n')
        self.assertEqual(self.run_play().returncode, 0)
        self.assertFalse(self.ran('mkswap'))
        self.assertTrue(self.ran(f'swapon {self.swapfile}'))

    def test_a_swapfile_that_is_on_but_missing_from_fstab_gets_its_line_only(self):
        self.swapfile.write_bytes(b'')
        (self.folder / 'active').write_text(f'{self.swapfile}\n')
        self.assertEqual(self.run_play().returncode, 0)
        self.assertEqual(self.calls(), [])
        self.assertIn(f'{self.swapfile} none swap sw 0 0', self.fstab.read_text().splitlines())

    def test_other_swap_that_is_on_is_used_and_nothing_is_created_or_written(self):
        (self.folder / 'active').write_text('/dev/zram0\n')
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.swapfile.exists())
        self.assertEqual(self.fstab.read_text(), 'UUID=1 / ext4 defaults 0 1\n')

    def test_a_file_that_holds_another_signature_is_never_formatted(self):
        self.swapfile.write_bytes(b'')
        (self.folder / 'signature').write_text('ext4\n')
        result = self.run_play()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.ran('mkswap'))
        self.assertFalse(self.ran(f'swapon {self.swapfile}'))

    def test_a_failed_signature_check_stops_instead_of_formatting(self):
        self.swapfile.write_bytes(b'')
        (self.folder / 'blkid_rc').write_text('4\n')
        self.assertNotEqual(self.run_play().returncode, 0)
        self.assertFalse(self.ran('mkswap'))

    def test_a_link_in_place_of_the_swapfile_is_refused(self):
        target = self.folder / 'elsewhere'
        target.write_bytes(b'')
        self.swapfile.symlink_to(target)
        self.assertNotEqual(self.run_play().returncode, 0)
        self.assertFalse(self.ran('mkswap'))

    def test_a_swapfile_of_another_size_is_kept_and_reported(self):
        self.swapfile.write_bytes(b'x' * 10)
        (self.folder / 'signature').write_text('swap\n')
        (self.folder / 'active').write_text(f'{self.swapfile}\n')
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('kept as it is', result.stdout)
        self.assertEqual(self.swapfile.stat().st_size, 10)


if __name__ == '__main__':
    unittest.main()
