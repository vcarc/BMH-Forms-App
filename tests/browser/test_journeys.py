"""A compact release suite: actual clicks, network requests and persisted effects."""

import html
from io import BytesIO
from pathlib import Path
import os

from pypdf import PdfReader
from pypdf.constants import UserAccessPermissions
import re
import time
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from tests.browser.test_form_validation import assert_refused
from tests.browser.helpers import (
    login, assert_pointer_focus_without_outline_flash, assert_keyboard_focus_ring,
    navigate_without_button_color_flash,
)

pytestmark = pytest.mark.needs_browser


def message_for(context, address):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = context.request.get("http://mail:8025/api/v1/messages")
        assert response.status == 200
        for item in response.json()["messages"]:
            if any(recipient["Address"] == address for recipient in item["To"]):
                detail = context.request.get(
                    f"http://mail:8025/api/v1/message/{item['ID']}"
                )
                assert detail.status == 200
                return detail.json()
        time.sleep(0.1)
    pytest.fail(f"No captured SMTP delivery for {address}")


def choose_form(form, name):
    form.locator(".dropdown-container").click()
    form.locator(f'.dropdown-options [data-value="{name}"]').click()
    # Close the custom dropdown using its own button.
    form.locator(".dropdown-container").click()


def assert_progress(page, number):
    """The bar shows the share of questions already answered (99% on the last one), as text and as the bar's real filled width."""
    total = int(page.locator("#total-questions").input_value())
    expected = 99 if number == total else int((number - 1) / total * 100 + 0.5)
    expect(page.locator("#current-question")).to_have_value(str(number))
    expect(page.locator("#progress-percentage")).to_have_text(f"{expected}%")
    filled = page.evaluate("""() => {
        const bar = document.getElementById('progress-bar');
        const style = getComputedStyle(bar);
        return {share: bar.getBoundingClientRect().width / bar.parentElement.getBoundingClientRect().width * 100,
                colour: style.backgroundColor, visible: style.display !== 'none' && style.visibility !== 'hidden'};
    }""")
    assert abs(filled["share"] - expected) <= 1, (number, total, filled)
    assert filled["visible"] and filled["colour"] not in ("rgba(0, 0, 0, 0)", "transparent"), filled


def answer(page, number, value="3"):
    expect(page.locator("#current-question")).to_have_value(str(number))
    page.locator(f'input[name="answer"][value="{value}"]').check()
    page.locator("#next-button").click()


def test_login_dashboard_secure_cookie_and_logout(context_factory):
    context = context_factory()
    page = context.new_page()
    login(page)
    page.goto("/dashboard/")
    expect(
        page.get_by_role("heading", name="Private Patient", exact=True)
    ).to_be_visible()
    cookie = next(cookie for cookie in context.cookies() if cookie["name"] == "session")
    assert cookie["secure"] is True and cookie["httpOnly"] is True
    assert cookie["sameSite"] == "Lax"
    page.locator('a[href="/logout"]').first.click()
    page.wait_for_url("**/login")
    page.goto("/dashboard/")
    page.wait_for_url("**/login")


@pytest.mark.parametrize("form_name", ["form1", "form2", "form3", "form4"])
def test_issue_resume_complete_and_view_questionnaire(
    context_factory, database, form_name
):
    professional = context_factory()
    page = professional.new_page()
    login(page)
    page.goto("/avaliacoes/")
    page.locator("#new-patient-tab").click()
    form = page.locator("#new-patient-form")
    email = f"journey-{uuid4().hex[:10]}@example.test"
    form.locator('[name="patient_name"]').fill("Browser Patient")
    form.locator('[name="patient_email"]').fill(email)
    choose_form(form, form_name)
    form.locator('button[type="submit"]').click()
    page.wait_for_url("**/dashboard/")
    message = message_for(professional, email)
    link = re.search(
        r"https://nginx/" + form_name + r'[/?][^\s"<>]+', html.unescape(message["HTML"])
    ).group(0)
    patient = context_factory()
    answering = patient.new_page()
    saves = []
    answering.on("request", lambda request: saves.append(request.post_data_json)
                 if request.method == "POST" and "/save-answer" in request.url else None)
    # Opened at once, as a patient would from the email: the form is committed before the email is sent.
    opened = answering.goto(link)
    assert opened.ok and "maintenance" not in answering.url, (opened.status, answering.url)
    if form_name in ('form1', 'form2', 'form4'):
        for viewport in ({"width": 1365, "height": 900}, {"width": 390, "height": 844}):
            answering.set_viewport_size(viewport)
            assert_pointer_focus_without_outline_flash(answering, '#start-button')
            assert_keyboard_focus_ring(answering, '#start-button')
    answering.locator("#start-button").click()
    assert_progress(answering, 1)
    if form_name in ('form1', 'form2', 'form4'):
        for viewport in ({"width": 1365, "height": 900}, {"width": 390, "height": 844}):
            answering.set_viewport_size(viewport)
            # All choices share the same control styling; exercise both ends of the scale.
            radios = answering.locator('input[name="answer"]')
            expect(radios.first).to_be_visible()
            for radio in (radios.first, radios.last):
                assert_pointer_focus_without_outline_flash(answering, '#' + radio.get_attribute('id'))
            for selector in ('#back-button', '#next-button'):
                assert_pointer_focus_without_outline_flash(answering, selector)
                assert_keyboard_focus_ring(answering, selector)
    answering.set_viewport_size({"width": 1365, "height": 900})
    expect(answering.locator('#current-question')).to_have_value('1')
    answering.locator('input[name="answer"][value="3"]').check()
    navigate_without_button_color_flash(answering, '#next-button', 2)
    assert_progress(answering, 2)
    answer(answering, 2)
    assert_progress(answering, 3)
    navigate_without_button_color_flash(answering, '#back-button', 2)
    assert_progress(answering, 2)
    answering.locator("#next-button").click()
    assert_progress(answering, 3)
    answering.locator("#back-button").click()
    assert_progress(answering, 2)
    # Reopening the original emailed link recovers the last answered question.
    answering.goto("/login")
    answering.goto(link)
    assert_progress(answering, 2)
    expect(answering.locator('input[name="answer"][value="3"]')).to_be_checked()
    rows = database(
        "SELECT id, form_token, submission_status FROM form_result WHERE user_identifier=:email",
        email=email,
    )
    assert len(rows) == 1 and rows[0]["submission_status"] == "pending"
    token = rows[0]["form_token"]
    assert (
        database("SELECT id FROM user_response WHERE form_token=:token", token=token)
        == []
    )
    total = int(answering.locator("#total-questions").input_value())
    for number in range(2, total + 1):
        assert_progress(answering, number)
        if number == total:
            for viewport in ({"width": 1365, "height": 900}, {"width": 390, "height": 844}):
                answering.set_viewport_size(viewport)
                assert_pointer_focus_without_outline_flash(answering, '#next-button')
                assert_keyboard_focus_ring(answering, '#next-button')
        answer(answering, number)
    answering.wait_for_url("**/completion*")
    # Questions 1 and 2, question 2 again on the extra step forward, then question 2 through the end after resuming.
    # Reinitializing the same DOM must not register duplicate submit handlers.
    assert len(saves) == total + 2
    assert all(save["answer"] == 3 for save in saves)
    row = database(
        "SELECT submission_status, short_id, result_data FROM form_result WHERE id=:id",
        id=rows[0]["id"],
    )[0]
    assert row["submission_status"] == "completed" and row["result_data"]
    assert (
        len(
            database(
                "SELECT id FROM user_response WHERE form_token=:token", token=token
            )
        )
        == total
    )
    page.goto(f"/resultados/{row['short_id']}")
    expect(page.get_by_role("heading", name="Resultado", exact=True)).to_be_visible()
    expect(page.get_by_text("Browser Patient", exact=True).first).to_be_visible()


def test_report_download_and_email_otp_sharing(context_factory):
    context = context_factory()
    page = context.new_page()
    login(page)
    page.goto("/resultados/stack000")
    with page.expect_download(timeout=60000) as download:
        page.locator('a[href="/resultados/stack000/pdf"]').click(timeout=60000)
    path = download.value.path()
    data = path.read_bytes() if hasattr(path, "read_bytes") else open(path, "rb").read()
    assert data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
    report = PdfReader(BytesIO(data))
    assert report.is_encrypted
    assert report.user_access_permissions & UserAccessPermissions.PRINT
    assert report.user_access_permissions & UserAccessPermissions.EXTRACT
    assert not report.user_access_permissions & UserAccessPermissions.MODIFY
    for number, pdf_page in enumerate(report.pages, 1):
        text = pdf_page.extract_text()
        assert text.count('Confidencial - Uso Profissional') == 1
        assert text.count(f'Página {number} de {len(report.pages)}') == 1
    artifacts = Path(os.getenv('BMH_ARTIFACTS', 'test-artifacts/browser'))
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / 'result-download.pdf').write_bytes(data)
    # Share delivery uses the actual application SMTP path; recipient verifies by UI.
    page.get_by_role("link", name="Enviar para Paciente").click()
    expect(page.locator("#emailInput")).to_have_value("private@example.test")
    expect(page.locator("#emailInput")).not_to_be_editable()
    page.locator("#attachPdfCheckbox").uncheck()
    with page.expect_response(lambda response: "/enviar-email" in response.url and response.request.method == "POST") as delivery:
        page.locator("#submitBtn").click()
    assert delivery.value.status == 200
    page.wait_for_url("**/resultados/stack000")
    expect(page.get_by_role("heading", name="Resultado", exact=True)).to_be_visible()
    delivered = message_for(context, "private@example.test")
    assert "/verify-share/" in delivered["HTML"]
    recipient = context_factory()
    shared = recipient.new_page()
    shared.goto(re.search(r'https://nginx/verify-share/[^\s"<>]+', html.unescape(delivered["HTML"])).group(0))
    shared.locator("#email").fill("private@example.test")
    shared.locator("#verifyEmailBtn").click()
    expect(shared.locator("#otpForm")).to_be_visible()
    otp_mail = message_for(recipient, "private@example.test")
    # The newest message must be the OTP email, not the previous result link.
    assert "Verificação" in otp_mail["Subject"]
    content = otp_mail["Text"] or re.sub(r"<[^>]+>", "", otp_mail["HTML"])
    code = re.search(r"(?<!\d)\d{6}(?!\d)", content).group(0)
    shared.locator("#otp").fill(code)
    shared.locator("#verifyCodeBtn").click()
    shared.wait_for_url("**/view-shared-result/synthetic-share-0")
    expect(shared.get_by_role("heading", name="Resultado", exact=True)).to_be_visible()


def test_self_evaluation_completes_and_shows_professionals_result(
    context_factory, database
):
    context = context_factory()
    page = context.new_page()
    login(page)
    page.goto("/paciente-zero/")
    choose_form(page.locator('form[action="/paciente-zero/start"]'), "form4")
    page.get_by_role("button", name="Começar", exact=True).click()
    page.wait_for_load_state("domcontentloaded")
    page.locator("#start-button").click()
    total = int(page.locator('#total-questions').input_value())
    for number in range(1, total + 1):
        answer(page, number)
    page.wait_for_url('**/completion*')
    rows = database(
        "SELECT id, short_id, form_token, submission_status, result_data FROM form_result "
        "WHERE professional_id='1' AND patient_id IS NULL AND form_name='form4'"
    )
    assert len(rows) == 1
    row = rows[0]
    assert row['submission_status'] == 'completed' and row['result_data']
    responses = database('SELECT question_id, answer FROM user_response WHERE form_token=:token', token=row['form_token'])
    assert len(responses) == total
    assert {response['question_id'] for response in responses} == set(range(1, total + 1))
    assert all(response['answer'] == '3' for response in responses)
    page.goto(f"/resultados/{row['short_id']}")
    expect(page.get_by_role('heading', name='Resultado', exact=True)).to_be_visible()
    expect(page.get_by_text('Profissional:', exact=True)).to_be_visible()
    expect(page.locator('p.font-medium.truncate').filter(has_text='Synthetic Owner')).to_be_visible()


def test_comparison_dates_clear_when_form_type_changes(context_factory):
    context = context_factory()
    page = context.new_page()
    login(page)
    page.goto("/comparativo/?patient_id=1&form_name=form1")
    dropdown = page.locator("#patients-dates-dropdown")
    dropdown.locator(".dropdown-container").click()
    options = dropdown.locator(".dropdown-options [data-value]")
    # expect() waits for the options to load; count() would read the page at once and see none.
    expect(options).to_have_count(2)
    options.nth(0).click()
    options.nth(1).click()
    page.get_by_role("heading").first.click()
    expect(page.locator("#patients-compare-button")).to_be_enabled()
    # Change the custom form selector through its visible dropdown.
    form_type = page.locator("#patients-form").locator('[data-dropdown="single"]').first
    form_type.locator(".dropdown-container").click()
    form_type.locator('[data-value="form2"]').click()
    expect(page.locator("#patients-form-ids-input")).to_have_value("")
    expect(page.locator("#patients-compare-button")).to_be_disabled()
    form_type.locator(".dropdown-container").click()
    form_type.locator('[data-value="form1"]').click()
    dropdown.locator(".dropdown-container").click()
    options.nth(0).click()
    options.nth(1).click()
    page.get_by_role("heading").first.click()
    page.locator("#patients-compare-button").click()
    page.wait_for_url(re.compile(r"https://nginx/comparativo/[a-f0-9-]+$"))
    expect(page.get_by_text("Private Patient", exact=True).first).to_be_visible()


def test_other_professional_and_anonymous_cannot_access_private_data(context_factory):
    anonymous = context_factory()
    response = anonymous.request.get(
        "/resultados/stack000?print_mode=1",
        max_redirects=0,
        headers={"X-Forwarded-For": "127.0.0.1"},
    )
    assert response.status == 302 and response.headers["location"] == "/login"
    context = context_factory()
    page = context.new_page()
    login(page, "other")
    page.goto("/dashboard/")
    expect(page.get_by_text("Private Patient", exact=False)).to_have_count(0)
    for path in ["/resultados/stack000", "/resultados/stack000/pdf"]:
        response = context.request.get(path, max_redirects=0)
        assert response.status == 302 and response.headers["location"] == "/login"
    # Mutation authorization is covered by the API suite. Keep this browser
    # journey focused on edge proxy protection and private page visibility.


def test_phpmyadmin_is_not_served_through_the_proxy_to_anyone(context_factory):
    """phpMyAdmin is private to the host (SSH tunnel): the proxy has no route for it, so even an administrator gets the application's own 404."""
    for role in (None, "owner", "admin"):
        context = context_factory()
        if role:
            login(context.new_page(), role)
        for path in ("/admin/phpmyadmin/", "/admin/phpmyadmin-auth"):
            response = context.request.get(path, max_redirects=0)
            assert response.status == 404, (role, path, response.status)


def test_login_still_works_after_the_open_page_lost_its_session(context_factory):
    context = context_factory()
    page = context.new_page()
    page.goto("/login")
    page.locator("#email").fill("owner@example.test")
    page.locator("#password").fill("SyntheticPass123!")
    context.clear_cookies()  # what an expired session leaves behind: a form whose token no session knows
    page.locator("#submitBtn").click()
    page.wait_for_url("**/home/")


def test_login_is_submitted_with_the_page_token_when_the_token_refresh_fails(context_factory):
    """The refresh is best effort: a refresh answered with 503 must not stop a login whose own token is still valid."""
    page = context_factory().new_page()
    page.goto("/login")
    page.locator("#email").fill("owner@example.test")
    page.locator("#password").fill("SyntheticPass123!")
    posts = []
    page.on("request", lambda request: posts.append(request.url)
            if request.method == "POST" and request.url.endswith("/login") else None)
    page.route("**/csrf-token", lambda route: route.fulfill(status=503))
    page.locator("#submitBtn").click()
    page.wait_for_url("**/home/")
    assert len(posts) == 1
    assert page.get_by_text("Não foi possível entrar no momento").count() == 0


def test_login_offline_is_a_plain_browser_form_submission_and_works_again_online(context_factory):
    context = context_factory()
    page = context.new_page()
    page.goto("/login")
    page.locator("#email").fill("owner@example.test")
    page.locator("#password").fill("SyntheticPass123!")
    attempts = []
    page.on("requestfailed", lambda request: attempts.append(request.url)
            if request.method == "POST" and request.url.endswith("/login") else None)
    context.set_offline(True)
    # No message of ours: the browser really attempts the form post and reports its own failure.
    with page.expect_event("requestfailed", lambda request: request.method == "POST" and request.url.endswith("/login")):
        page.locator("#submitBtn").click()
    assert len(attempts) == 1
    assert "Não foi possível entrar no momento" not in page.content()
    context.set_offline(False)
    page.goto("/login")
    page.locator("#email").fill("owner@example.test")
    page.locator("#password").fill("SyntheticPass123!")
    page.locator("#submitBtn").click()
    page.wait_for_url("**/home/")


def test_missing_csrf_is_rejected_but_browser_ajax_works(context_factory):
    context = context_factory()
    page = context.new_page()
    # The page's own timezone request names its token explicitly; nothing adds it for the page.
    with page.expect_response(lambda r: r.url.endswith("/api/timezone") and r.request.method == "POST") as sent:
        page.goto("/login")
    assert sent.value.status == 200 and sent.value.json() == {"success": True}
    missing = context.request.post("/api/timezone", data={"timezone": "UTC"})
    assert missing.status == 400
    response = page.evaluate("""async () => {
        const response = await fetch('/api/timezone', {method: 'POST',
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify({timezone: 'UTC'})});
        return response.status;
    }""")
    assert response == 400, "A request from the page without the token must be refused: no script may add it globally"


def test_csv_upload_preview_then_confirm(context_factory, database):
    context = context_factory()
    page = context.new_page()
    login(page, "admin")
    page.goto("/admin/importar")
    cpf, formatted_cpf = "98765432101", "987.654.321-01"
    saved = lambda: database("SELECT cpf, full_name, id_dav FROM cvs_member WHERE cpf IN (:cpf, :formatted)",
                             cpf=cpf, formatted=formatted_cpf)
    page.locator("#csv_file").set_input_files(
        {
            "name": "synthetic.csv",
            "mimeType": "text/csv",
            "buffer": f"ID DAV;CPF;Nome do Profissional\nBROWSER;{cpf};Browser Import\n".encode(),
        }
    )
    page.locator("#import-btn").click()
    confirmation = page.locator(
        'form[action="/admin/importar-profissionais/confirmar"]'
    )
    expect(confirmation).to_be_visible()
    assert saved() == []
    confirmation.get_by_role("button", name="Confirmar importação").click()
    expect(confirmation).to_have_count(0)
    # One record, saved with the formatted CPF; none with the digits alone, as the file has it.
    assert saved() == [{"cpf": formatted_cpf, "full_name": "Browser Import", "id_dav": "BROWSER"}]


def test_password_reset_email_new_password_and_single_use_token(context_factory):
    context = context_factory()
    page = context.new_page()
    page.goto("/esqueci-senha")
    assert_refused(page, page.locator("#forgotPasswordForm"), page.locator("#submitBtn"), ["Campo obrigatório"])
    page.locator("#email").fill("reset-sem-arroba")
    assert_refused(page, page.locator("#forgotPasswordForm"), page.locator("#submitBtn"), ["E-mail inválido"])
    page.locator("#email").fill("reset@example.test")
    page.locator("#submitBtn").click()
    message = message_for(context, "reset@example.test")
    link = re.search(
        r'https://nginx/reset-password/[^\s"<>]+', html.unescape(message["HTML"])
    ).group(0)
    page.goto(link)
    assert_refused(page, page.locator("#resetPasswordForm"), page.locator('#resetPasswordForm button[type="submit"]'),
                   ["Campo obrigatório", "Campo obrigatório"])
    page.locator("#password").fill("ChangedPass456!")
    page.locator("#confirm-password").fill("ChangedPass456!")
    page.locator('button[type="submit"]').click()
    page.wait_for_url("**/login")
    page.goto(link)
    page.wait_for_url("**/login")
    page.locator("#email").fill("reset@example.test")
    page.locator("#password").fill("ChangedPass456!")
    page.locator("#submitBtn").click()
    page.wait_for_url("**/home/")


def test_legal_pages_write_nothing_to_the_console_and_their_accordions_work(context_factory):
    page = context_factory().new_page()
    messages = []
    page.on("console", lambda message: messages.append((message.type, message.text)))
    page.on("pageerror", lambda error: messages.append(("pageerror", str(error))))
    for path in ("/termos-de-uso", "/privacidade"):
        page.goto(path)
        page.wait_for_load_state("networkidle")
        trigger = page.locator("[data-accordion-trigger]").nth(1)    # the first section is open from the start
        target = page.locator(trigger.get_attribute("data-accordion-target"))
        assert not target.is_visible()
        trigger.click()
        target.wait_for(state="visible")
    assert messages == [], messages


def fail_login(page, role, password="Wrong-password-1!"):
    page.goto("/login")
    page.locator("#email").fill(f"{role}@example.test")
    page.locator("#password").fill(password)
    with page.expect_navigation():
        page.locator("#submitBtn").click()


def test_users_on_one_address_log_in_after_wrong_passwords_cooldown_and_logout(context_factory, database_write):
    """Three people behind one public address (a clinic): wrong passwords and a cooldown of one account never stop the others;
    the account in its cooldown waits it out, even with the correct password."""
    owner_page = context_factory().new_page()
    other_page = context_factory().new_page()
    admin_page = context_factory().new_page()

    fail_login(owner_page, "owner")
    expect(owner_page.get_by_text("E-mail ou senha inválidos")).to_be_visible()
    for _ in range(5):  # four free attempts, then the account is in its cooldown
        fail_login(other_page, "other")
    fail_login(other_page, "other")
    expect(other_page.get_by_text("Muitas tentativas")).to_be_visible()

    login(owner_page)  # one wrong password does not keep the owner out
    login(admin_page, "admin")
    assert admin_page.goto("/admin/importar").status == 200
    fail_login(other_page, "other", password="SyntheticPass123!")  # the correct password waits for the cooldown
    expect(other_page.get_by_text("Muitas tentativas")).to_be_visible()
    expect(other_page).to_have_url(re.compile(r"/login$"))
    database_write("DELETE FROM security_attempts WHERE email = :email", email="other@example.test")
    login(other_page, "other")  # once it has ended (here: cleared, as after the wait), the account signs in
    expect(other_page).to_have_url(re.compile(r"/home/$"))

    owner_page.locator('a[href="/logout"]').first.click()
    owner_page.wait_for_url("**/login")
    for _ in range(3):  # navigation and refreshes of the login page are never refused
        assert owner_page.reload().status == 200
    login(owner_page)
    expect(owner_page).to_have_url(re.compile(r"/home/$"))


def test_a_private_result_is_not_served_to_a_forged_internal_address(context_factory):
    """From inside the network, straight at the application port and through Nginx, a forged X-Forwarded-For opens nothing; the renderer's own PDF still works."""
    import ssl
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *arguments, **keywords):
            return None

    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))

    def fetch(url, headers):
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=15) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, ""

    spoofed = {"X-Forwarded-For": "127.0.0.1"}
    for url in ("http://web:5000/resultados/stack000?print_mode=1", "https://nginx/resultados/stack000?print_mode=1"):
        for headers in ({}, spoofed, {"X-Forwarded-For": "localhost", "X-Real-IP": "127.0.0.1"}):
            status, body = fetch(url, headers)
            assert status == 302 and "Private Patient" not in body, (url, headers, status)

    page = context_factory().new_page()
    login(page)
    page.goto("/resultados/stack000")
    expect(page.get_by_text("Private Patient").first).to_be_visible()
    with page.expect_download() as download:
        page.evaluate("() => { window.location.href = '/resultados/stack000/pdf'; }")
    assert download.value.suggested_filename.endswith(".pdf")
