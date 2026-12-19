""""Enviar link" on the database page in a real browser: the popup, the email saved and sent through Mailpit, WhatsApp opened
with the message ready, and the whole journey to a confirmed account created with another email."""

import html
import re
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from tests.browser.helpers import login
from tests.browser.test_journeys import message_for

pytestmark = pytest.mark.needs_browser

PASSWORD = "SyntheticPass123!"
PAGE = "/admin/database-manager"


def valid_cpf():
    digits = [int(c) for c in f"{uuid4().int % 10 ** 9:09d}"]
    for weight in (10, 11):
        remainder = sum(d * w for d, w in zip(digits, range(weight, 1, -1))) * 10 % 11
        digits.append(0 if remainder == 10 else remainder)
    text = "".join(map(str, digits))
    return f"{text[:3]}.{text[3:6]}.{text[6:9]}-{text[9:]}"


@pytest.fixture
def people(database_write):
    """A pre-registered professional with an email, one without, a CVS member imported without a user, and one with an account."""
    tag = uuid4().hex[:8]
    rows = {
        "with_email": {"cpf": valid_cpf(), "name": f"Ana D'Ávila {tag}", "email": f"ana-{tag}@example.test"},
        "without_email": {"cpf": valid_cpf(), "name": f"Carla Dias {tag}", "email": None},
        "imported": {"cpf": valid_cpf(), "name": f"Davi Rocha {tag}"},
    }
    for key in ("with_email", "without_email"):
        database_write("INSERT INTO user (cpf, email, full_name, is_preregistered, is_confirmed) VALUES (:cpf, :email, :name, 1, 0)",
                       **rows[key])
    database_write("INSERT INTO cvs_member (cpf, full_name, id_dav, imported) VALUES (:cpf, :name, :dav, 1)",
                   dav=f"DAV-{tag}", **rows["imported"])
    return rows


def database_page(context_factory):
    page = context_factory().new_page()
    login(page, "admin")
    # The rows were written directly to the database: clear the cached member list, as the cache manager's button does.
    status = page.evaluate("""() => fetch('/admin/cache/clear/component/members', {method: 'POST',
        headers: {'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content}}).then(r => r.status)""")
    assert status == 200
    page.goto(PAGE)
    return page


def row_of(page, name):
    return page.locator("#allMembersTableBody tr", has_text=name)


def open_popup(page, name):
    row_of(page, name).get_by_role("button", name="Enviar link").click()
    popup = page.locator("#app-modal")
    expect(popup).to_be_visible()
    expect(popup.locator("[data-modal-title]")).to_have_text("Enviar link de cadastro")
    expect(popup.get_by_text(name, exact=True)).to_be_visible()
    expect(popup.get_by_text("Selecione como deseja enviar o link de cadastro")).to_be_visible()
    return popup


def test_rows_with_an_account_have_no_button_and_the_others_do(context_factory, people):
    page = database_page(context_factory)
    for key in ("with_email", "without_email", "imported"):
        expect(row_of(page, people[key]["name"]).get_by_role("button", name="Enviar link")).to_have_count(1)
    # The seeded admin and professionals have accounts.
    expect(row_of(page, "Synthetic Owner").get_by_role("button", name="Enviar link")).to_have_count(0)


def test_whatsapp_opens_with_the_message_ready_and_changes_nothing(context_factory, people, database):
    page = database_page(context_factory)
    page.evaluate("window.open = (url) => { window.openedUrl = url; return null; }")
    posts = []
    page.on("request", lambda request: posts.append(request.url) if request.method == "POST" else None)
    popup = open_popup(page, people["without_email"]["name"])
    expect(popup.locator("#account-link-email")).to_have_value("")
    popup.get_by_role("button", name="WhatsApp").click()
    opened = page.evaluate("window.openedUrl")
    assert opened.startswith("https://wa.me/?text=")
    message = parse_qs(urlsplit(opened).query)["text"][0]
    account_url = "https://nginx/criar-conta"
    assert message == (f"Olá, Carla! Seja bem-vindo(a) ao 360BMH.\n\n"
                       "Para criar sua conta, acesse o link abaixo e:\n"
                       "1. Informe seu CPF\n2. Confira seu nome e email\n3. Crie uma senha\n\n"
                       f"{account_url}\n\n"
                       "Após o cadastro, você receberá um email para confirmar sua conta.\n\n"
                       "Atenciosamente,\nEquipe 360BMH / Casa dos Insights")
    # Nothing sent to the server, no notification, nothing saved; the close button closes it.
    assert posts == []
    expect(page.locator(".flash-message", has_text="enviado")).to_have_count(0)
    popup.locator("[data-modal-close]").click()
    expect(popup).to_be_hidden()
    assert database("SELECT email FROM user WHERE cpf = :cpf", cpf=people["without_email"]["cpf"])[0]["email"] is None


def test_an_accented_name_with_an_apostrophe_is_encoded_safely(context_factory, people):
    page = database_page(context_factory)
    page.evaluate("window.open = (url) => { window.openedUrl = url; return null; }")
    popup = open_popup(page, people["with_email"]["name"])
    expect(popup.locator("#account-link-email")).to_have_value(people["with_email"]["email"])
    popup.get_by_role("button", name="WhatsApp").click()
    opened = page.evaluate("window.openedUrl")
    assert "'" not in opened and " " not in opened
    assert parse_qs(urlsplit(opened).query)["text"][0].startswith("Olá, Ana! Seja bem-vindo(a) ao 360BMH.")


def test_the_email_field_is_checked_in_portuguese_before_sending(context_factory, people):
    page = database_page(context_factory)
    popup = open_popup(page, people["without_email"]["name"])
    send = popup.get_by_role("button", name="Enviar por email")
    send.click()
    expect(popup.get_by_role("alert").filter(has_text="Campo obrigatório")).to_be_visible()
    popup.locator("#account-link-email").fill("carla-sem-arroba")
    send.click()
    expect(popup.get_by_role("alert").filter(has_text="E-mail inválido")).to_be_visible()
    expect(send).to_be_enabled()


def test_a_request_without_the_csrf_token_is_refused_and_changes_nothing(context_factory, people, database):
    page = database_page(context_factory)
    member = database("SELECT id FROM user WHERE cpf = :cpf", cpf=people["without_email"]["cpf"])[0]["id"]
    response = page.request.post(f"/admin/enviar-link-cadastro/user_{member}", form={"email": "forged@example.test"})
    assert response.status == 400
    assert database("SELECT email FROM user WHERE cpf = :cpf", cpf=people["without_email"]["cpf"])[0]["email"] is None


def test_an_imported_cvs_member_gets_the_link_and_the_email_is_saved(context_factory, people, database):
    page = database_page(context_factory)
    address = f"davi-{uuid4().hex[:8]}@example.test"
    popup = open_popup(page, people["imported"]["name"])
    popup.locator("#account-link-email").fill(address)
    popup.get_by_role("button", name="Enviar por email").click()
    expect(page.get_by_text(f"Link de cadastro enviado para {address}.")).to_be_visible()
    row = database("SELECT email, password_hash, is_preregistered FROM user WHERE cpf = :cpf", cpf=people["imported"]["cpf"])[0]
    assert row["email"] == address and row["password_hash"] is None and row["is_preregistered"]
    assert "Criar Conta" in message_for(page.context, address)["HTML"]


def test_from_the_link_to_a_confirmed_account_created_with_another_email(context_factory, people, database):
    """Pre-registered → link sent → email read in Mailpit → account created with a different email → confirmed → login → no button."""
    person = people["with_email"]
    admin = database_page(context_factory)
    open_popup(admin, person["name"]).get_by_role("button", name="Enviar por email").click()
    expect(admin.get_by_text(f"Link de cadastro enviado para {person['email']}.")).to_be_visible()

    sent = message_for(admin.context, person["email"])
    assert sent["Subject"] == "Crie sua conta - 360BMH"
    assert person["cpf"] not in sent["HTML"] and person["cpf"] not in sent["Text"]
    link = html.unescape(re.search(r'href="([^"]+)"[^>]*>\s*Criar Conta', sent["HTML"]).group(1))
    assert urlsplit(link).path == "/criar-conta"

    other = f"ana-pessoal-{uuid4().hex[:8]}@example.test"
    professional = context_factory().new_page()
    professional.goto(link)
    professional.locator("#cpf").fill(person["cpf"])
    expect(professional.locator("#cpf-message")).to_have_text("CPF válido")
    professional.locator("#btn-step1").click()
    professional.locator("#full-name").fill("Ana Davila")
    professional.locator("#email").fill(other)
    expect(professional.locator("#btn-step2")).to_have_attribute("data-action", "next")
    professional.locator("#btn-step2").click()
    professional.locator("#password").fill(PASSWORD)
    professional.locator("#confirm-password").fill(PASSWORD)
    professional.locator("#terms").check(force=True)
    professional.locator("#btn-create").click()
    professional.wait_for_url("**/login")

    # The confirmation goes to the email chosen at registration, which replaced the one the administrator saved.
    confirmation = message_for(professional.context, other)
    confirm = html.unescape(re.search(r'href="([^"]*/confirmar-email/[^"]+)"', confirmation["HTML"]).group(1))
    professional.goto(confirm)
    professional.goto("/login")
    professional.locator("#email").fill(other)
    professional.locator("#password").fill(PASSWORD)
    professional.locator("#submitBtn").click()
    professional.wait_for_url("**/home/")
    row = database("SELECT email, is_confirmed FROM user WHERE cpf = :cpf", cpf=person["cpf"])[0]
    assert row["email"] == other and row["is_confirmed"]

    admin.goto(PAGE)
    expect(row_of(admin, "Ana Davila").get_by_role("button", name="Enviar link")).to_have_count(0)


@pytest.mark.parametrize("key, table, message", [
    ("without_email", "user", "Usuário {name} excluído com sucesso."),
    ("imported", "cvs_member", "Membro CVS {name} excluído com sucesso."),
])
def test_a_member_is_deleted_through_the_popup_with_its_own_csrf_token(context_factory, people, database, key, table, message):
    """The delete form is built by script and carries the page's token itself: the deletion completes, for an account
    and for an imported CVS member alike."""
    page = database_page(context_factory)
    name = people[key]["name"]
    row_of(page, name).get_by_role("button", name="Excluir").click()
    # The popup deletes only after the user types the confirmation word, as on the real page.
    page.locator("#delete-confirmation-input").fill("CONFIRMAR")
    with page.expect_response(lambda r: "/admin/excluir-membro/" in r.url and r.request.method == "POST") as sent:
        page.locator("[data-modal-confirm]").click()
    assert sent.value.status in (302, 303) and "csrf_token=" in (sent.value.request.post_data or "")
    expect(page.locator(".flash-message", has_text=message.format(name=name))).to_be_visible()
    expect(row_of(page, name)).to_have_count(0)
    assert database(f"SELECT id FROM {table} WHERE cpf = :cpf", cpf=people[key]["cpf"]) == []


def test_the_cache_manager_clears_a_component_with_its_own_csrf_token(context_factory):
    page = context_factory().new_page()
    login(page, "admin")
    page.goto("/admin/cache-manager")
    page.evaluate("""() => {
        const select = document.getElementById('component-cache-select');
        select.value = 'members';
        select.dispatchEvent(new Event('change'));
    }""")
    with page.expect_response(lambda r: "/admin/cache/clear/component/members" in r.url) as sent:
        page.locator("#clear-component-cache").click()
    assert sent.value.status == 200 and sent.value.request.headers.get("x-csrftoken")
