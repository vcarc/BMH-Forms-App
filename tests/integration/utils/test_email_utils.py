"""
Test email utility functions for BMH Forms App
Tests email sending, configuration checking, and attachment handling
"""

import pytest
from unittest.mock import Mock, patch, MagicMock
from email.mime.application import MIMEApplication
from app.email_service import send_email, is_email_configured
from app.blueprints.auth.utils import send_confirmation_email, send_reset_email
from app.blueprints.forms_management.utils import send_forms_email
from app.blueprints.shared_results.utils import send_otp_email
from app.models import User
from app.extensions import db


class TestEmailConfiguration:
    """Test email configuration checking"""
    
    def test_is_email_configured_with_all_settings(self, app_context):
        """Test email configuration check when all settings are present"""
        # Mock app config with all required settings
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': 'smtp.gmail.com',
                'MAIL_PORT': 587,
                'MAIL_USERNAME': 'test@example.com',
                'MAIL_PASSWORD': 'password123'
            }
            
            result = is_email_configured()
            assert result is True
    
    def test_is_email_configured_missing_server(self, app_context):
        """Test email configuration check when server is missing"""
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': None,
                'MAIL_PORT': 587,
                'MAIL_USERNAME': 'test@example.com',
                'MAIL_PASSWORD': 'password123'
            }
            
            result = is_email_configured()
            assert result is False
    
    def test_is_email_configured_with_custom_settings(self, app_context):
        """Test email configuration check with custom settings parameter"""
        custom_settings = {
            'MAIL_SERVER': 'smtp.custom.com',
            'MAIL_PORT': 465,
            'MAIL_USERNAME': 'custom@example.com',
            'MAIL_PASSWORD': 'custompass'
        }
        
        result = is_email_configured(custom_settings)
        assert result is True
        
        # Test with missing setting
        custom_settings['MAIL_SERVER'] = None
        result = is_email_configured(custom_settings)
        assert result is False


class TestSendEmail:
    """Test core email sending functionality"""
    
    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_success(self, mock_smtp, app_context):
        """Test successful email sending"""
        # Mock SMTP server
        mock_server = Mock()
        mock_smtp.return_value = mock_server
        
        # Mock app config
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': 'smtp.gmail.com',
                'MAIL_PORT': 587,
                'MAIL_USERNAME': 'test@example.com',
                'MAIL_PASSWORD': 'password123',
                'MAIL_DEFAULT_SENDER': 'noreply@example.com',
                'MAIL_USE_TLS': True
            }
            
            result = send_email(
                subject="Test Subject",
                recipients=["recipient@example.com"],
                html_body="<h1>Test Email</h1>"
            )
            
            assert result is True
            mock_smtp.assert_called_once_with('smtp.gmail.com', 587, timeout=15)
            mock_server.starttls.assert_called_once()
            mock_server.login.assert_called_once_with('test@example.com', 'password123')
            mock_server.send_message.assert_called_once()
            mock_server.quit.assert_called_once()
    
    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_with_reply_to(self, mock_smtp, app_context):
        """Test email sending with reply-to header"""
        mock_server = Mock()
        mock_smtp.return_value = mock_server
        
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': 'smtp.gmail.com',
                'MAIL_PORT': 587,
                'MAIL_USERNAME': 'test@example.com',
                'MAIL_PASSWORD': 'password123',
                'MAIL_DEFAULT_SENDER': 'noreply@example.com',
                'MAIL_USE_TLS': True
            }
            
            result = send_email(
                subject="Test Subject",
                recipients=["recipient@example.com"],
                html_body="<h1>Test Email</h1>",
                reply_to="professional@example.com"
            )
            
            assert result is True
            mock_server.send_message.assert_called_once()
            assert mock_server.send_message.call_args.args[0]["Reply-To"] == "professional@example.com"
    
    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_with_attachments(self, mock_smtp, app_context):
        """Test email sending with PDF attachments"""
        mock_server = Mock()
        mock_smtp.return_value = mock_server
        
        # Create a mock PDF attachment
        pdf_attachment = MIMEApplication(b"fake pdf content", _subtype="pdf")
        pdf_attachment.add_header('Content-Disposition', 'attachment', filename="test.pdf")
        
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': 'smtp.gmail.com',
                'MAIL_PORT': 587,
                'MAIL_USERNAME': 'test@example.com',
                'MAIL_PASSWORD': 'password123',
                'MAIL_DEFAULT_SENDER': 'noreply@example.com',
                'MAIL_USE_TLS': True
            }
            
            result = send_email(
                subject="Test with Attachment",
                recipients=["recipient@example.com"],
                html_body="<h1>Email with PDF</h1>",
                attachments=[pdf_attachment]
            )
            
            assert result is True
    
    def test_send_email_not_configured(self, app_context):
        """Test email sending when email is not configured"""
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': None,
                'MAIL_PORT': None,
                'MAIL_USERNAME': None,
                'MAIL_PASSWORD': None
            }
            
            result = send_email(
                subject="Test Subject",
                recipients=["recipient@example.com"],
                html_body="<h1>Test Email</h1>"
            )
            
            assert result is False
    
    @patch('app.email_service.smtplib.SMTP')
    def test_send_email_smtp_error(self, mock_smtp, app_context):
        """Test email sending with SMTP error"""
        # Mock SMTP to raise an exception
        mock_smtp.side_effect = Exception("SMTP connection failed")
        
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': 'smtp.gmail.com',
                'MAIL_PORT': 587,
                'MAIL_USERNAME': 'test@example.com',
                'MAIL_PASSWORD': 'password123',
                'MAIL_DEFAULT_SENDER': 'noreply@example.com',
                'MAIL_USE_TLS': True
            }
            
            result = send_email(
                subject="Test Subject",
                recipients=["recipient@example.com"],
                html_body="<h1>Test Email</h1>"
            )
            
            assert result is False


class TestAuthEmailUtils:
    """Test authentication-related email utilities"""
    
    @patch('app.blueprints.auth.utils.send_email')
    @patch('app.blueprints.auth.utils.is_email_configured')
    def test_send_confirmation_email_success(self, mock_is_configured, mock_send_email, app_context):
        """Test successful confirmation email sending"""
        mock_is_configured.return_value = True
        mock_send_email.return_value = True
        
        user = User(
            email="test@example.com",
            full_name="Test User",
            password_hash="hash123"
        )
        
        result = send_confirmation_email(user, "test-token-123")
        
        assert result is True
        mock_send_email.assert_called_once()
        
        # Verify email parameters
        call_args = mock_send_email.call_args
        assert call_args[1]['subject'] == 'Confirme sua conta - 360BMH'
        assert call_args[1]['recipients'] == ['test@example.com']
        assert 'test-token-123' in call_args[1]['html_body']
    
    @patch('app.blueprints.auth.utils.is_email_configured')
    def test_send_confirmation_email_not_configured(self, mock_is_configured, app_context):
        """Test confirmation email when email is not configured"""
        mock_is_configured.return_value = False
        
        user = User(email="test@example.com", full_name="Test User")
        result = send_confirmation_email(user, "test-token-123")
        
        assert result is False
    
    @patch('app.blueprints.auth.utils.send_email')
    @patch('app.blueprints.auth.utils.is_email_configured')
    def test_send_reset_email_success(self, mock_is_configured, mock_send_email, app_context):
        """Test successful password reset email sending"""
        mock_is_configured.return_value = True
        mock_send_email.return_value = True
        
        user = User(
            email="reset@example.com",
            full_name="Reset User",
            password_hash="hash123"
        )
        
        result = send_reset_email(user, "reset-token-456")
        
        assert result is True
        mock_send_email.assert_called_once()
        
        # Verify email parameters
        call_args = mock_send_email.call_args
        assert call_args[1]['subject'] == 'Redefinição de Senha - 360BMH'
        assert call_args[1]['recipients'] == ['reset@example.com']
        assert 'reset-token-456' in call_args[1]['html_body']
    
    @patch('app.blueprints.auth.utils.send_email')
    @patch('app.blueprints.auth.utils.is_email_configured')
    def test_send_reset_email_failure(self, mock_is_configured, mock_send_email, app_context):
        """Test password reset email sending failure"""
        mock_is_configured.return_value = True
        mock_send_email.return_value = False
        
        user = User(email="reset@example.com", full_name="Reset User")
        result = send_reset_email(user, "reset-token-456")
        
        assert result is False


class TestFormsManagementEmailUtils:
    """Test forms management email utilities"""
    
    @patch('app.blueprints.forms_management.utils.send_email')
    @patch('app.blueprints.forms_management.utils.is_email_configured')
    def test_send_forms_email_success(self, mock_is_configured, mock_send_email, app_context):
        """Test successful forms email sending"""
        mock_is_configured.return_value = True
        mock_send_email.return_value = True
        
        result = send_forms_email(
            recipient_email="patient@example.com",
            patient_name="João Silva",
            selected_forms=["form1", "form2"],
            form_links=["http://example.com/form1"],
            professional_name="Dr. Maria",
            professional_email="dr.maria@example.com"
        )
        
        assert result is True
        mock_send_email.assert_called_once()
        
        # Verify email parameters
        call_args = mock_send_email.call_args
        assert 'suas avaliações' in call_args[1]['subject']  # Multiple forms
        assert call_args[1]['recipients'] == ['patient@example.com']
        assert call_args[1]['reply_to'] == 'dr.maria@example.com'
        assert 'João' in call_args[1]['html_body']  # Patient first name
    
    @patch('app.blueprints.forms_management.utils.send_email')
    @patch('app.blueprints.forms_management.utils.is_email_configured')
    def test_send_forms_email_single_form(self, mock_is_configured, mock_send_email, app_context):
        """Test forms email with single form"""
        mock_is_configured.return_value = True
        mock_send_email.return_value = True
        
        result = send_forms_email(
            recipient_email="patient@example.com",
            patient_name="João Silva",
            selected_forms=["form1"],  # Single form
            form_links=["http://example.com/form1"],
            professional_name="Dr. Maria"
        )
        
        assert result is True
        
        # Verify subject for single form
        call_args = mock_send_email.call_args
        assert 'sua avaliação' in call_args[1]['subject']  # Singular
        assert 'suas avaliações' not in call_args[1]['subject']  # Not plural
    
    @patch('app.blueprints.forms_management.utils.is_email_configured')
    def test_send_forms_email_not_configured(self, mock_is_configured, app_context):
        """Test forms email when email is not configured"""
        mock_is_configured.return_value = False
        
        result = send_forms_email(
            recipient_email="patient@example.com",
            patient_name="João Silva",
            selected_forms=["form1"],
            form_links=["http://example.com/form1"],
            professional_name="Dr. Maria"
        )
        
        assert result is False


class TestSharedResultsEmailUtils:
    """Test shared results email utilities"""
    
    @patch('app.blueprints.shared_results.utils.send_email')
    def test_send_otp_email_success(self, mock_send_email, app_context):
        """Test successful OTP email sending"""
        mock_send_email.return_value = True
        
        result = send_otp_email("patient@example.com", "123456")
        
        assert result is True
        mock_send_email.assert_called_once()
        
        # Verify email parameters
        call_args = mock_send_email.call_args
        assert call_args[1]['subject'] == 'Código de Verificação - 360BMH'
        assert call_args[1]['recipients'] == ['patient@example.com']
        assert '123456' in call_args[1]['html_body']
    
    @patch('app.blueprints.shared_results.utils.send_email')
    def test_send_otp_email_failure(self, mock_send_email, app_context):
        """Test OTP email sending failure"""
        mock_send_email.return_value = False
        
        result = send_otp_email("patient@example.com", "123456")
        
        assert result is False


class TestEmailUtilsIntegration:
    """Test integration between different email utilities"""
    
    @patch('smtplib.SMTP')
    def test_email_workflow_integration(self, mock_smtp, app_context):
        """Test complete email workflow integration"""
        # Mock SMTP server
        mock_server = Mock()
        mock_smtp.return_value = mock_server
        
        # Mock app config
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': 'smtp.gmail.com',
                'MAIL_PORT': 587,
                'MAIL_USERNAME': 'test@example.com',
                'MAIL_PASSWORD': 'password123',
                'MAIL_DEFAULT_SENDER': 'noreply@example.com',
                'MAIL_USE_TLS': True
            }
            
            # Test configuration check
            assert is_email_configured() is True
            
            # Test basic email sending
            result = send_email(
                subject="Integration Test",
                recipients=["integration@example.com"],
                html_body="<p>Integration test email</p>"
            )
            assert result is True
            
            # Verify SMTP interactions
            mock_smtp.assert_called_with('smtp.gmail.com', 587, timeout=15)
            mock_server.starttls.assert_called()
            mock_server.login.assert_called_with('test@example.com', 'password123')
            mock_server.send_message.assert_called()
            mock_server.quit.assert_called()
    
    def test_email_error_handling_consistency(self, app_context):
        """Test that all email utilities handle errors consistently"""
        # Test with email not configured
        with patch('app.email_service.current_app') as mock_app:
            mock_app.config = {
                'MAIL_SERVER': None,
                'MAIL_PORT': None,
                'MAIL_USERNAME': None,
                'MAIL_PASSWORD': None
            }
            
            # All email functions should return False when not configured
            assert is_email_configured() is False
            
            result = send_email("Test", ["test@example.com"], "Test body")
            assert result is False
            
            # Auth email functions should also return False
            user = User(email="test@example.com", full_name="Test User")
            
            with patch('app.blueprints.auth.utils.is_email_configured', return_value=False):
                assert send_confirmation_email(user, "token") is False
                assert send_reset_email(user, "token") is False
            
            # Forms management should also return False
            with patch('app.blueprints.forms_management.utils.is_email_configured', return_value=False):
                result = send_forms_email(
                    "patient@example.com", "Patient", ["form1"], 
                    ["http://link"], "Professional"
                )
                assert result is False 