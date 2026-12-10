"""The registration form in a real browser: each step is checked when the person moves on, in Portuguese, without the
browser's own validation messages, and the server still decides on the final submission."""

from uuid import uuid4

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.needs_browser

PASSWORD = "SyntheticPass123!"
TERMS_MESSAGE = "É necessário aceitar os Termos de Uso e a Política de Privacidade."


@pytest.fixture
def preregistered(database_write):
    """A person an administrator registered, who has not chosen a password yet: the only kind of CPF the form accepts."""
    digits = f"{uuid4().int % 10 ** 11:011d}"
    person = {"cpf": f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}",
              "email": f"registration-{uuid4().hex[:10]}@example.test", "name": "Maria Silva"}
    database_write(
        "INSERT INTO user (cpf, email, full_name, is_preregistered, is_confirmed) VALUES (:cpf, :email, :name, 1, 0)",
        **person)
    return person


def open_form(context_factory):
    context = context_factory()
    page = context.new_page()
    posts = []
    page.on("request", lambda request: posts.append(request.url) if request.method == "POST" and request.url.endswith("/criar-conta") else None)
    page.goto("/criar-conta")
    return page, posts


def next_step(page, number):
    page.locator(f"#btn-step{number}").click()


def pass_step_one(page, cpf):
    page.locator("#cpf").fill(cpf)
    expect(page.locator("#cpf-message")).to_have_text("CPF válido")
    next_step(page, 1)
    expect(page.locator("#step2")).to_be_visible()


def pass_step_two(page, name, email):
    page.locator("#full-name").fill(name)
    page.locator("#email").fill(email)
    expect(page.locator("#btn-step2")).to_have_attribute("data-action", "next")
    next_step(page, 2)
    expect(page.locator("#step3")).to_be_visible()


def test_form_leaves_every_check_to_the_page_and_the_server(context_factory):
    page, _ = open_form(context_factory)
    assert page.locator("#registration-form").evaluate("form => form.noValidate") is True


def test_step_one_does_not_advance_with_an_empty_or_unknown_cpf(context_factory, preregistered):
    page, _ = open_form(context_factory)
    next_step(page, 1)
    expect(page.locator("#step1")).to_be_visible()
    expect(page.locator("#cpf-message")).to_have_text("Por favor, insira um CPF válido")
    page.locator("#cpf").fill("529.982.247-25")
    expect(page.locator("#cpf-message")).to_contain_text("CPF não encontrado")
    next_step(page, 1)
    expect(page.locator("#step1")).to_be_visible()
    expect(page.locator("#step2")).to_be_hidden()
    pass_step_one(page, preregistered["cpf"])
    expect(page.locator("#full-name")).to_have_value("Maria Silva")


def test_step_two_does_not_advance_with_an_invalid_name_or_email(context_factory, preregistered):
    page, _ = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    page.locator("#full-name").fill("Maria 2")
    page.locator("#email").fill("not-an-email")
    next_step(page, 2)
    expect(page.locator("#step2")).to_be_visible()
    expect(page.locator("#name-message")).to_have_text("Nome contém caracteres inválidos.")
    expect(page.locator("#email-message")).to_have_text("Por favor, insira um e-mail válido")
    page.locator("#full-name").fill("")
    page.locator("#email").fill("")
    next_step(page, 2)
    expect(page.locator("#name-message")).to_have_text("Nome completo é obrigatório.")
    expect(page.locator("#email-message")).to_have_text("Email é obrigatório.")
    expect(page.locator("#step3")).to_be_hidden()
    # An email that already has an account is explained and sends the person to login, not to the password step
    page.locator("#full-name").fill("Maria Silva")
    page.locator("#email").fill("owner@example.test")
    expect(page.locator("#btn-step2")).to_have_attribute("data-action", "login")
    expect(page.locator("#email-message")).to_contain_text("já existe")
    expect(page.locator("#step3")).to_be_hidden()


def test_a_validation_request_that_fails_does_not_make_the_field_valid(context_factory, preregistered):
    page, _ = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    page.route("**/verificar-nome", lambda route: route.abort())
    page.locator("#full-name").fill("Maria Silva")
    page.locator("#email").fill(preregistered["email"])
    expect(page.locator("#btn-step2")).to_have_attribute("data-action", "next")
    next_step(page, 2)
    expect(page.locator("#name-message")).to_have_text("Erro ao validar nome. Tente novamente.")
    expect(page.locator("#step3")).to_be_hidden()
    page.unroute("**/verificar-nome")
    next_step(page, 2)
    expect(page.locator("#step3")).to_be_visible()


def test_the_last_step_checks_password_confirmation_and_terms_before_anything_is_sent(context_factory, preregistered):
    page, posts = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    pass_step_two(page, "Maria Silva", preregistered["email"])
    page.locator("#btn-create").click()
    expect(page.locator("#password-message")).to_have_text("Senha é obrigatória.")
    expect(page.locator("#terms-message")).to_have_text(TERMS_MESSAGE)
    page.locator("#password").fill("weak")
    page.locator("#confirm-password").fill("different")
    page.locator("#btn-create").click()
    expect(page.locator("#password-message")).to_have_text("A senha deve ter pelo menos 8 caracteres.")
    expect(page.locator("#password-match")).to_be_visible()
    page.locator("#password").fill(PASSWORD)
    page.locator("#confirm-password").fill(PASSWORD)
    page.locator("#btn-create").click()
    expect(page.locator("#password-message")).to_have_text("")
    expect(page.locator("#password-match")).to_be_hidden()
    expect(page.locator("#terms-message")).to_have_text(TERMS_MESSAGE)
    assert posts == []
    expect(page.locator("#step3")).to_be_visible()


def test_the_enter_key_cannot_send_a_form_from_a_step_that_was_not_passed(context_factory):
    page, posts = open_form(context_factory)
    page.locator("#cpf").press("Enter")
    expect(page.locator("#cpf-message")).to_have_text("Por favor, insira um CPF válido")
    expect(page.locator("#step1")).to_be_visible()
    assert posts == []


def test_complete_registration_still_creates_the_account(context_factory, preregistered, database):
    page, _ = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    pass_step_two(page, "Maria Silva", preregistered["email"])
    page.locator("#password").fill(PASSWORD)
    page.locator("#confirm-password").fill(PASSWORD)
    page.locator("#terms").check(force=True)
    page.locator("#btn-create").click()
    page.wait_for_url("**/login")
    expect(page.get_by_text("Conta criada com sucesso")).to_be_visible()
    row = database("SELECT password_hash, is_confirmed FROM user WHERE cpf=:cpf", cpf=preregistered["cpf"])[0]
    assert row["password_hash"] and not row["is_confirmed"]


def test_server_rejection_keeps_the_values_and_opens_the_step_of_the_error(context_factory, preregistered, database):
    page, posts = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    # A client that accepts everything: the server's own checks are the ones that bind
    page.route("**/verificar-nome", lambda route: route.fulfill(json={"valid": True, "message": ""}))
    pass_step_two(page, "Maria 2", preregistered["email"])
    page.locator("#password").fill(PASSWORD)
    page.locator("#confirm-password").fill(PASSWORD)
    page.locator("#terms").check(force=True)
    page.locator("#btn-create").click()
    expect(page.locator("#step2")).to_be_visible()
    expect(page.locator("#name-message")).to_have_text("Nome contém caracteres inválidos.")
    expect(page.locator("#full-name")).to_have_value("Maria 2")
    expect(page.locator("#email")).to_have_value(preregistered["email"])
    expect(page.locator("#cpf")).to_have_value(preregistered["cpf"])
    assert len(posts) == 1
    for field in ("#password", "#confirm-password"):
        expect(page.locator(field)).to_have_value("")
    row = database("SELECT password_hash FROM user WHERE cpf=:cpf", cpf=preregistered["cpf"])[0]
    assert row["password_hash"] is None
    # The person corrects the name and finishes without starting over
    page.unroute("**/verificar-nome")
    page.locator("#full-name").fill("Maria Silva")
    page.locator("#btn-step2").click()
    expect(page.locator("#step3")).to_be_visible()
    page.locator("#password").fill(PASSWORD)
    page.locator("#confirm-password").fill(PASSWORD)
    page.locator("#terms").check(force=True)
    page.locator("#btn-create").click()
    page.wait_for_url("**/login")


def test_server_rejection_of_the_password_reopens_the_last_step_with_the_earlier_values(context_factory, preregistered):
    page, _ = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    pass_step_two(page, "Maria Silva", preregistered["email"])
    page.route("**/verificar-senha", lambda route: route.fulfill(json={"valid": True, "message": ""}))
    page.locator("#password").fill("weak")
    page.locator("#confirm-password").fill("weak")
    page.locator("#terms").check(force=True)
    page.locator("#btn-create").click()
    expect(page.locator("#step3")).to_be_visible()
    expect(page.locator("#password-message")).to_have_text("A senha deve ter pelo menos 8 caracteres.")
    expect(page.locator("#password")).to_have_value("")
    expect(page.locator("#cpf")).to_have_value(preregistered["cpf"])
    expect(page.locator("#full-name")).to_have_value("Maria Silva")
    expect(page.locator("#email")).to_have_value(preregistered["email"])


@pytest.mark.parametrize("name", ["D'Ávila", "D’Ávila", "João Gonçalves", "Antônio de Sá", "Müller", "Ana-Maria", "Ana Jr."])
def test_names_with_accents_and_apostrophes_advance_to_the_password_step(context_factory, preregistered, name):
    page, _ = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    pass_step_two(page, name, preregistered["email"])
    expect(page.locator("#name-message")).to_have_text("")
    expect(page.locator("#full-name")).to_have_value(name)


@pytest.mark.parametrize("name", ["João×Silva", "Maria & Silva", "<b>Maria</b>"])
def test_names_with_symbols_or_markup_do_not_advance(context_factory, preregistered, name):
    page, _ = open_form(context_factory)
    pass_step_one(page, preregistered["cpf"])
    page.locator("#full-name").fill(name)
    page.locator("#email").fill(preregistered["email"])
    expect(page.locator("#btn-step2")).to_have_attribute("data-action", "next")
    next_step(page, 2)
    expect(page.locator("#name-message")).to_have_text("Nome contém caracteres inválidos.")
    expect(page.locator("#step3")).to_be_hidden()


def test_a_late_answer_about_a_replaced_cpf_does_not_overwrite_the_current_one(context_factory, preregistered):
    page, _ = open_form(context_factory)
    unknown = "529.982.247-25"

    def slow_when_unknown(route):
        if "cpf=" + unknown in route.request.post_data:
            page.wait_for_timeout(1500)
        route.continue_()

    page.route("**/verificar-cpf", slow_when_unknown)
    page.locator("#cpf").fill(unknown)
    page.locator("#cpf").fill(preregistered["cpf"])
    expect(page.locator("#cpf-message")).to_have_text("CPF válido")
    page.wait_for_timeout(2500)
    expect(page.locator("#cpf-message")).to_have_text("CPF válido")
