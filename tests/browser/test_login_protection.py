"""Login past the CAPTCHA threshold in a real browser: the invisible reCAPTCHA v3 is loaded and asked for a token, a refused
token leaves the form usable, and a fresh token signs in. Google's script is answered by the test; the server verifies
against the stack's stand-in (tests/stack/application.py), so no request leaves the stack."""

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.needs_browser

GOOGLE = "www.google.com"
EMAIL = "other@example.test"
PASSWORD = "SyntheticPass123!"
REFUSED = "Falha na verificação de segurança. Tente novamente."
# grecaptcha as the page uses it. window.captchaToken chooses the next token; by default a fresh passing one.
SCRIPT = """window.grecaptcha = {
  ready: (callback) => callback(),
  execute: (key, options) => Promise.resolve(window.captchaToken || `pass:0.9:${options.action}:${Math.random()}`),
};"""


@pytest.fixture
def protection(database_write):
    """reCAPTCHA on, as on staging and production, for this test only; the account's attempts are removed afterwards."""
    database_write("UPDATE security_settings SET setting_value = 'true' WHERE setting_key = 'recaptcha_enabled'")
    try:
        yield
    finally:
        database_write("UPDATE security_settings SET setting_value = 'false' WHERE setting_key = 'recaptcha_enabled'")
        database_write("DELETE FROM security_attempts WHERE email = :email", email=EMAIL)


def login_page(context_factory, script_loads=True):
    page = context_factory(allowed_hosts=(GOOGLE,)).new_page()
    page.route(f"https://{GOOGLE}/recaptcha/api.js*",
               lambda route: route.fulfill(content_type="text/javascript", body=SCRIPT) if script_loads else route.abort())
    page.goto("/login")
    return page


def submit(page, password, token=None):
    page.locator("#email").fill(EMAIL)
    page.locator("#password").fill(password)
    if token:
        page.evaluate("token => { window.captchaToken = token }", token)
    page.locator("#submitBtn").click()


def reach_threshold(page):
    """Four ordinary mistakes: each is explained, and only then does the form ask for the CAPTCHA."""
    for remaining in (4, 3, 2, 1):
        expect(page.locator("#loginForm")).not_to_have_attribute("data-requires-captcha", "true")
        submit(page, "wrong-password")
        expect(page.get_by_text(f"Restam {remaining} tentativa")).to_be_visible()
    expect(page.locator("#loginForm")).to_have_attribute("data-requires-captcha", "true")


def assert_usable(page):
    button = page.locator("#submitBtn")
    expect(button).to_be_enabled()
    expect(button).to_have_text("Entrar")
    assert "opacity-75" not in (button.get_attribute("class") or "")


def test_a_refused_or_expired_token_is_explained_and_a_fresh_token_signs_in(context_factory, protection, database):
    page = login_page(context_factory)
    reach_threshold(page)
    failures = database("SELECT COUNT(*) AS count FROM security_attempts WHERE email = :email", email=EMAIL)[0]["count"]
    for token in ("invalid-token", "expired-token"):
        with page.expect_request(f"https://{GOOGLE}/recaptcha/api.js*"):
            submit(page, PASSWORD, token)
        expect(page.get_by_text(REFUSED)).to_be_visible()
        expect(page.locator("#loginForm")).to_have_attribute("data-requires-captcha", "true")
        assert_usable(page)
    # The refusals were not counted as failures.
    assert database("SELECT COUNT(*) AS count FROM security_attempts WHERE email = :email", email=EMAIL)[0]["count"] == failures
    submit(page, PASSWORD)
    page.wait_for_url("**/home/")


def test_a_captcha_script_that_cannot_load_is_explained_without_sending_or_leaving_the_button_loading(context_factory, protection):
    page = login_page(context_factory, script_loads=False)
    reach_threshold(page)
    sent = []
    page.on("request", lambda request: sent.append(request.url) if request.method == "POST" else None)
    submit(page, PASSWORD)
    # The handler waits up to 8 seconds for the script before giving up.
    expect(page.get_by_role("alert").filter(has_text="A verificação de segurança falhou, tente novamente")).to_be_visible(timeout=15000)
    assert_usable(page)
    assert not [url for url in sent if url.endswith("/login")]
