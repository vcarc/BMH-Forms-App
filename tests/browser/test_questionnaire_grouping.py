"""How questionnaires sent to the same patient relate, as the application has behaved since March 2025: each one has its own token and link; after
finishing one, the completion page offers the patient's next pending questionnaire (in form order, whichever email it came in), and reopening a
finished link shows its completion page with that offer."""

import html
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from tests.browser.helpers import login
from tests.browser.test_journeys import answer, choose_form

pytestmark = pytest.mark.needs_browser

TITLES = {"form2": "Roda da Saúde", "form4": "DASS-21"}


def emails_to(context, address):
    listing = context.request.get("http://mail:8025/api/v1/messages").json()["messages"]
    return [context.request.get(f"http://mail:8025/api/v1/message/{item['ID']}").json()
            for item in listing if any(recipient["Address"] == address for recipient in item["To"])]


class Patient:
    def __init__(self, context_factory):
        self.professional = context_factory()
        self.page = self.professional.new_page()
        login(self.page)
        tag = "".join("abcdefghijklmnop"[int(c, 16)] for c in uuid4().hex[:8])  # names allow letters only
        self.name, self.email, self.sent = f"Paciente {tag}", f"group-{tag}@example.test", 0

    def send(self, *forms):
        page = self.page
        page.goto("/avaliacoes/")
        if self.sent == 0:
            page.locator("#new-patient-tab").click()
            form = page.locator("#new-patient-form")
            form.locator('[name="patient_name"]').fill(self.name)
            form.locator('[name="patient_email"]').fill(self.email)
        else:
            form = page.locator("#existing-patient-form")
            form.locator("#patient-search").fill(self.name.split()[1])
            page.locator("#patient-dropdown [data-value]").first.click()
        for name in forms:
            choose_form(form, name)
        form.locator('button[type="submit"]').click()
        page.wait_for_url("**/dashboard/**")
        self.sent += 1
        for _ in range(50):
            messages = emails_to(self.professional, self.email)
            if len(messages) == self.sent:
                break
            page.wait_for_timeout(100)
        return re.search(r"https://nginx/form\d[/?][^\s\"<>]+", html.unescape(messages[0]["HTML"])).group(0)


def token_of(link):
    return re.search(r"token=([^&]+)", link).group(1)


def finish(page, link, form_name):
    page.goto(link)
    expect(page.get_by_role("heading", name=TITLES[form_name]).first).to_be_visible()
    page.locator("#start-button").click()
    total = int(page.locator("#total-questions").input_value())
    for number in range(1, total + 1):
        answer(page, number)
    page.wait_for_url(f"**/{form_name}/completion*")


def completion(page):
    return page.locator("body").inner_text()


def rows(database, email):
    return database("SELECT form_name, form_token, submission_status, result_data FROM form_result WHERE user_identifier=:email ORDER BY id", email=email)


def test_a_questionnaire_sent_after_the_first_was_finished_opens_on_its_own_introduction(context_factory, database):
    patient = Patient(context_factory)
    first = patient.send("form2")
    answering = context_factory().new_page()
    finish(answering, first, "form2")
    assert "1/1" in completion(answering)

    second = patient.send("form4")
    assert token_of(second) != token_of(first)
    # The new link, in the same browser and in another, opens the new questionnaire's introduction.
    for page in (answering, context_factory().new_page()):
        page.goto(second)
        page.wait_for_url("**/form4/intro*")
        expect(page.get_by_role("heading", name="DASS-21").first).to_be_visible()

    # The first link shows its own completion page, now offering the questionnaire still pending.
    answering.goto(first)
    answering.wait_for_url("**/form2/completion*")
    text = completion(answering)
    assert "Roda da Saúde" in text and "1/2" in text
    expect(answering.get_by_role("link", name="Continuar para DASS-21")).to_have_attribute("href", re.compile(token_of(second)))

    saved = rows(database, patient.email)
    assert [(row["form_name"], row["submission_status"]) for row in saved] == [("form2", "completed"), ("form4", "pending")]
    assert saved[0]["result_data"] and [row["form_token"] for row in saved] == [token_of(first), token_of(second)]


def test_a_questionnaire_sent_while_another_is_unfinished_keeps_both_and_both_links_work(context_factory, database):
    patient = Patient(context_factory)
    first = patient.send("form2")
    answering = context_factory().new_page()
    answering.goto(first)
    answering.locator("#start-button").click()
    answer(answering, 1)  # started, not finished

    second = patient.send("form4")
    assert [row["submission_status"] for row in rows(database, patient.email)] == ["pending", "pending"]
    other = context_factory().new_page()
    other.goto(second)
    other.wait_for_url("**/form4/intro*")

    # The unfinished one reopens on the last answered question with its answer kept, and finishing it leads on to the other.
    answering.goto(first)
    expect(answering.locator("#current-question")).to_have_value("1")
    expect(answering.locator('input[name="answer"][value="3"]')).to_be_checked()
    total = int(answering.locator("#total-questions").input_value())
    for number in range(1, total + 1):
        answer(answering, number)
    answering.wait_for_url("**/form2/completion*")
    assert "1/2" in completion(answering)
    answering.get_by_role("link", name="Continuar para DASS-21").click()
    answering.wait_for_url(re.compile(rf"/form4/intro\?.*token={re.escape(token_of(second))}"))
    assert [row["submission_status"] for row in rows(database, patient.email)] == ["completed", "pending"]


def test_questionnaires_sent_together_are_answered_one_after_the_other(context_factory, database):
    patient = Patient(context_factory)
    link = patient.send("form2", "form4")
    answering = context_factory().new_page()
    finish(answering, link, "form2")
    assert "1/2" in completion(answering)
    answering.get_by_role("link", name="Continuar para DASS-21").click()
    answering.wait_for_url("**/form4/intro*")
    answering.locator("#start-button").click()
    total = int(answering.locator("#total-questions").input_value())
    for number in range(1, total + 1):
        answer(answering, number)
    answering.wait_for_url("**/form4/completion*")
    assert "2/2" in completion(answering)
    saved = rows(database, patient.email)
    assert [(row["form_name"], row["submission_status"]) for row in saved] == [("form2", "completed"), ("form4", "completed")]
    assert all(row["result_data"] for row in saved) and len({row["form_token"] for row in saved}) == 2
