"""The page a patient uses to open a shared result: messages stay in their own tab, the code is checked before it is sent, and the
loading state is centred and always ends."""

import re

import pytest
from playwright.sync_api import expect

from tests.browser.test_journeys import fail_login, message_for

pytestmark = pytest.mark.needs_browser

SHARE = "/verify-share/synthetic-share-1"
RECIPIENT = "recipient@example.test"
SENT = "Código enviado"
HELP = "Digite o código que enviamos para seu email."


def request_code(page):
    page.goto(SHARE)
    page.locator("#email").fill(RECIPIENT)
    page.locator("#verifyEmailBtn").click()
    expect(page.locator("#otpForm")).to_be_visible()


def emailed_code(context):
    mail = message_for(context, RECIPIENT)
    assert "Verificação" in mail["Subject"]
    return re.search(r"(?<!\d)\d{6}(?!\d)", mail["Text"] or re.sub(r"<[^>]+>", "", mail["HTML"])).group(0)


def is_red(locator):
    return locator.evaluate("element => getComputedStyle(element).color") in ("rgb(239, 68, 68)", "rgb(220, 38, 38)")


def test_the_code_sent_message_stays_in_its_own_tab_and_other_messages_still_work(context_factory):
    context = context_factory()
    sharing, other = context.new_page(), context.new_page()
    request_code(sharing)
    expect(sharing.locator(".flash-message").filter(has_text=SENT)).to_be_visible()

    # The same browser session, another tab: neither a login page nor another result shows it.
    other.goto("/login")
    expect(other.get_by_text(SENT)).to_have_count(0)
    other.goto("/verify-share/synthetic-share-0")
    expect(other.get_by_text(SENT)).to_have_count(0)
    sharing.reload()
    expect(sharing.get_by_text(SENT)).to_have_count(0)

    # Ordinary messages are still shown where they belong, and only there.
    fail_login(other, "owner")
    expect(other.locator(".flash-message")).to_be_visible()
    login_error = other.locator(".flash-message").inner_text()
    sharing.goto(SHARE)
    expect(sharing.get_by_text(login_error)).to_have_count(0)
    sharing.locator("#email").fill("someone-else@example.test")
    sharing.locator("#verifyEmailBtn").click()
    expect(sharing.locator(".flash-message").filter(has_text="não autorizado")).to_be_visible()
    other.goto("/login")
    expect(other.get_by_text("não autorizado")).to_have_count(0)


def assert_centred_while_loading(page, button_selector, spinner_selector, text_selector, url_part, trigger):
    """Holds the request so the loading state can be measured: spinner and text centred as one group, the button's size unchanged."""
    button = page.locator(button_selector)
    idle = button.bounding_box()
    held = []
    page.route(f"**/{url_part}/**", lambda route: held.append(route))
    trigger()
    expect(page.locator(spinner_selector)).to_be_visible()
    loading = button.bounding_box()
    # The spinner rotates, so its bounding box grows with the angle; its centre does not move, and its own size is its CSS size.
    turning, text = page.locator(spinner_selector).bounding_box(), page.locator(text_selector).bounding_box()
    size = page.locator(spinner_selector).evaluate("element => parseFloat(getComputedStyle(element).width)")
    centre_x, centre_y = turning["x"] + turning["width"] / 2, turning["y"] + turning["height"] / 2
    spinner = {"x": centre_x - size / 2, "y": centre_y - size / 2, "width": size, "height": size}
    left, right = min(spinner["x"], text["x"]), max(spinner["x"] + spinner["width"], text["x"] + text["width"])
    top, bottom = min(spinner["y"], text["y"]), max(spinner["y"] + spinner["height"], text["y"] + text["height"])
    assert abs((left + right) / 2 - (loading["x"] + loading["width"] / 2)) <= 1, (spinner, text, loading)
    assert abs((top + bottom) / 2 - (loading["y"] + loading["height"] / 2)) <= 1, (spinner, text, loading)
    assert abs(spinner["y"] + spinner["height"] / 2 - (text["y"] + text["height"] / 2)) <= 1, (spinner, text)
    assert (round(loading["width"]), round(loading["height"])) == (round(idle["width"]), round(idle["height"]))
    for route in held:
        route.continue_()
    page.unroute(f"**/{url_part}/**")


def test_the_code_is_checked_in_portuguese_before_it_is_sent_and_the_button_recovers(context_factory):
    """Each code request counts against the five-per-minute limit, so this one request also serves the layout checks of both buttons."""
    context = context_factory()
    page = context.new_page()
    page.goto(SHARE)
    page.locator("#email").fill(RECIPIENT)
    # Requesting the code: the loading state of the email button is measured while the request is held.
    assert_centred_while_loading(page, "#verifyEmailBtn", "#verifyEmailSpinner", "#verifyEmailText", "request-otp",
                                 lambda: page.locator("#verifyEmailBtn").click())
    expect(page.locator("#otpForm")).to_be_visible()
    form, field, button = page.locator("#otpForm"), page.locator("#otp"), page.locator("#verifyCodeBtn")
    helper = form.get_by_text(HELP)
    expect(helper).to_be_visible()
    assert not is_red(helper)
    assert form.evaluate("form => form.noValidate"), "the browser's own English tooltip must not be used"
    checks = []
    page.on("request", lambda request: checks.append(request) if request.method == "POST" and "/verify-share/" in request.url else None)

    for value, message in (("", "Campo obrigatório"), ("123", "O código tem 6 dígitos"), ("12a45b", "O código tem 6 dígitos")):
        field.fill(value)
        button.click()
        expect(form.get_by_text(message)).to_be_visible()
        assert is_red(form.get_by_text(message))
        expect(button).to_have_text("Verificar Código")
        expect(button).to_be_enabled()
    assert checks == []

    # A well-formed but wrong code (with a leading zero) reaches the server, which refuses it; the button comes back.
    real = emailed_code(context)
    wrong = "012345" if real != "012345" else "012346"
    field.fill(wrong)
    button.click()
    expect(page.locator(".flash-message").filter(has_text="inválido")).to_be_visible()
    expect(button).to_have_text("Verificar Código")
    expect(button).to_be_enabled()
    assert len(checks) == 1

    # A failed request also ends the loading state, and the page stays where it was.
    page.route("**/verify-share/**", lambda route: route.abort() if route.request.method == "POST" else route.continue_())
    field.fill(real)
    button.click()
    expect(page.locator(".flash-message").filter(has_text="Tente novamente")).to_be_visible()
    expect(button).to_have_text("Verificar Código")
    expect(button).to_be_enabled()
    expect(form).to_be_visible()
    page.unroute("**/verify-share/**")

    field.fill(real)
    assert_centred_while_loading(page, "#verifyCodeBtn", "#verifyCodeSpinner", "#verifyCodeText", "verify-share", lambda: button.click())
    page.wait_for_url("**/view-shared-result/synthetic-share-1")
    expect(page.get_by_role("heading", name="Resultado", exact=True)).to_be_visible()


def test_the_email_field_is_checked_in_portuguese_before_a_code_is_requested(context_factory):
    page = context_factory().new_page()
    page.goto(SHARE)
    form, button = page.locator("#emailForm"), page.locator("#verifyEmailBtn")
    assert form.evaluate("form => form.noValidate")
    requests = []
    page.on("request", lambda request: requests.append(request) if "/request-otp/" in request.url else None)
    for value, message in (("", "Campo obrigatório"), ("not-an-email", "E-mail inválido")):
        page.locator("#email").fill(value)
        button.click()
        expect(form.get_by_text(message)).to_be_visible()
        assert is_red(form.get_by_text(message))
        expect(button).to_have_text("Verificar Email")
    assert requests == []
