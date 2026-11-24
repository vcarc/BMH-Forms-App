"""scripts/ci/publish_images.py with a fake docker; no Docker daemon, registry or network.

Run from the repo root with `python -m unittest discover -s tests/infra -t .` in a venv with infra/ansible/requirements.txt, as root for the host tests.
"""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("publish_images", Path(__file__).resolve().parents[2] / "scripts/ci/publish_images.py")
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)

REVISION = "a" * 40
REPOSITORY = "Owner/Repo"
APP, NGINX = f"ghcr.io/owner/repo:sha-{REVISION}", f"ghcr.io/owner/repo-nginx:sha-{REVISION}"
APP_DIGEST, NGINX_DIGEST = "sha256:" + "1" * 64, "sha256:" + "2" * 64
TESTED = {"app": "sha256:" + "c" * 64, "nginx": "sha256:" + "d" * 64}


class FakeDocker:
    """Answers docker and git like the real tools; records every call."""

    def __init__(self, registry=None, dirty="", head=REVISION, pushed_identity=None):
        self.registry = dict(registry or {})
        self.dirty, self.head = dirty, head
        self.calls, self.stdins = [], []
        self.pushed_identity = pushed_identity or {}

    def __call__(self, args, stdin=None):
        self.calls.append(args)
        self.stdins.append(stdin)
        if args[:3] == ["docker", "buildx", "imagetools"]:
            if args[4] in self.registry:
                return 0, self.registry[args[4]], ""
            return 1, "", "ERROR: ghcr.io/owner/repo: not found"
        if args[:2] == ["git", "rev-parse"]:
            return 0, self.head, ""
        if args[:2] == ["git", "status"]:
            return 0, self.dirty, ""
        if args[:3] == ["docker", "image", "inspect"]:
            reference = args[-1]
            if "@" in reference:
                return 0, self.pushed_identity.get(reference.split("@")[0], TESTED["nginx" if "nginx" in reference else "app"]), ""
            return 0, TESTED["app"], ""
        if args[:2] == ["docker", "push"]:
            digest = NGINX_DIGEST if "nginx" in args[2] else APP_DIGEST
            return 0, f"The push refers to repository\n{args[2].split(':')[0]}: digest: {digest} size: 123", ""
        return 0, "", ""

    def verbs(self):
        return [call[1] for call in self.calls if call[0] == "docker"]


class TestStatusAndResolve(unittest.TestCase):
    def test_both_images_present_report_exists_with_digests(self):
        docker = FakeDocker({APP: APP_DIGEST, NGINX: NGINX_DIGEST})
        self.assertEqual(publish.status(REVISION, REPOSITORY, docker), [
            "exists=true", f"image=ghcr.io/owner/repo@{APP_DIGEST}", f"nginx_image=ghcr.io/owner/repo-nginx@{NGINX_DIGEST}", f"revision={REVISION}"])

    def test_one_missing_image_means_a_build_is_needed(self):
        for registry in ({APP: APP_DIGEST}, {NGINX: NGINX_DIGEST}, {}):
            self.assertEqual(publish.status(REVISION, REPOSITORY, FakeDocker(registry)), ["exists=false"])

    def test_resolve_prints_digests_never_tags_and_refuses_missing_images(self):
        lines = publish.resolve(REVISION, REPOSITORY, FakeDocker({APP: APP_DIGEST, NGINX: NGINX_DIGEST}))
        self.assertTrue(all(":sha-" not in line for line in lines))
        with self.assertRaisesRegex(publish.PublishError, "not published"):
            publish.resolve(REVISION, REPOSITORY, FakeDocker({APP: APP_DIGEST}))

    def test_a_registry_error_is_not_mistaken_for_a_missing_image(self):
        with self.assertRaisesRegex(publish.PublishError, "Unable to read"):
            publish.status(REVISION, REPOSITORY, lambda args, stdin=None: (1, "", "denied: permission_denied"))

    def test_bad_revisions_and_repositories_are_rejected(self):
        for revision in ("", "main", "A" * 40, "a" * 39, "a" * 41, "a" * 40 + "; rm"):
            with self.subTest(revision=revision), self.assertRaisesRegex(publish.PublishError, "REVISION"):
                publish.status(revision, REPOSITORY, FakeDocker())
        with self.assertRaisesRegex(publish.PublishError, "GITHUB_REPOSITORY"):
            publish.status(REVISION, "not a repository", FakeDocker())


class TestPublish(unittest.TestCase):
    def publish(self, docker):
        return publish.publish(REVISION, REPOSITORY, TESTED["app"], TESTED["nginx"], docker)

    def test_pushes_both_images_and_prints_their_digests(self):
        docker = FakeDocker()
        self.assertEqual(self.publish(docker), [
            f"image=ghcr.io/owner/repo@{APP_DIGEST}", f"nginx_image=ghcr.io/owner/repo-nginx@{NGINX_DIGEST}", f"revision={REVISION}"])
        self.assertEqual(sum(call[:2] == ["docker", "push"] for call in docker.calls), 2)
        self.assertIn(["docker", "tag", TESTED["nginx"], NGINX], docker.calls)

    def test_refuses_a_dirty_checkout_or_another_commit(self):
        for docker in (FakeDocker(dirty=" M file"), FakeDocker(head="b" * 40)):
            with self.assertRaisesRegex(publish.PublishError, "clean checkout"):
                self.publish(docker)
            self.assertNotIn("push", docker.verbs())

    def test_refuses_a_registry_copy_that_is_not_the_tested_image(self):
        with self.assertRaisesRegex(publish.PublishError, "differs from the tested"):
            self.publish(FakeDocker(pushed_identity={"ghcr.io/owner/repo": "sha256:" + "e" * 64}))

    def test_needs_the_tested_image_ids(self):
        with self.assertRaisesRegex(publish.PublishError, "BMH_TEST_APP_IMAGE"):
            publish.publish(REVISION, REPOSITORY, "", "", FakeDocker())


class TestMain(unittest.TestCase):
    ENV = {"REVISION": REVISION, "GITHUB_REPOSITORY": REPOSITORY}

    def run_main(self, command, docker, **extra):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = publish.main([command], dict(self.ENV, **extra), docker)
        return code, out.getvalue(), err.getvalue()

    def test_status_with_both_images_prints_name_value_lines_and_builds_nothing(self):
        docker = FakeDocker({APP: APP_DIGEST, NGINX: NGINX_DIGEST})
        code, out, _ = self.run_main("status", docker)
        self.assertEqual(code, 0)
        self.assertEqual(dict(line.split("=", 1) for line in out.splitlines())["exists"], "true")
        self.assertEqual({call[1] for call in docker.calls if call[0] == "docker"}, {"buildx"})

    def test_bad_revision_exits_nonzero_without_calling_docker(self):
        docker = FakeDocker()
        code, out, err = self.run_main("resolve", docker, REVISION="latest")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("REVISION", err)
        self.assertEqual(docker.calls, [])

    def test_unknown_command_is_a_usage_error(self):
        self.assertEqual(self.run_main("build", FakeDocker())[0], 2)

    def test_signs_in_with_the_token_on_stdin_and_always_signs_out(self):
        docker = FakeDocker({APP: APP_DIGEST})
        self.run_main("status", docker, GHCR_TOKEN="secret-token", GHCR_USERNAME="octocat")
        login = next(index for index, call in enumerate(docker.calls) if call[1] == "login")
        self.assertEqual(docker.stdins[login], "secret-token")
        self.assertNotIn("secret-token", " ".join(docker.calls[login]))
        self.assertEqual(docker.calls[-1][:2], ["docker", "logout"])

    def test_login_passes_the_user_and_the_token_only_on_stdin(self):
        docker = FakeDocker({APP: APP_DIGEST})
        self.run_main("status", docker, GHCR_TOKEN="secret-token", GHCR_USERNAME="octocat")
        login = next(call for call in docker.calls if call[1] == "login")
        self.assertEqual(login, ["docker", "login", "ghcr.io", "--username", "octocat", "--password-stdin"])
        self.assertNotIn("secret-token", " ".join(" ".join(call) for call in docker.calls))

    def test_a_token_without_a_user_fails_clearly_and_prints_no_secret(self):
        docker = FakeDocker({APP: APP_DIGEST})
        code, out, err = self.run_main("status", docker, GHCR_TOKEN="secret-token", GHCR_USERNAME="")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("GHCR_TOKEN", err)
        self.assertIn("GHCR_USERNAME", err)
        self.assertIn("Set GHCR_USERNAME", err)
        self.assertNotIn("secret-token", err)
        self.assertEqual(docker.calls, [])

    def test_the_pushed_digest_is_the_one_after_digest_not_any_sha256_in_the_output(self):
        docker = FakeDocker()
        original = docker.__call__

        def noisy(args, stdin=None):
            code, out, err = original(args, stdin)
            if args[:2] == ["docker", "push"]:
                out = f"layer sha256:{'9' * 64}: Pushed\n" + out
            return code, out, err
        lines = publish.publish(REVISION, REPOSITORY, TESTED["app"], TESTED["nginx"], noisy)
        self.assertIn(f"image=ghcr.io/owner/repo@{APP_DIGEST}", lines)
        self.assertIn(f"nginx_image=ghcr.io/owner/repo-nginx@{NGINX_DIGEST}", lines)


if __name__ == "__main__":
    unittest.main()
