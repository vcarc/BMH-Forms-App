"""Forms explain a missing or malformed value in Portuguese, under the field, instead of the browser's own tooltip in its interface language;
nothing is sent and no button is left loading. The rules are the ones the templates already declare."""

import json

import pytest
from playwright.sync_api import expect

from tests.browser.helpers import login

pytestmark = pytest.mark.needs_browser

RED = ("rgb(239, 68, 68)", "rgb(220, 38, 38)")


def assert_refused(page, form, button, messages):
    """Submits the form and checks the Portuguese messages, that nothing was sent, and that the button is as it was."""
    assert form.evaluate("form => form.noValidate"), "the browser's own tooltip must not be used"
    url, label = page.url, button.inner_text()
    sent = []
    page.on("request", lambda request: sent.append(request.url) if request.method == "POST" else None)
    button.click()
    # One message per invalid field: the same wording on two fields must appear twice.
    for message in set(messages):
        shown = form.locator("xpath=..").get_by_role("alert").filter(has_text=message)
        expect(shown).to_have_count(messages.count(message))
        for element in shown.all():
            expect(element).to_be_visible()
            assert element.evaluate("element => getComputedStyle(element).color") in RED, message
    assert sent == [] and page.url == url
    expect(button).to_have_text(label)
    expect(button).to_be_enabled()
    assert "opacity-75" not in (button.get_attribute("class") or "")


def open_page(context_factory, role, path):
    page = context_factory().new_page()
    if role:
        login(page, role)
    page.goto(path)
    return page


CASES = {
    "login-empty": (None, "/login", "#loginForm", {}, ["Campo obrigatório", "Campo obrigatório"]),
    "login-malformed-email": (None, "/login", "#loginForm", {"#email": "nao-e-um-email", "#password": "qualquer"}, ["E-mail inválido"]),
    "new-patient-empty": ("owner", "/avaliacoes/", "#new-patient-form", {}, ["Campo obrigatório", "Campo obrigatório"]),
    "new-patient-malformed-email": ("owner", "/avaliacoes/", "#new-patient-form",
                                    {'[name="patient_name"]': "Ana D'Ávila", '[name="patient_email"]': "ana-sem-arroba"}, ["E-mail inválido"]),
    "existing-patient-not-chosen": ("owner", "/avaliacoes/", "#existing-patient-form", {}, ["Selecione um paciente"]),
    "test-email-empty": ("admin", "/admin/testar-email", "#test-email-form", {}, ["Campo obrigatório"]),
}


@pytest.mark.parametrize("case", CASES)
def test_an_invalid_form_is_explained_in_portuguese_and_nothing_is_sent(context_factory, case):
    role, path, form_selector, fills, messages = CASES[case]
    page = open_page(context_factory, role, path)
    if form_selector == "#new-patient-form":
        page.locator("#new-patient-tab").click()
    form = page.locator(form_selector)
    for selector, value in fills.items():
        form.locator(selector).fill(value)
    assert_refused(page, form, form.locator('button[type="submit"]').first, messages)


def test_security_settings_reuse_their_helper_text_and_a_valid_value_is_saved(context_factory, database):
    page = open_page(context_factory, "admin", "/admin/seguranca")
    page.locator('[data-tab-target="content-settings"]').click()
    score = page.locator('input[aria-describedby="recaptcha-score-help"]')
    form = score.locator("xpath=ancestor::form")
    helper = page.locator("#recaptcha-score-help")
    before = score.input_value()
    score.fill("7")
    url = page.url
    form.locator('button[type="submit"]').click()
    # The existing helper turns red instead of a second message appearing.
    expect(helper).to_have_text("Valor entre 0.0 e 1.0 (padrão: 0.6)")
    assert helper.evaluate("element => getComputedStyle(element).color") in RED
    assert page.url == url
    score.fill(before or "0.5")
    assert helper.evaluate("element => getComputedStyle(element).color") not in RED

    attempts_form = page.locator("form", has_text="Número de tentativas incorretas permitidas").first
    attempts = attempts_form.locator('input[type="number"]')
    original = attempts.input_value()
    attempts.fill("")
    # The default appears in grey, and an empty field still cannot be saved.
    expect(attempts).to_have_attribute("placeholder", "4")
    assert attempts.evaluate("field => getComputedStyle(field, '::placeholder').color") == "rgb(156, 163, 175)"
    assert_refused(page, attempts_form, attempts_form.locator('button[type="submit"]'), ["Campo obrigatório"])
    attempts.fill("3")
    assert_refused(page, attempts_form, attempts_form.locator('button[type="submit"]'), ["Informe um valor entre 4 e 20"])

    # A valid value is saved: the value in effect, so the rest of the suite runs on the same settings.
    attempts.fill(original)
    attempts_form.locator('button[type="submit"]').click()
    expect(page.get_by_text("Configuração atualizada com sucesso.")).to_be_visible()
    page.locator('[data-tab-target="content-settings"]').click()
    expect(page.locator("form", has_text="Número de tentativas incorretas permitidas").first.locator('input[type="number"]')).to_have_value(original)
    # The whole setting is stored, not only the field saved, so login keeps working.
    row = json.loads(database("SELECT setting_value FROM security_settings WHERE setting_key = 'rate_limit_login'")[0]["setting_value"])
    assert row["free_attempts"] == int(original) and row["delay_schedule"] and "captcha_threshold" in row
    for role in ("admin", "owner"):
        login(context_factory().new_page(), role)
