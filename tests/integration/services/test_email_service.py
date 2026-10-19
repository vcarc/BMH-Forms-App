"""
Unit tests for email service.
Tests all email functionality including sending, configuration validation, and error handling.
"""

import pytest
import ssl
import smtplib
from unittest.mock import patch, MagicMock, mock_open
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from app.email_service import send_email, is_email_configured, get_patient_first_name
from app.models import Patient
from app.extensions import db


@pytest.mark.usefixtures("app_context")
class TestEmailService:
    """Test cases for email service."""

    def test_is_email_configured_with_settings(self):
        """Test email configuration check with custom settings."""
        # Test with complete configuration
        complete_settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123'
        }

        assert is_email_configured(complete_settings) == True

        # Test with missing server
        incomplete_settings = {
            'MAIL_SERVER': None,
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123'
        }

        assert is_email_configured(incomplete_settings) == False

        # Test with missing port
        incomplete_settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': None,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123'
        }

        assert is_email_configured(incomplete_settings) == False

        # Test with missing username
        incomplete_settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': None,
            'MAIL_PASSWORD': 'password123'
        }

        assert is_email_configured(incomplete_settings) == False

        # Test with missing password
        incomplete_settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': None
        }

        assert is_email_configured(incomplete_settings) == False

    def test_is_email_configured_with_app_config(self):
        """Test email configuration check with app config."""
        complete_config = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123'
        }

        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = complete_config

            assert is_email_configured() == True

        incomplete_config = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': None
        }

        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = incomplete_config

            assert is_email_configured() == False

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_success(self, mock_smtp):
        """Test successful email sending."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1><p>This is a test email.</p>"

        result = send_email(subject, recipients, html_body, custom_settings=settings)

        assert result == True

        # Verify SMTP was called correctly
        mock_smtp.assert_called_once_with('smtp.gmail.com', 587, timeout=15)
        mock_server.starttls.assert_called_once()
        tls_context = mock_server.starttls.call_args.kwargs['context']
        assert tls_context.verify_mode == ssl.CERT_REQUIRED
        assert tls_context.check_hostname is True
        mock_server.close.assert_called_once()
        mock_server.login.assert_called_once_with('test@gmail-com.example.test', 'password123')
        mock_server.send_message.assert_called_once()
        mock_server.quit.assert_called_once()

    @pytest.mark.parametrize("error", [
        ssl.SSLCertVerificationError("Untrusted or mismatched certificate"),
        smtplib.SMTPNotSupportedError("STARTTLS unavailable"),
        TimeoutError("TLS handshake timed out"),
    ])
    @patch('app.email_service.smtplib.SMTP')
    def test_tls_failure_never_authenticates_or_falls_back(self, mock_smtp, error):
        server = mock_smtp.return_value
        server.starttls.side_effect = error
        settings = {
            'MAIL_SERVER': 'smtp.example.test', 'MAIL_PORT': 587,
            'MAIL_USERNAME': 'synthetic', 'MAIL_PASSWORD': 'synthetic',
            'MAIL_DEFAULT_SENDER': 'sender@example.test', 'MAIL_USE_TLS': True,
        }
        assert send_email('Test', ['recipient@example.test'], '<p>Test</p>',
                          custom_settings=settings) is False
        server.starttls.assert_called_once()
        server.login.assert_not_called()
        server.send_message.assert_not_called()
        server.close.assert_called_once()

    @patch('app.email_service.smtplib.SMTP')
    def test_quit_disconnect_does_not_mark_accepted_message_as_failed(self, mock_smtp):
        server = mock_smtp.return_value
        server.quit.side_effect = smtplib.SMTPServerDisconnected('QUIT disconnected')
        settings = {
            'MAIL_SERVER': 'smtp.example.test', 'MAIL_PORT': 587,
            'MAIL_USERNAME': 'synthetic', 'MAIL_PASSWORD': 'synthetic',
            'MAIL_DEFAULT_SENDER': 'sender@example.test', 'MAIL_USE_TLS': True,
        }
        assert send_email('Test', ['recipient@example.test'], '<p>Test</p>',
                          custom_settings=settings) is True
        server.send_message.assert_called_once()
        server.close.assert_called_once()

    @patch('app.email_service.smtplib.SMTP')
    @patch('app.email_service.MIMEMultipart')
    def test_send_email_with_attachments(self, mock_mime_multipart, mock_smtp):
        """Test email sending with attachments."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Mock MIMEMultipart object
        mock_msg = MagicMock()
        mock_mime_multipart.return_value = mock_msg

        # Mock attachment
        mock_attachment = MagicMock()

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject with Attachment"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email with Attachment</h1>"
        attachments = [mock_attachment]

        result = send_email(subject, recipients, html_body, custom_settings=settings, attachments=attachments)

        assert result == True

        # Verify attachment was added to the message
        mock_msg.attach.assert_called_with(mock_attachment)

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_with_reply_to(self, mock_smtp):
        """Test email sending with reply-to address."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject with Reply-To"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email with Reply-To</h1>"
        reply_to = "professional@example.com"

        result = send_email(subject, recipients, html_body, custom_settings=settings, reply_to=reply_to)

        assert result == True

        # Verify email was sent
        mock_server.send_message.assert_called_once()

        # Get the sent message to verify reply-to header
        sent_message = mock_server.send_message.call_args[0][0]
        assert sent_message['Reply-To'] == reply_to

    def test_send_email_not_configured(self):
        """Test email sending when not configured."""
        # Test configuration
        settings = {
            'MAIL_SERVER': None,
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test'
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"

        result = send_email(subject, recipients, html_body, custom_settings=settings)

        assert result == False

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_smtp_error(self, mock_smtp):
        """Test email sending with SMTP error."""
        # Mock SMTP server to raise exception
        mock_smtp.side_effect = TimeoutError("SMTP greeting timed out")

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"

        result = send_email(subject, recipients, html_body, custom_settings=settings)

        assert result == False

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_login_error(self, mock_smtp):
        """Test email sending with login error."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Authentication failed")
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'wrongpassword',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"

        result = send_email(subject, recipients, html_body, custom_settings=settings)

        assert result is False
        mock_server.send_message.assert_not_called()
        mock_server.close.assert_called_once()

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_send_error(self, mock_smtp):
        """Test email sending with send error."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_server.send_message.side_effect = Exception("Send failed")
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"

        result = send_email(subject, recipients, html_body, custom_settings=settings)

        assert result is False
        mock_server.quit.assert_not_called()
        mock_server.close.assert_called_once()

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_multiple_recipients(self, mock_smtp):
        """Test email sending to multiple recipients."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient1@example.com", "recipient2@example.com", "recipient3@example.com"]
        html_body = "<h1>Test Email</h1>"

        result = send_email(subject, recipients, html_body, custom_settings=settings)

        assert result == True

        # Verify email was sent
        mock_server.send_message.assert_called_once()

        # Get the sent message to verify recipients
        sent_message = mock_server.send_message.call_args[0][0]
        assert sent_message['To'] == "recipient1@example.com, recipient2@example.com, recipient3@example.com"

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_without_tls(self, mock_smtp):
        """Test email sending without TLS."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Test configuration without TLS
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': False
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"

        result = send_email(subject, recipients, html_body, custom_settings=settings)

        assert result == True

        # Verify TLS was not started
        mock_server.starttls.assert_not_called()

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_with_none_attachments(self, mock_smtp):
        """Test email sending with None attachments."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data with None attachments
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"
        attachments = [None, "valid_attachment", None]

        result = send_email(subject, recipients, html_body, custom_settings=settings, attachments=attachments)

        assert result == True

        # Verify email was sent (None attachments should be skipped)
        mock_server.send_message.assert_called_once()

    def test_get_patient_first_name_success(self, app_context):
        """Test getting patient first name successfully."""
        # Create patient
        patient = Patient(
            name="João Silva Santos",
            email="joao@example.com",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Test getting first name
        first_name = get_patient_first_name("joao@example.com")

        assert first_name == "João"

    def test_get_patient_first_name_single_name(self, app_context):
        """Test getting patient first name with single name."""
        # Create patient with single name
        patient = Patient(
            name="Maria",
            email="maria@example.com",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Test getting first name
        first_name = get_patient_first_name("maria@example.com")

        assert first_name == "Maria"

    def test_get_patient_first_name_nonexistent_patient(self, app_context):
        """Test getting first name for nonexistent patient."""
        first_name = get_patient_first_name("nonexistent@example.com")

        assert first_name == ""

    def test_get_patient_first_name_no_name(self, app_context):
        """Test getting first name for patient with no name."""
        # Create patient with no name
        patient = Patient(
            name="",
            email="noname@example.com",
            professional_id=1
        )
        db.session.add(patient)
        db.session.commit()

        # Test getting first name
        first_name = get_patient_first_name("noname@example.com")

        assert first_name == ""

    def test_get_patient_first_name_database_error(self, app_context):
        """Test getting first name with database error."""
        with patch('app.models.Patient.query') as mock_query:
            mock_query.filter_by.side_effect = Exception("Database error")

            first_name = get_patient_first_name("test@example.com")

            assert first_name == ""

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_message_structure(self, mock_smtp):
        """Test email message structure."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1><p>This is a test email.</p>"

        send_email(subject, recipients, html_body, custom_settings=settings)

        # Get the sent message
        sent_message = mock_server.send_message.call_args[0][0]

        # Verify message structure
        assert isinstance(sent_message, MIMEMultipart)
        assert sent_message['From'] == "360BMH <test@gmail-com.example.test>"
        assert sent_message['To'] == "recipient@example.com"
        assert sent_message['Subject'] == "Test Subject"

        # Verify HTML body is attached
        assert len(sent_message.get_payload()) == 1
        payload = sent_message.get_payload()[0]
        assert isinstance(payload, MIMEText)
        assert payload.get_content_type() == 'text/html'
        assert payload.get_payload() == html_body

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_logging(self, mock_smtp):
        """Test email sending logging."""
        # Mock SMTP server
        mock_server = MagicMock()
        mock_smtp.return_value = mock_server

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"

        with patch('app.email_service.logging') as mock_logging:
            send_email(subject, recipients, html_body, custom_settings=settings)

            # Verify logging calls
            mock_logging.info.assert_called()
            assert any("Sending email to" in str(call) for call in mock_logging.info.call_args_list)
            assert any("Email sent successfully" in str(call) for call in mock_logging.info.call_args_list)

    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_error_logging(self, mock_smtp):
        """Test email sending error logging."""
        # Mock SMTP server to raise exception
        mock_smtp.side_effect = Exception("SMTP error")

        # Test configuration
        settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123',
            'MAIL_DEFAULT_SENDER': 'test@gmail-com.example.test',
            'MAIL_USE_TLS': True
        }

        # Test data
        subject = "Test Subject"
        recipients = ["recipient@example.com"]
        html_body = "<h1>Test Email</h1>"

        with patch('app.email_service.logging') as mock_logging:
            result = send_email(subject, recipients, html_body, custom_settings=settings)

            assert result == False
            mock_logging.error.assert_called()
            assert "Error sending email" in str(mock_logging.error.call_args)

    def test_send_email_configuration_validation(self):
        """Test email configuration validation edge cases."""
        # Test with empty strings
        empty_settings = {
            'MAIL_SERVER': '',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123'
        }

        assert is_email_configured(empty_settings) == False

        # Test with zero port
        zero_port_settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 0,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': 'password123'
        }

        assert is_email_configured(zero_port_settings) == False

        # Test with empty username
        empty_username_settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': '',
            'MAIL_PASSWORD': 'password123'
        }

        assert is_email_configured(empty_username_settings) == False

        # Test with empty password
        empty_password_settings = {
            'MAIL_SERVER': 'smtp.gmail.com',
            'MAIL_PORT': 587,
            'MAIL_USERNAME': 'test@gmail-com.example.test',
            'MAIL_PASSWORD': ''
        }

        assert is_email_configured(empty_password_settings) == False
