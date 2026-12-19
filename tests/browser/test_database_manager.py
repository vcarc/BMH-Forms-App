"""The database page's own buttons in a real browser: "Excluir Usuários" opens its confirmation popup once and deletes
nothing until the confirmation word is typed, and the CPF field of "Adicionar Usuário" is still formatted."""

import re

import pytest
from playwright.sync_api import expect

from tests.browser.test_account_link import database_page, people, row_of  # noqa: F401 (people is a fixture)

pytestmark = pytest.mark.needs_browser

TITLE = "Excluir Usuários Não-Administradores"


def test_delete_all_opens_its_popup_once_and_deletes_nothing_without_the_confirmation_word(context_factory, people, database):
    page = database_page(context_factory)
    action = page.locator("#delete-all-form").get_attribute("action")
    posts = []
    page.on("request", lambda r: r.method == "POST" and r.url.endswith(action) and posts.append(r.url))
    # The popup is one element that every show() rewrites, so a second opening replaces the first and cannot be seen
    # on screen. Count the writes of its title instead: each show() writes it once.
    page.evaluate("""title => {
        window.__titleWrites = 0;
        new MutationObserver(records => records.forEach(r => r.addedNodes.forEach(n => {
            if (n.textContent === title) window.__titleWrites += 1;
        }))).observe(document.querySelector('#app-modal [data-modal-title]'), {childList: true, subtree: true});
    }""", TITLE)

    page.get_by_role("button", name="Excluir Usuários", exact=True).click()
    expect(page.locator("#app-modal [data-modal-title]")).to_have_text(TITLE)
    expect(page.locator("#app-modal")).to_be_visible()
    # Let every handler started by the click finish before counting.
    writes = page.evaluate("""() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(
        () => setTimeout(() => done(window.__titleWrites)))))""")
    assert writes == 1

    confirm, field = page.locator("[data-modal-confirm]"), page.locator("#delete-confirmation-input")
    for typed in ("", "confirmar", "CONFIRMA"):
        field.fill(typed)
        confirm.click()
        expect(page.locator("#app-modal")).to_be_visible()
        expect(field).to_have_class(re.compile(r"\bborder-red-500\b"))

    page.locator("[data-modal-cancel]").click()
    expect(page.locator("#app-modal")).to_be_hidden()
    assert posts == []
    expect(row_of(page, people["with_email"]["name"])).to_have_count(1)
    assert database("SELECT id FROM user WHERE cpf = :cpf", cpf=people["with_email"]["cpf"]) != []


def test_the_cpf_typed_in_add_member_is_formatted(context_factory, people):
    page = database_page(context_factory)
    page.get_by_role("button", name="Adicionar Usuário").click()
    # The popup attaches the CPF mask and then focuses the name field in the same deferred callback.
    expect(page.locator("#add_full_name")).to_be_focused()
    cpf = page.locator("#add_cpf")
    cpf.press_sequentially("52998224725")
    expect(cpf).to_have_value("529.982.247-25")
    expect(cpf).to_have_attribute("inputmode", "numeric")
