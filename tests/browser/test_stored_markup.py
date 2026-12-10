"""Stored text that looks like markup (an imported name, an email) must show as text in every modal and list that is built in the browser."""
import pytest
from playwright.sync_api import expect

from tests.browser.helpers import login

pytestmark = pytest.mark.needs_browser

# Breaks out of an attribute and out of an element, and runs script if either happens.
HOSTILE = '"><img src=x onerror=window.__xss=1>'
LEGITIMATE = ["D'Ávila", "D’Ávila", 'Ana-Maria Souza', 'Barbosa & Filhos', 'João da Silva Jr.', 'Ângela Müller']


@pytest.fixture
def hostile_records(database, database_write):
    """The owner, the second professional and the patient carry the text; their own values are put back afterwards."""
    originals = {
        'users': database('select id, full_name from user where id in (1, 2)'),
        'patient': database('select name, email from patient where id = 1')[0],
    }
    database_write('update user set full_name = :value where id in (1, 2)', value=HOSTILE)
    database_write('update patient set name = :value, email = :value where id = 1', value=HOSTILE)
    yield
    for row in originals['users']:
        database_write('update user set full_name = :name where id = :id', name=row['full_name'], id=row['id'])
    database_write('update patient set name = :name, email = :email where id = 1', name=originals['patient']['name'], email=originals['patient']['email'])


def assert_inert(page):
    assert page.evaluate('window.__xss') is None, 'stored text ran as script'
    assert page.locator('#app-modal img, #app-modal [onerror]').count() == 0, 'stored text became markup in the modal'


def open_modal_with(page, attributes):
    """A trigger as the server renders it (attribute values are what the template wrote, decoded), clicked like a person would."""
    page.evaluate("""(attributes) => {
        const button = document.createElement('button');
        button.id = 'synthetic-trigger';
        for (const [name, value] of Object.entries(attributes)) button.setAttribute(name, value);
        document.body.appendChild(button);
        button.click();
        button.remove();
    }""", attributes)
    expect(page.locator('#app-modal')).to_be_visible()


def close_modal(page):
    page.keyboard.press('Escape')
    expect(page.locator('#app-modal')).to_be_hidden()


def test_stored_markup_is_text_in_the_administrators_member_and_patient_modals(context_factory, hostile_records):
    page = context_factory().new_page()
    login(page, 'admin')
    page.goto('/admin/database-manager')

    page.evaluate("(name) => [...document.querySelectorAll('[data-action=\"edit-member\"]')].find(b => b.dataset.name === name).click()", HOSTILE)
    expect(page.locator('#app-modal')).to_be_visible()
    assert page.locator('#member-modal-form input[name="full_name"]').input_value() == HOSTILE
    assert_inert(page)
    close_modal(page)

    page.evaluate("(name) => [...document.querySelectorAll('[data-action=\"delete-member\"]')].find(b => b.dataset.name === name).click()", HOSTILE)
    expect(page.locator('#app-modal')).to_be_visible()
    assert HOSTILE in page.locator('#app-modal [data-modal-description]').inner_text()
    assert_inert(page)
    close_modal(page)

    page.evaluate("() => [...document.querySelectorAll('[data-action=\"view-details\"][data-professional-id=\"1\"]')][0].click()")
    expect(page.locator('#patients-list-container')).to_contain_text(HOSTILE)
    assert_inert(page)
    page.goto('/admin/database-manager')
    assert page.evaluate('window.__xss') is None


def test_hostile_values_in_a_trigger_are_text_in_the_delete_cancel_and_unblock_modals(context_factory):
    page = context_factory().new_page()
    login(page)
    page.goto('/dashboard/')

    open_modal_with(page, {'data-action': 'delete-single', 'data-delete-id': 'abc', 'data-patient-name': HOSTILE, 'data-form-name': HOSTILE})
    assert HOSTILE in page.locator('#app-modal [data-modal-description]').inner_text()
    assert_inert(page)
    close_modal(page)

    open_modal_with(page, {'data-action': 'delete-batch', 'data-patient-name': HOSTILE, 'data-form-name': HOSTILE, 'data-form-ids': '1,2'})
    assert_inert(page)
    close_modal(page)

    open_modal_with(page, {'data-action': 'cancel-form', 'data-patient-name': HOSTILE, 'data-date': HOSTILE, 'data-form-ids': HOSTILE})
    assert HOSTILE in page.locator('#app-modal').inner_text()
    assert page.locator('#cancel-form-modal-form input[name="formIds"]').input_value() == HOSTILE
    assert_inert(page)
    close_modal(page)

    open_modal_with(page, {'data-action': 'unblock', 'data-email': HOSTILE})
    assert HOSTILE in page.locator('#app-modal [data-modal-description]').inner_text()
    assert_inert(page)


def test_a_multiselect_badge_shows_the_option_text_as_text(context_factory):
    page = context_factory().new_page()
    login(page)
    page.goto('/dashboard/')
    badge = page.evaluate("""(texts) => texts.map(text => {
        const self = {handleBadgeRemove() {}, eventHandlers: new Map()};
        const element = Dropdown.prototype.createBadge.call(self, 'v"><b id=hacked>', text);
        return {text: element.textContent.replace('×', '').trim(), elements: element.querySelectorAll('img, b').length, value: element.querySelector('button').dataset.value};
    })""", [HOSTILE] + LEGITIMATE)
    assert [item['text'] for item in badge] == [HOSTILE] + LEGITIMATE
    assert all(item['elements'] == 0 and item['value'] == 'v"><b id=hacked>' for item in badge)


@pytest.mark.parametrize('name', LEGITIMATE)
def test_brazilian_names_with_accents_apostrophes_hyphens_and_ampersands_show_as_typed(context_factory, name):
    page = context_factory().new_page()
    login(page)
    page.goto('/dashboard/')
    open_modal_with(page, {'data-action': 'delete-single', 'data-delete-id': 'abc', 'data-patient-name': name})
    assert page.locator('#app-modal [data-modal-description]').inner_text() == f'Excluir os resultados de {name}?'
    close_modal(page)
    open_modal_with(page, {'data-action': 'cancel-form', 'data-patient-name': name, 'data-date': '01/01/2026', 'data-form-ids': '1,2'})
    assert f'cancelar o link enviado para {name} em 01/01/2026' in page.locator('#app-modal').inner_text()
