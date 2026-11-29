"""Reset exact owned test-output paths; reference images are never outputs."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[2]
MOUNT_ROOT = Path('/artifacts')
ALLOWED = frozenset({
    'browser', 'visual', 'pdf', 'verification',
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
