"""Email contracts using real MIME messages and a mocked SMTP transport."""

import smtplib
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from unittest.mock import patch

import pytest

from app.email_service import get_patient_first_name, is_email_configured, send_email
from app.extensions import db
from app.models import Patient


@pytest.fixture
def mail_settings():
    return {
        'MAIL_SERVER': 'smtp.example.test', 'MAIL_PORT': 587,
        'MAIL_USERNAME': 'synthetic-user', 'MAIL_PASSWORD': 'synthetic-password',
        'MAIL_DEFAULT_SENDER': 'sender@example.test', 'MAIL_USE_TLS': True,
    }


class TestEmailService:
    def test_configuration_requires_all_connection_fields(self, mail_settings):
        assert is_email_configured(mail_settings) is True
        for field in ('MAIL_SERVER', 'MAIL_PORT', 'MAIL_USERNAME', 'MAIL_PASSWORD'):
            for missing in (None, ''):
                assert is_email_configured(dict(mail_settings, **{field: missing})) is False
        assert is_email_configured(dict(mail_settings, MAIL_PORT=0)) is False

    def test_configuration_uses_application_settings(self, app_context, monkeypatch, mail_settings):
        for key, value in mail_settings.items():
            monkeypatch.setitem(app_context.config, key, value)
        assert is_email_configured() is True
        monkeypatch.setitem(app_context.config, 'MAIL_PASSWORD', None)
        assert is_email_configured() is False

    @patch('app.email_service.smtplib.SMTP')
    def test_send_preserves_message_and_verifies_tls(self, smtp, mail_settings):
        body = '<h1>Olá</h1><p>Relatório sintético.</p>'
        assert send_email('Relatório', ['recipient@example.test'], body,
                          custom_settings=mail_settings) is True
        smtp.assert_called_once_with('smtp.example.test', 587, timeout=15)
        server = smtp.return_value
        server.starttls.assert_called_once()
        context = server.starttls.call_args.kwargs['context']
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True
        server.login.assert_called_once_with('synthetic-user', 'synthetic-password')
        server.send_message.assert_called_once()
        server.quit.assert_called_once()
        server.close.assert_called_once()
        message = server.send_message.call_args.args[0]
        assert isinstance(message, MIMEMultipart)
        assert message['From'] == '360BMH <sender@example.test>'
        assert message['To'] == 'recipient@example.test'
        assert message['Subject'] == 'Relatório'
        assert message['Reply-To'] is None
        assert len(message.get_payload()) == 1
        html = message.get_payload()[0]
        assert html.get_content_type() == 'text/html'
        assert html.get_payload(decode=True).decode(html.get_content_charset()) == body
        operations = [item[0] for item in server.method_calls]
        assert operations.index('starttls') < operations.index('login') < operations.index('send_message')

    @patch('app.email_service.smtplib.SMTP')
    def test_pdf_attachment_recipients_and_reply_to_survive_message_assembly(self, smtp, mail_settings):
        pdf = b'%PDF-1.4 synthetic report'
        attachment = MIMEApplication(pdf, _subtype='pdf')
        attachment.add_header('Content-Disposition', 'attachment', filename='report.pdf')
        recipients = ['first@example.test', 'second@example.test']
        assert send_email('Report', recipients, '<p>Report</p>', custom_settings=mail_settings,
                          attachments=[None, attachment, None], reply_to='professional@example.test') is True
        smtp.return_value.send_message.assert_called_once()
        message = smtp.return_value.send_message.call_args.args[0]
        assert message['To'] == ', '.join(recipients)
        assert message['Reply-To'] == 'professional@example.test'
        parts = message.get_payload()
        assert len(parts) == 2
        assert parts[0].get_content_type() == 'text/html'
        assert parts[1].get_content_type() == 'application/pdf'
        assert parts[1].get_filename() == 'report.pdf'
        assert parts[1].get_payload(decode=True) == pdf

    @patch('app.email_service.smtplib.SMTP')
    def test_unconfigured_mail_never_opens_connection(self, smtp, mail_settings):
        mail_settings['MAIL_SERVER'] = None
        assert send_email('Test', ['recipient@example.test'], '<p>Test</p>',
                          custom_settings=mail_settings) is False
        smtp.assert_not_called()

    @pytest.mark.parametrize('stage', ['connect', 'login', 'send_message'])
    @patch('app.email_service.smtplib.SMTP')
    def test_transport_failure_returns_false_and_closes_connection(self, smtp, stage, mail_settings):
        server = smtp.return_value
        if stage == 'connect':
            smtp.side_effect = TimeoutError('SMTP greeting timed out')
        elif stage == 'login':
            server.login.side_effect = smtplib.SMTPAuthenticationError(535, b'Authentication failed')
        else:
            server.send_message.side_effect = smtplib.SMTPException('Send failed')
        assert send_email('Test', ['recipient@example.test'], '<p>Test</p>',
                          custom_settings=mail_settings) is False
        server.quit.assert_not_called()
        if stage == 'connect':
            server.login.assert_not_called()
            server.close.assert_not_called()
        else:
            server.close.assert_called_once()
        if stage != 'send_message':
            server.send_message.assert_not_called()

    @pytest.mark.parametrize('error', [
        ssl.SSLCertVerificationError('Untrusted or mismatched certificate'),
        smtplib.SMTPNotSupportedError('STARTTLS unavailable'),
        TimeoutError('TLS handshake timed out'),
    ])
    @patch('app.email_service.smtplib.SMTP')
    def test_tls_failure_never_authenticates_or_falls_back(self, smtp, error, mail_settings):
        server = smtp.return_value
        server.starttls.side_effect = error
        assert send_email('Test', ['recipient@example.test'], '<p>Test</p>',
                          custom_settings=mail_settings) is False
        smtp.assert_called_once()
        server.starttls.assert_called_once()
        server.login.assert_not_called()
        server.send_message.assert_not_called()
        server.close.assert_called_once()

    @patch('app.email_service.smtplib.SMTP')
    def test_quit_disconnect_does_not_mark_accepted_message_as_failed(self, smtp, mail_settings):
        server = smtp.return_value
        server.quit.side_effect = smtplib.SMTPServerDisconnected('QUIT disconnected')
        assert send_email('Test', ['recipient@example.test'], '<p>Test</p>',
                          custom_settings=mail_settings) is True
        server.send_message.assert_called_once()
        server.close.assert_called_once()

    @patch('app.email_service.smtplib.SMTP')
    def test_local_mail_can_explicitly_disable_tls(self, smtp, mail_settings):
        mail_settings['MAIL_USE_TLS'] = False
        assert send_email('Test', ['recipient@example.test'], '<p>Test</p>',
                          custom_settings=mail_settings) is True
        smtp.return_value.starttls.assert_not_called()
        smtp.return_value.send_message.assert_called_once()

    @pytest.mark.parametrize('name,expected', [
        ('Synthetic Patient', 'Synthetic'), ('Placeholder', 'Placeholder'), ('', ''),
    ])
    def test_patient_first_name(self, app_context, confirmed_user, name, expected):
        patient = Patient(name=name, email='patient@example.test', professional_id=confirmed_user.id)
        db.session.add(patient)
        db.session.commit()
        assert get_patient_first_name(patient.email) == expected

    def test_missing_patient_has_no_first_name(self, app_context):
        assert get_patient_first_name('missing@example.test') == ''

    def test_patient_lookup_failure_has_no_first_name(self, app_context):
        with patch('app.models.Patient.query') as query:
            query.filter_by.side_effect = RuntimeError('Synthetic database error')
            assert get_patient_first_name('patient@example.test') == ''
