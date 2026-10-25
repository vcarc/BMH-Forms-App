"""Cleanup may erase only exact owned paths, never neighboring suites or sources."""
from pathlib import Path

import pytest

from tests.support import artifacts


@pytest.fixture
def output_root(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, 'ROOT', tmp_path)
    return tmp_path / 'test-artifacts'


@pytest.mark.parametrize('relative', [
    '.', 'unknown', 'browser/unknown', 'unknown/browser',
    'verification/unknown', 'verification/browser/unknown', '.verification-lock',
])
def test_rejects_unowned(output_root, relative):
    output = output_root / relative
    output.mkdir(parents=True, exist_ok=True)
    (output / 'keep.txt').write_text('keep')
    # Even the previous ownership marker must not authorize unknown paths.
    (output / '.bmh-test-output').touch()
    with pytest.raises(ValueError):
        artifacts.reset_artifacts(output)
    assert (output / 'keep.txt').read_text() == 'keep'


@pytest.mark.parametrize('relative', [
    'browser', 'visual', 'pdf', 'verification', 'staging',
    'verification/browser', 'verification/visual', 'verification/pdf',
])
def test_owned_output_is_replaced_without_removing_mount_directory(output_root, relative):
    output = output_root / relative
    output.mkdir(parents=True)
    identity = output.stat().st_ino
    (output / 'old').mkdir()
    (output / 'old/screenshot.png').write_bytes(b'old')
    artifacts.reset_artifacts(output)
    assert list(output.iterdir()) == []
    assert output.stat().st_ino == identity


@pytest.mark.parametrize('first,second', [
    ('browser', 'verification/browser'), ('verification/browser', 'browser'),
    ('visual', 'pdf'), ('verification', 'visual'), ('staging', 'verification'),
])
def test_reset_leaves_other_suite_intact(output_root, first, second):
    for relative in (first, second):
        output = output_root / relative
        output.mkdir(parents=True)
        (output / 'evidence.png').write_bytes(b'keep')
    artifacts.reset_artifacts(output_root / first)
    assert (output_root / second / 'evidence.png').read_bytes() == b'keep'


@pytest.mark.parametrize('relative', ['tests/visual/baseline', 'tests/visual/baseline/nested', '.', '..'])
def test_baselines_and_source_ancestors_are_rejected(output_root, relative):
    baseline = artifacts.ROOT / 'tests/visual/baseline'
    baseline.mkdir(parents=True, exist_ok=True)
    (baseline / 'reference.png').write_bytes(b'keep')
    with pytest.raises(ValueError):
        artifacts.reset_artifacts(artifacts.ROOT / relative)
    assert (baseline / 'reference.png').read_bytes() == b'keep'


@pytest.mark.parametrize('component', ['test-artifacts', 'verification', 'browser'])
def test_symlink_in_any_output_component_is_rejected(output_root, component):
    target = artifacts.ROOT / 'outside'
    target.mkdir()
    (target / 'keep').write_text('keep')
    if component == 'test-artifacts':
        output_root.symlink_to(target, target_is_directory=True)
    else:
        output_root.mkdir()
        (output_root / component).symlink_to(target, target_is_directory=True)
    relative = 'verification/browser' if component == 'verification' else 'browser'
    with pytest.raises(ValueError):
        artifacts.reset_artifacts(output_root / relative)
    assert (target / 'keep').read_text() == 'keep'


def test_child_symlink_is_unlinked_without_following_target(output_root):
    output = output_root / 'browser'
    output.mkdir(parents=True)
    target = artifacts.ROOT / 'outside'
    target.mkdir()
    (target / 'keep').write_text('keep')
    (output / 'link').symlink_to(target, target_is_directory=True)
    artifacts.reset_artifacts(output)
    assert (target / 'keep').read_text() == 'keep'
    assert list(output.iterdir()) == []


def test_explicit_reference_cannot_be_an_output(output_root):
    reference = output_root / 'visual'
    reference.mkdir(parents=True)
    (reference / 'approved.png').write_bytes(b'keep')
    with pytest.raises(ValueError):
        artifacts.reset_artifacts(reference, protected=[reference])
    assert (reference / 'approved.png').read_bytes() == b'keep'


@pytest.mark.parametrize('relative', ['.', 'unknown', 'verification', 'browser/nested'])
def test_container_mount_rejects_shared_root_and_unknown_paths(tmp_path, monkeypatch, relative):
    mount = tmp_path / 'mount'
    monkeypatch.setattr(artifacts, 'MOUNT_ROOT', mount)
    output = mount / relative
    output.mkdir(parents=True, exist_ok=True)
    (output / 'keep').write_text('keep')
    with pytest.raises(ValueError):
        artifacts.reset_artifacts(output)
    assert (output / 'keep').read_text() == 'keep'


@pytest.mark.parametrize('suite', ['browser', 'visual', 'pdf'])
def test_container_mount_accepts_only_owned_children(tmp_path, monkeypatch, suite):
    mount = tmp_path / 'mount'
    monkeypatch.setattr(artifacts, 'MOUNT_ROOT', mount)
    output = mount / suite
    output.mkdir(parents=True)
    (output / 'old').write_text('old')
    artifacts.reset_artifacts(output)
    assert list(output.iterdir()) == []
