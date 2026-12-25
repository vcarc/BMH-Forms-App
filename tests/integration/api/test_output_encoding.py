"""Stored and reflected text is encoded for the place it is written to: an element, a quoted attribute, a page address and an email body."""
import re

import pytest

from app.extensions import db
from tests.integration.api.test_results import completed_result  # noqa: F401  (the fixture)

HOSTILE = '"><img src=x onerror=alert(1)><script>alert(2)</script>'
LEGITIMATE = {"D'Ávila": 'D&#39;Ávila', 'D’Ávila': 'D’Ávila', 'Barbosa & Filhos': 'Barbosa &amp; Filhos', 'Ana-Maria Souza': 'Ana-Maria Souza'}
RAW = ('<img src=x', '<script>alert(2)', '"><img src=x')  # the hostile text as markup; the page's own tags are different


def assert_encoded(html, *, hostile=True):
    for fragment in RAW:
        assert fragment not in html, f'{fragment!r} was written unencoded'
    if hostile:
        assert '&lt;img src=x' in html or '&amp;lt;img' in html, 'the stored text should still be shown, as text'


@pytest.mark.parametrize('page', ['/dashboard/', '/avaliacoes/', '/comparativo/', '/home/', '/resultados/{short_id}'])
def test_stored_markup_in_a_patient_or_professional_name_is_encoded_on_every_page_that_shows_it(
        authenticated_client, completed_result, sample_patient, confirmed_user, page):
    sample_patient.name = HOSTILE
    confirmed_user.full_name = HOSTILE
    db.session.commit()
    with authenticated_client.session_transaction() as session:
        session['full_name'] = HOSTILE
    response = authenticated_client.get(page.format(short_id=completed_result.short_id))
    assert response.status_code == 200
    assert_encoded(response.get_data(as_text=True), hostile=page != '/home/')


def test_the_name_in_a_quoted_attribute_cannot_close_it(authenticated_client, completed_result, sample_patient):
    sample_patient.name = HOSTILE
    db.session.commit()
    html = authenticated_client.get('/dashboard/').get_data(as_text=True)
    attributes = re.findall(r'data-patient-name="([^"]*)"', html)
    assert attributes and all('<' not in value and '>' not in value for value in attributes)
    assert any(value.startswith('&#34;&gt;&lt;img') for value in attributes), attributes


@pytest.mark.parametrize('name,encoded', LEGITIMATE.items())
def test_legitimate_names_are_shown_as_typed(authenticated_client, completed_result, sample_patient, name, encoded):
    sample_patient.name = name
    db.session.commit()
    html = authenticated_client.get('/dashboard/').get_data(as_text=True)
    assert encoded in html


@pytest.mark.parametrize('address', ['/login?email={}', '/esqueci-senha?email={}', '/criar-conta?cpf={}&email={}', '/errors/{}', '/redefinir-senha/{}'])
def test_reflected_markup_in_a_query_or_path_is_not_written_back_as_markup(client, address):
    from urllib.parse import quote
    response = client.get(address.format(*([quote(HOSTILE, safe='')] * address.count('{'))))
    assert_encoded(response.get_data(as_text=True), hostile=False)


def test_a_failed_login_reflects_the_email_only_as_text(client):
    response = client.post('/login', data={'email': HOSTILE, 'password': 'x'})
    assert_encoded(response.get_data(as_text=True), hostile=False)


def test_email_bodies_encode_names_and_links(app, sample_patient, confirmed_user):
    from unittest.mock import patch
    from app.blueprints.forms_management.utils import send_forms_email
    from app.blueprints.results.utils import send_result_email_with_pdf
    bodies = []
    capture = lambda **kwargs: bodies.append(kwargs['html_body']) or True
    with app.test_request_context('/'), patch('app.blueprints.forms_management.utils.send_email', side_effect=capture), \
            patch('app.blueprints.forms_management.utils.is_email_configured', return_value=True), \
            patch('app.blueprints.results.utils.send_email', side_effect=capture):
        send_forms_email('patient@example.test', HOSTILE, ['form1'], [f'https://forms.example.test/form1/intro?t={HOSTILE}'], HOSTILE)
        confirmed_user.full_name = HOSTILE
        send_result_email_with_pdf('patient@example.test', {'form_name': 'form1', 'patient_id': 1, 'user_identifier': HOSTILE},
                                   confirmed_user, f'https://forms.example.test/s?x={HOSTILE}')
    assert len(bodies) == 2, 'both emails should have been rendered'
    for body in bodies:
        assert_encoded(body, hostile=False)


def test_result_emails_name_the_patient_of_the_result_not_another_one_with_the_same_email(app, confirmed_user, sample_user):
    from unittest.mock import patch
    from app.blueprints.results.utils import send_result_email_with_pdf
    from app.blueprints.shared_results.utils import send_otp_email
    from app.models import Patient
    other = Patient(name='Outra Pessoa', email='shared@example.test', professional_id=sample_user.id)
    own = Patient(name='Maria Santos', email='shared@example.test', professional_id=confirmed_user.id)
    db.session.add_all([other, own])
    db.session.commit()
    bodies = []
    capture = lambda **kwargs: bodies.append(kwargs['html_body']) or True
    with app.test_request_context('/'), patch('app.blueprints.results.utils.send_email', side_effect=capture), \
            patch('app.blueprints.shared_results.utils.send_email', side_effect=capture):
        send_result_email_with_pdf(own.email, {'form_name': 'form1', 'patient_id': own.id, 'user_identifier': own.email},
                                   confirmed_user, 'https://forms.example.test/s')
        send_otp_email(own.email, '123456', own.id)
    assert len(bodies) == 2
    for body in bodies:
        assert 'Maria' in body and 'Outra' not in body
