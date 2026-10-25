"""Reset exact owned test-output paths; reference images are never outputs."""
from pathlib import Path
import fcntl
import hashlib
import json
import os
import subprocess
import time
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
MOUNT_ROOT = Path('/artifacts')
ALLOWED = frozenset({
    'browser', 'visual', 'pdf', 'verification', 'staging',
    'verification/browser', 'verification/visual', 'verification/pdf',
})


def reset_artifacts(directory, protected=()):
    path = Path(directory).absolute()
    _reject_symlinks(path)
    if '..' in path.parts:
        raise ValueError(f"Artifact output must not contain parent traversal: {path}")
    path = path.resolve()
    allowed = {(ROOT / 'test-artifacts' / relative).resolve() for relative in ALLOWED}
    # Compose mounts verification/ at /artifacts. Its shared mount root is never
    # reset inside a container; the host verifier owns that directory and lock.
    allowed.update((MOUNT_ROOT / suite).resolve() for suite in ('browser', 'visual', 'pdf'))
    if path not in allowed:
        raise ValueError(f"Artifact output is not an allowed suite directory: {path}")
    for reference in map(Path, protected):
        reference = reference.resolve()
        if path == reference or path in reference.parents or reference in path.parents:
            raise ValueError(f"Artifact output overlaps reference data: {path}")
    if path.exists() and not path.is_dir():
        raise ValueError(f"Artifact output is not a directory: {path}")
    path.mkdir(parents=True, exist_ok=True)
    # Keep the directory itself: it may be a Docker bind mount.
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    return path


def _reject_symlinks(path):
    # Permit only macOS's standard system aliases.
    system_aliases = {Path('/var'): Path('/private/var'), Path('/tmp'): Path('/private/tmp')}
    if any(part.is_symlink() and system_aliases.get(part) != part.resolve()
           for part in (path, *path.parents)):
        raise ValueError(f"Artifact output must not use symlinks: {path}")


def _write_lock(descriptor, state):
    os.lseek(descriptor, 0, os.SEEK_SET)
    os.ftruncate(descriptor, 0)
    os.write(descriptor, json.dumps(state).encode())
    os.fsync(descriptor)


def run_locked(lock_path, command):
    path = Path(lock_path).absolute()
    _reject_symlinks(path)
    if path.resolve() != (ROOT / 'test-artifacts/.verification-lock').resolve():
        raise ValueError('Unexpected verification lock path')
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        raise SystemExit(f'Another verifier holds the lock: {path}')
    # The OS lock is authoritative: never steal it based on age or PID alone.
    previous = os.read(descriptor, 4096)
    if previous:
        try:
            stale = json.loads(previous).get('state') == 'running'
        except (ValueError, AttributeError):
            stale = True
        if stale:
            print('Recovered stale verification lock; no process holds it.', flush=True)
    _write_lock(descriptor, {'pid': os.getpid(), 'started': time.time(), 'state': 'running'})
    os.set_inheritable(descriptor, True)
    environment = dict(os.environ, BMH_VERIFICATION_LOCK_PID=str(os.getpid()),
                       BMH_VERIFICATION_LOCK_FD=str(descriptor))
    os.execvpe(command[0], command, environment)


def release_lock(lock_path):
    descriptor = int(os.environ['BMH_VERIFICATION_LOCK_FD'])
    path = Path(lock_path)
    _reject_symlinks(path)
    owner = int(os.environ['BMH_VERIFICATION_LOCK_PID'])
    if path.resolve() != (ROOT / 'test-artifacts/.verification-lock').resolve():
        raise ValueError('Unexpected verification lock path')
    if (os.fstat(descriptor).st_dev, os.fstat(descriptor).st_ino) != (path.stat().st_dev, path.stat().st_ino):
        raise ValueError('Verification lock descriptor does not match its file')
    _write_lock(descriptor, {'pid': owner, 'state': 'released', 'finished': time.time()})
    # Do not unlink: deleting an advisory lock file permits an inode race.
    # The parent shell keeps the lock until it exits, including on interruption.


def baseline_state():
    baseline = ROOT / 'tests/visual/baseline'
    status = None
    if (ROOT / '.git').exists():
        result = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=all',
                                 '--', 'tests/visual/baseline'], cwd=ROOT,
                                capture_output=True, text=True, check=True)
        status = result.stdout
    return {'status': status,
            'files': {str(path.relative_to(baseline)): hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in sorted(baseline.rglob('*')) if path.is_file()}}


def require_clean_baseline():
    state = baseline_state()
    if state['status'] is None:
        raise SystemExit('Baseline verification requires a Git checkout.')
    if state['status']:
        raise SystemExit('Baseline references have uncommitted changes. Review and commit them before verification.\n' + state['status'])
    if not state['files']:
        raise SystemExit('Baseline references are missing; restore the committed baseline folder.')


if __name__ == '__main__':
    if sys.argv[1] == '--lock':
        run_locked(sys.argv[2], sys.argv[3:])
    elif sys.argv[1] == '--release-lock':
        release_lock(sys.argv[2])
    elif sys.argv[1] == '--check-baseline':
        require_clean_baseline()
    elif sys.argv[1] == '--baseline-state':
        print(json.dumps(baseline_state(), sort_keys=True))
    else:
        reset_artifacts(sys.argv[1])
