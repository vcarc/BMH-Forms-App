"""What the application writes to its logs and to stdout: operational facts, never credentials, patient names or full email addresses."""
import importlib
import logging
from unittest.mock import patch

import pytest

from app.blueprints.results import pdf_utils
from tests.integration.api.test_results import completed_result  # noqa: F401  (the fixture)
from tests.integration.workflows.test_patient_form_journey import pending_form, start, url  # noqa: F401  (pending_form is a fixture)

SECRETS = ('SECRET-RESET-TOKEN', 'SECRET-CONFIRM-TOKEN', 'SECRET-SHARE-TOKEN', 'SECRET-SHARE-ID', 'SECRET-QUERY-TOKEN', 'Maria+Souza', 'maria.souza@example.test')


@pytest.fixture
def captured(app):
    """Every record of the application, access, security and business loggers."""
    records = []

    class Collector(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = Collector(logging.DEBUG)
    loggers = [app.logger, logging.getLogger('bmh.access'), logging.getLogger('bmh.security'), logging.getLogger('bmh.business')]
    for logger in loggers:
        logger.addHandler(handler)
    yield records
    for logger in loggers:
        logger.removeHandler(handler)


def test_credential_addresses_and_query_strings_never_reach_the_request_logs(client, captured):
    addresses = ['/reset-password/SECRET-RESET-TOKEN', '/redefinir-senha/SECRET-RESET-TOKEN', '/confirmar-email/SECRET-CONFIRM-TOKEN',
                 '/shared-result/SECRET-SHARE-TOKEN?token=SECRET-QUERY-TOKEN', '/shared-result/SECRET-SHARE-TOKEN/missing?token=SECRET-QUERY-TOKEN', '/view-shared-result/SECRET-SHARE-ID',
                 '/verify-share/SECRET-SHARE-ID', '/login?email=maria.souza@example.test', '/dashboard/?search=Maria+Souza']
    for address in addresses:
        client.get(address)
    text = '\n'.join(captured)
    for secret in SECRETS:
        assert secret not in text, secret
    # What an operator needs is still there: method, the shape of the path, status and duration, and the warning for a failed request.
    assert any(' - GET /login?[redacted] - 200 - ' in line for line in captured)
    assert any('GET /reset-password/[redacted]' in line for line in captured)
    assert any(line.startswith('HTTP 404') and 'GET /shared-result/[redacted]?[redacted]' in line for line in captured), captured


def test_a_failed_pdf_hides_the_share_token_and_the_patient_name(capsys):
    token, name = 'SECRET-SHARE-TOKEN', 'Maria Souza'  # variables: a traceback would otherwise print this test's own source line
    address = f'http://localhost:5000/resultados/abc123?print_mode=1&token={token}'
    with patch.object(pdf_utils, 'run_playwright_in_process', side_effect=Exception(f'Page.goto: net::ERR at {address}')):
        with pytest.raises(Exception):
            pdf_utils.generate_pdf_response_from_url('abc123', name, 'Form', token=token)
        assert pdf_utils.generate_pdf_attachment_from_url('abc123', name, 'Form') is None
    output = capsys.readouterr().out
    assert 'SECRET-SHARE-TOKEN' not in output and 'Maria Souza' not in output
    assert '/resultados/abc123?[redacted]' in output and 'ERROR' in output


def test_the_playwright_process_output_is_redacted_before_it_is_printed(capsys):
    failed = type('Result', (), {'returncode': 1, 'stdout': 'at http://localhost:5000/resultados/x?token=SECRET-SHARE-TOKEN', 'stderr': ''})()
    with patch('subprocess.run', return_value=failed):
        with pytest.raises(Exception):
            pdf_utils.run_playwright_in_process('http://localhost:5000/resultados/x?print_mode=1&token=SECRET-SHARE-TOKEN')
    assert 'SECRET-SHARE-TOKEN' not in capsys.readouterr().out


def test_the_forms_email_and_confirmation_email_leave_no_names_addresses_or_links(app, capsys, captured):
    from app.blueprints.forms_management.utils import send_forms_email
    from app.services.auth_helpers import send_confirmation_email
    user = type('U', (), {'email': 'maria.souza@example.test', 'full_name': 'Maria Souza'})()
    with app.test_request_context('/'), patch('app.blueprints.forms_management.utils.send_email', return_value=True), \
            patch('app.blueprints.forms_management.utils.is_email_configured', return_value=True), \
            patch('app.services.auth_helpers.is_email_configured', return_value=True), \
            patch('app.services.auth_helpers.send_email', return_value=True):
        send_forms_email('maria.souza@example.test', 'Maria Souza', ['form1'], ['https://forms.example.test/form1/intro?token=SECRET-SHARE-TOKEN'], 'Dr. Silva')
        send_confirmation_email(user, 'SECRET-CONFIRM-TOKEN')
    everything = capsys.readouterr().out + '\n'.join(captured)
    for secret in ('SECRET-SHARE-TOKEN', 'SECRET-CONFIRM-TOKEN', 'maria.souza@example.test', 'Maria Souza'):
        assert secret not in everything, secret


def test_a_patient_form_journey_logs_no_part_of_the_form_token(client, pending_form, caplog):
    """The form token is the patient's credential for the link: not even a prefix of it is logged."""
    token = pending_form.form_token
    caplog.set_level(logging.DEBUG)

    start(client, pending_form)
    questions = importlib.import_module(f'app.blueprints.forms.{pending_form.form_name}.questions').QUESTIONS
    for number in range(1, len(questions) + 1):
        assert client.post(url(pending_form, 'save-answer'), json={'question_id': number, 'answer': 3}).status_code == 200
        if number == 2:
            assert client.get(url(pending_form, 'intro')).status_code == 302  # resume
    completed = client.post(url(pending_form, 'complete'), json={})
    assert completed.status_code == 200 and completed.json['success']
    client.get(completed.json['redirect_url'])
    client.get(url(pending_form, 'intro'))  # a completed form's link
    client.get(f'/{pending_form.form_name}/intro?token={token[:-1]}x&prof={pending_form.professional_id}')  # a wrong token

    text = '\n'.join(record.getMessage() for record in caplog.records)
    assert token[:8] not in text and token[-8:] not in text
    # Operators still see which form a session was for.
    assert f'Created session for {pending_form.form_name}' in text


def test_a_failed_pdf_download_hides_the_share_token(authenticated_client, completed_result, capsys, caplog):
    error = Exception('Page.goto failed at http://localhost:5000/resultados/x?print_mode=1&token=SECRET-SHARE-TOKEN')
    with patch('app.blueprints.results.pdf_utils.generate_pdf_response_from_url', side_effect=error):
        authenticated_client.get(f'/resultados/{completed_result.short_id}/pdf')
    assert 'SECRET-SHARE-TOKEN' not in capsys.readouterr().out + caplog.text


def test_a_refused_recipient_and_the_reply_address_are_not_written_to_the_log(app_context, caplog):
    import smtplib
    from app.email_service import send_email
    caplog.set_level(logging.INFO)
    settings = {'MAIL_SERVER': 'smtp.example.test', 'MAIL_PORT': 587, 'MAIL_USERNAME': 'user', 'MAIL_PASSWORD': 'password',
                'MAIL_DEFAULT_SENDER': 'sender@example.test'}
    with patch('app.email_service.smtplib.SMTP') as smtp:
        smtp.return_value.send_message.side_effect = smtplib.SMTPRecipientsRefused({'maria.souza@example.test': (550, b'no')})
        assert send_email('Subject', ['maria.souza@example.test'], '<p></p>', custom_settings=settings,
                          reply_to='joao.lima@example.test') is False
    assert 'Reply-To' in caplog.text
    assert 'maria.souza@example.test' not in caplog.text and 'joao.lima@example.test' not in caplog.text


def test_deleting_a_patient_logs_its_number_not_its_name(admin_client, sample_patient, caplog):
    caplog.set_level(logging.INFO)
    name, number = sample_patient.name, sample_patient.id
    admin_client.post(f'/admin/delete-patient/{number}')
    assert name not in caplog.text
