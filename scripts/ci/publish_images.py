#!/usr/bin/env python3
"""Publish the application and Nginx images of one commit, and find their immutable digests.

Usage: publish_images.py status    do both sha-<revision> images already exist? Prints exists=true|false (and the digests if so)
       publish_images.py publish   push the tested images, verify the registry copy is the tested image, print the digests
       publish_images.py resolve   print the digests of the published images; fails if either is missing

Reads:  REVISION            the full 40-character commit (the images are tagged sha-<revision>)
        GITHUB_REPOSITORY   owner/name; the images are ghcr.io/<owner>/<name> and ghcr.io/<owner>/<name>-nginx
        GHCR_USER, GHCR_TOKEN   optional registry sign-in, done and undone by this script
        BMH_TEST_APP_IMAGE, BMH_TEST_NGINX_IMAGE   publish only: the exact local image IDs that passed the release tests
Prints: image=<name>@sha256:..., nginx_image=<name>@sha256:... and revision=<revision> as name=value lines on stdout, for
        $GITHUB_OUTPUT. Deploys use these digests, never the mutable tags. Progress goes to stderr.
"""
import os
import re
import subprocess
import sys

REVISION = re.compile(r'[0-9a-f]{40}')
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
PUSHED = re.compile(r'digest: (sha256:[0-9a-f]{64})')
NOT_FOUND = ('not found', 'manifest unknown', 'no such manifest', 'name unknown')


class PublishError(RuntimeError):
    pass


def run(args, stdin=None):
    """The one place that starts docker: returns (exit code, stdout, stderr). Tests replace it."""
    result = subprocess.run(args, input=stdin, text=True, capture_output=True)
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def names(revision, repository):
    """The two image references (application, Nginx) for a commit."""
    if not REVISION.fullmatch(revision or ''):
        raise PublishError('REVISION must be a full 40-character lowercase commit hash.')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository or ''):
        raise PublishError('GITHUB_REPOSITORY must be owner/name.')
    base = 'ghcr.io/' + repository.lower()
    return f'{base}:sha-{revision}', f'{base}-nginx:sha-{revision}'


def digest_of(reference, runner):
    """The registry digest of a tag, or None when the tag does not exist. Any other failure is an error."""
    code, out, err = runner(['docker', 'buildx', 'imagetools', 'inspect', reference, '--format', '{{.Manifest.Digest}}'])
    if code == 0 and DIGEST.fullmatch(out):
        return out
    if code != 0 and any(text in err.lower() for text in NOT_FOUND):
        return None
    raise PublishError(f'Unable to read the registry digest of {reference.rsplit(":", 1)[0]}.')


def pinned(reference, digest):
    return reference.rsplit(':', 1)[0] + '@' + digest


def lookup(revision, repository, runner):
    """(application, nginx) digests for the commit; None for an image that is not published."""
    return tuple(digest_of(reference, runner) for reference in names(revision, repository))


def outputs(revision, repository, digests):
    references = names(revision, repository)
    return [f'{key}={pinned(reference, digest)}' for key, reference, digest in zip(('image', 'nginx_image'), references, digests)] + [f'revision={revision}']


def status(revision, repository, runner=run):
    digests = lookup(revision, repository, runner)
    if None in digests:
        return ['exists=false']
    return ['exists=true'] + outputs(revision, repository, digests)


def resolve(revision, repository, runner=run):
    digests = lookup(revision, repository, runner)
    if None in digests:
        raise PublishError(f'The images for {revision} are not published. Run Docker Publish & Ansible Deploy for this commit first.')
    return outputs(revision, repository, digests)


def checked(runner, args, stdin=None):
    code, out, err = runner(args, stdin)
    if code:
        raise PublishError(f'{" ".join(args[:3])} failed: {err or out}')
    return out


def publish(revision, repository, app_id, nginx_id, runner=run):
    """Push the images that passed the release tests; the registry copy must be the very image that was tested."""
    app, nginx = names(revision, repository)
    if not (app_id and nginx_id):
        raise PublishError('BMH_TEST_APP_IMAGE and BMH_TEST_NGINX_IMAGE must name the tested images.')
    if checked(runner, ['git', 'rev-parse', 'HEAD']) != revision or checked(runner, ['git', 'status', '--porcelain', '--untracked-files=normal']):
        raise PublishError('Publish only the tested commit from a clean checkout.')
    if checked(runner, ['docker', 'image', 'inspect', '--format', '{{.Id}}', app]) != app_id:
        raise PublishError('The tested application tag changed.')
    checked(runner, ['docker', 'tag', nginx_id, nginx])
    digests = []
    for reference, identity in ((app, app_id), (nginx, nginx_id)):
        match = PUSHED.search(checked(runner, ['docker', 'push', reference]))
        if not match:
            raise PublishError('The registry did not return an image digest.')
        pinned_reference = pinned(reference, match[1])
        checked(runner, ['docker', 'pull', '--platform', 'linux/amd64', pinned_reference])
        if checked(runner, ['docker', 'image', 'inspect', '--format', '{{.Id}}', pinned_reference]) != identity:
            raise PublishError('The published image differs from the tested image.')
        digests.append(match[1])
    return outputs(revision, repository, digests)


def main(argv=None, environ=None, runner=run):
    argv = sys.argv[1:] if argv is None else argv
    environ = os.environ if environ is None else environ
    if len(argv) != 1 or argv[0] not in ('status', 'publish', 'resolve'):
        print(__doc__, file=sys.stderr)
        return 2
    revision, repository = environ.get('REVISION', ''), environ.get('GITHUB_REPOSITORY', '')
    signed_in = False
    try:
        names(revision, repository)
        if environ.get('GHCR_TOKEN'):
            if not environ.get('GHCR_USER'):
                raise PublishError('GHCR_TOKEN is set but GHCR_USER is empty (host.sh passes GHCR_USERNAME as GHCR_USER). Set the registry user name.')
            checked(runner, ['docker', 'login', 'ghcr.io', '--username', environ['GHCR_USER'], '--password-stdin'], environ['GHCR_TOKEN'])
            signed_in = True
        if argv[0] == 'status':
            lines = status(revision, repository, runner)
        elif argv[0] == 'resolve':
            lines = resolve(revision, repository, runner)
        else:
            lines = publish(revision, repository, environ.get('BMH_TEST_APP_IMAGE', ''), environ.get('BMH_TEST_NGINX_IMAGE', ''), runner)
    except PublishError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        if signed_in:
            runner(['docker', 'logout', 'ghcr.io'])
    print('\n'.join(lines))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
