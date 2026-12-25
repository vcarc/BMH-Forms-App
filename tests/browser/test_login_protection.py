"""Login and forgot password past the CAPTCHA threshold in a real browser: the invisible reCAPTCHA v3 is loaded and asked for a token, a refused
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


def failures(database):
    return database("SELECT COUNT(*) AS count FROM security_attempts WHERE email = :email", email=EMAIL)[0]["count"]


@pytest.mark.parametrize("problem", ["script blocked", "token refused by the browser"])
def test_without_a_token_the_form_is_still_sent_and_the_server_answers_with_its_message(context_factory, protection, database, problem):
    page = login_page(context_factory, script_loads=problem != "script blocked")
    reach_threshold(page)
    if problem != "script blocked":
        page.evaluate("() => { window.grecaptcha.execute = () => Promise.reject(new Error('refused')) }")
    before = failures(database)
    with page.expect_request(lambda request: request.method == "POST" and request.url.endswith("/login"), timeout=15000):
        submit(page, PASSWORD)
    expect(page.get_by_text(REFUSED)).to_be_visible()
    # The browser shows no message of its own, the password was not checked and nothing was counted.
    expect(page.locator(".recaptcha-inline-error")).to_have_count(0)
    assert failures(database) == before
    assert "/home/" not in page.url
    assert_usable(page)


def test_with_captcha_on_a_cooldown_shows_the_countdown_and_a_right_password_waits(context_factory, protection, database):
    page = login_page(context_factory)
    reach_threshold(page)
    submit(page, "wrong-password")
    expect(page.get_by_text("Muitas tentativas")).to_be_visible()
    expect(page.locator("#submitBtn")).to_be_disabled()
    expect(page.locator("#submitBtn")).to_contain_text("Aguarde")
    assert failures(database) == 5


def test_with_captcha_off_google_is_never_asked_and_the_cooldown_still_applies(context_factory, database_write):
    page = login_page(context_factory)
    asked = []
    page.on("request", lambda request: asked.append(request.url) if GOOGLE in request.url else None)
    for remaining in (4, 3, 2, 1):
        submit(page, "wrong-password")
        expect(page.get_by_text(f"Restam {remaining} tentativa")).to_be_visible()
    expect(page.locator("#loginForm")).not_to_have_attribute("data-requires-captcha", "true")
    submit(page, "wrong-password")
    expect(page.get_by_text("Muitas tentativas")).to_be_visible()
    database_write("DELETE FROM security_attempts WHERE email = :email", email=EMAIL)
    assert asked == []


# ---- Submitting as soon as the countdown ends ----

CONFIRMATION = "Se um usuário com este email existir, um link de redefinição será enviado."
FLOWS = {"login": ("/login", 5), "forgot_password": ("/esqueci-senha", 1)}


def page_near_the_end_of_a_delay(context_factory, database_write, flow, seconds_ago=55, simulated=False):
    """The countdown page of an account whose one-minute delay ends in a few seconds; with a longer seconds_ago, the page after it."""
    path, count = FLOWS[flow]
    for number in range(1, count + 1):
        database_write("INSERT INTO security_attempts (email, attempt_type, attempted_at, was_successful, attempt_count) "
                       "VALUES (:email, :flow, UTC_TIMESTAMP() - INTERVAL :seconds SECOND, 0, :number)",
                       email=EMAIL, flow=flow, number=number, seconds=seconds_ago)
    page = context_factory(allowed_hosts=(GOOGLE,)).new_page()
    if simulated:
        page.clock.install()
    page.route(f"https://{GOOGLE}/recaptcha/api.js*", lambda route: route.fulfill(content_type="text/javascript", body=SCRIPT))
    page.asked = []
    page.on("request", lambda request: page.asked.append(request.url) if GOOGLE in request.url else None)
    page.goto(f"{path}?email={EMAIL}")
    if seconds_ago < 60:
        expect(page.locator("#submitBtn")).to_be_disabled()
        expect(page.locator("#submitBtn")).to_contain_text("Aguarde")
    return page


def skip_to_the_time_limit(page, sent):
    """The page's clock runs at its normal speed except for these two jumps: first to before the eight seconds the form
    waits for Google, when nothing may have been sent, then past them."""
    page.clock.fast_forward(6000)
    page.wait_for_timeout(300)
    assert sent == []
    page.clock.fast_forward(2000)


def submit_when_the_countdown_ends(page, flow):
    """As fast as the page allows: the click comes in the same instant the button is enabled."""
    page.evaluate("""([email, password]) => new Promise(done => {
        const button = document.getElementById('submitBtn');
        new MutationObserver((_, observer) => {
            if (button.disabled) return;
            observer.disconnect();
            setTimeout(() => {
                document.getElementById('email').value = email;
                const field = document.getElementById('password');
                if (field) field.value = password;
                button.click();
                done();
            });
        }).observe(button, { attributes: true });
    })""", [EMAIL, PASSWORD])
    if flow == "login":
        page.wait_for_url("**/home/")
    else:
        expect(page.get_by_text(CONFIRMATION)).to_be_visible()


@pytest.mark.parametrize("flow", FLOWS)
def test_with_captcha_on_the_first_submission_after_the_countdown_is_accepted(context_factory, protection, database_write, flow):
    page = page_near_the_end_of_a_delay(context_factory, database_write, flow)
    assert page.asked
    submit_when_the_countdown_ends(page, flow)


@pytest.mark.parametrize("flow", FLOWS)
def test_with_captcha_off_the_first_submission_after_the_countdown_is_accepted(context_factory, database_write, flow):
    try:
        page = page_near_the_end_of_a_delay(context_factory, database_write, flow)
        submit_when_the_countdown_ends(page, flow)
        assert page.asked == []
    finally:
        database_write("DELETE FROM security_attempts WHERE email = :email", email=EMAIL)


@pytest.mark.parametrize("flow, stalled, clock", [
    ("forgot_password", "execute", "real"),
    ("forgot_password", "ready", "simulated"),
    ("login", "execute", "simulated"),
    ("login", "ready", "simulated"),
])
def test_a_google_script_that_loads_in_part_never_keeps_the_form_waiting(context_factory, protection, database, database_write,
                                                                         flow, stalled, clock):
    """api.js defines grecaptcha but the file it loads next is blocked, so ready() or execute() never answers.

    One case waits in real time, after a real countdown. The others skip only the eight seconds: the page loads, starts and
    submits at its normal speed, and the form must still be waiting just before the limit."""
    simulated = clock == "simulated"
    page = page_near_the_end_of_a_delay(context_factory, database_write, flow, seconds_ago=600 if simulated else 55, simulated=simulated)
    expect(page.locator("#submitBtn")).to_be_enabled(timeout=15000)
    before = failures(database)
    page.evaluate("""name => {
        const never = () => { window.askedGoogle = true; return new Promise(() => {}); };
        window.grecaptcha[name] = never;
    }""", stalled)
    page.locator("#email").fill(EMAIL)
    if flow == "login":
        page.locator("#password").fill(PASSWORD)
    sent = []
    page.on("request", lambda request: sent.append(request.url)
            if request.method == "POST" and request.url.endswith(FLOWS[flow][0]) else None)
    page.locator("#submitBtn").click()
    if simulated:
        page.wait_for_function("() => window.askedGoogle")
        skip_to_the_time_limit(page, sent)
    expect(page.get_by_text(REFUSED)).to_be_visible(timeout=15000)
    expect(page.locator("#submitBtn")).to_be_enabled()
    assert failures(database) == before


# ---- A recovery page opened before the address was known ----

@pytest.fixture
def past_the_threshold(protection, database_write):
    """One recovery request ten minutes ago, for a registered and an unknown address: the next needs the CAPTCHA."""
    addresses = (EMAIL, "nobody@example.test")
    for address in addresses:
        database_write("INSERT INTO security_attempts (email, attempt_type, attempted_at, was_successful, attempt_count) "
                       "VALUES (:email, 'forgot_password', UTC_TIMESTAMP() - INTERVAL 10 MINUTE, 0, 1)", email=address)
    yield
    for address in addresses:
        database_write("DELETE FROM security_attempts WHERE email = :email", email=address)


def recovery_page(context_factory, google):
    page = context_factory(allowed_hosts=(GOOGLE,)).new_page()
    page.asked, page.sent = [], []
    script = SCRIPT.replace("pass:0.9", "pass:0.1") if google == "low score" else SCRIPT

    def answer(route):
        page.asked.append(route.request.url)
        if google == "blocked":
            route.abort()
        else:
            route.fulfill(content_type="text/javascript", body=script)
    page.route(f"https://{GOOGLE}/recaptcha/api.js*", answer)
    page.on("request", lambda request: page.sent.append(request.post_data or "")
            if request.method == "POST" and request.url.endswith("/esqueci-senha") else None)
    page.goto("/esqueci-senha")
    assert page.asked == []
    return page


def recorded(database, address):
    return database("SELECT COUNT(*) AS count FROM security_attempts WHERE email = :email", email=address)[0]["count"]


def emails_to(page, address):
    messages = page.context.request.get("http://mail:8025/api/v1/messages?limit=500").json()["messages"]
    return sum(recipient["Address"] == address for item in messages for recipient in item["To"])


@pytest.mark.parametrize("address", [EMAIL, "nobody@example.test"])
def test_one_click_on_a_page_opened_without_the_captcha_is_enough(context_factory, past_the_threshold, database, database_write, address):
    page = recovery_page(context_factory, "passes")
    emails = emails_to(page, address)
    page.locator("#email").fill(address)
    page.locator("#submitBtn").dblclick()
    expect(page.get_by_text(CONFIRMATION)).to_be_visible()
    expect(page.locator("#email")).to_have_value("")
    page.wait_for_timeout(1500)
    # The submission without the CAPTCHA and the one with a token: one record and, for an account, one email.
    assert len(page.sent) == 2
    assert "recaptcha_token" not in page.sent[0] and "recaptcha_token=pass" in page.sent[1]
    assert recorded(database, address) == 2
    assert emails_to(page, address) == emails + (address == EMAIL)
    # Going back, also after the delay, shows the form ready to use and never submits it by itself.
    database_write("UPDATE security_attempts SET attempted_at = attempted_at - INTERVAL 10 MINUTE WHERE email = :email", email=address)
    page.go_back()
    expect(page.locator("#submitBtn")).to_be_enabled()
    page.wait_for_timeout(1500)
    assert sum("recaptcha_token" in body for body in page.sent) == 1
    assert recorded(database, address) == 2 and emails_to(page, address) == emails + (address == EMAIL)


# In real time: Playwright's clock also replaces performance, which the page asks whether it was opened by Back or Reload.
@pytest.mark.parametrize("address", [EMAIL, "nobody@example.test"])
@pytest.mark.parametrize("google", ["low score", "blocked"])
def test_a_failing_captcha_is_submitted_again_only_once(context_factory, past_the_threshold, database, address, google):
    page = recovery_page(context_factory, google)
    emails = emails_to(page, address)
    page.locator("#email").fill(address)
    page.locator("#submitBtn").click()
    expect(page.get_by_text(REFUSED)).to_be_visible(timeout=20000)
    expect(page.locator("#submitBtn")).to_be_enabled()
    page.wait_for_timeout(1500)
    assert len(page.sent) == 2
    assert recorded(database, address) == 1 and emails_to(page, address) == emails
