"""Real browser contexts against the private HTTPS Compose stack."""

import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine, text

from tests.support.artifacts import reset_artifacts


@pytest.fixture(autouse=True)
def isolated_network():
    # The Compose network is internal; no access to AWS or external providers.
    if os.getenv("BMH_TEST_BROWSER") != "1":
        pytest.skip("Run with scripts/verify.sh in the disposable stack")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    setattr(item, "report_" + outcome.get_result().when, outcome.get_result())


@pytest.fixture(scope="session", autouse=True)
def browser_artifacts():
    if os.getenv("BMH_TEST_BROWSER") == "1":
        reset_artifacts(os.getenv("BMH_ARTIFACTS", "test-artifacts/browser"))


@pytest.fixture(scope="session")
def browser(browser_artifacts):
    if os.getenv("BMH_TEST_BROWSER") != "1":
        pytest.skip("Requires disposable browser stack")
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(args=["--no-sandbox"])
        yield instance
        instance.close()


@pytest.fixture
def context_factory(browser, request):
    contexts = []
    errors = []
    # Respect the production edge's 100 requests/minute instead of disabling it.
    next_request = [0.0]

    def make():
        context = browser.new_context(
            base_url="https://nginx",
            ignore_https_errors=True,
            viewport={"width": 1365, "height": 900},
            accept_downloads=True,
        )
        context.set_default_timeout(10000)
        context.tracing.start(screenshots=True, snapshots=True, sources=True)

        def network(route):
            url = urlsplit(route.request.url)
            if url.hostname != "nginx":
                route.abort()
                return
            if not url.path.startswith("/static/"):
                time.sleep(max(0, next_request[0] - time.monotonic()))
                next_request[0] = time.monotonic() + 0.65
            route.continue_()

        context.route("**/*", network)
        context.on(
            "page",
            lambda page: page.on("pageerror", lambda error: errors.append(str(error))),
        )
        contexts.append(context)
        return context

    yield make
    failed = getattr(request.node, "report_call", None)
    failed = failed is None or failed.failed or bool(errors)
    directory = Path(os.getenv("BMH_ARTIFACTS", "test-artifacts/browser"))
    directory.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", request.node.name)
    for index, context in enumerate(contexts):
        if failed:
            for page_index, page in enumerate(context.pages):
                if not page.is_closed():
                    page.screenshot(
                        path=str(directory / f"{name}-{index}-{page_index}.png"),
                        full_page=True,
                    )
            context.tracing.stop(path=str(directory / f"{name}-{index}.zip"))
        else:
            context.tracing.stop()
        context.close()
    assert not errors, f"Uncaught browser errors: {errors}"


@pytest.fixture
def database():
    engine = create_engine("mysql+pymysql://bmh_test:synthetic-test-user@db/bmh_db")

    def read(sql, **params):
        with engine.connect() as connection:
            return connection.execute(text(sql), params).mappings().all()

    yield read
    engine.dispose()
