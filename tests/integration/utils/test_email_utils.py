"""
Test email utility functions for BMH Forms App
Tests email sending, configuration checking, and attachment handling
"""

from unittest.mock import patch
from app.services.auth_helpers import send_confirmation_email, send_reset_email
from app.blueprints.forms_management.utils import send_forms_email
from app.blueprints.shared_results.utils import send_otp_email
from app.models import User






class TestAuthEmailUtils:
    """Test authentication-related email utilities"""


    @patch('app.services.auth_helpers.is_email_configured')
    def test_send_confirmation_email_not_configured(self, mock_is_configured, app_context):
        """Test confirmation email when email is not configured"""
        mock_is_configured.return_value = False

        user = User(email="test@example.com", full_name="Test User")
        result = send_confirmation_email(user, "test-token-123")

        assert result is False


    @patch('app.services.auth_helpers.send_email')
    @patch('app.services.auth_helpers.is_email_configured')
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
            patient_name="Synthetic Patient",
            selected_forms=["form1", "form2"],
            form_links=["https://synthetic.example.test/form1?token=synthetic"],
            professional_name="Synthetic Professional",
            professional_email="professional@example.test"
        )

        assert result is True
        mock_send_email.assert_called_once()

        # Verify email parameters
        call_args = mock_send_email.call_args
        assert 'suas avaliações' in call_args[1]['subject']  # Multiple forms
        assert call_args[1]['recipients'] == ['patient@example.com']
        assert call_args[1]['reply_to'] == 'professional@example.test'
        assert 'https://synthetic.example.test/form1?token=synthetic' in call_args[1]['html_body']
        assert 'Synthetic' in call_args[1]['html_body']  # Patient first name

    @patch('app.blueprints.forms_management.utils.send_email')
    @patch('app.blueprints.forms_management.utils.is_email_configured')
    def test_send_forms_email_single_form(self, mock_is_configured, mock_send_email, app_context):
        """Test forms email with single form"""
        mock_is_configured.return_value = True
        mock_send_email.return_value = True

        result = send_forms_email(
            recipient_email="patient@example.com",
            patient_name="Synthetic Patient",
            selected_forms=["form1"],  # Single form
            form_links=["https://synthetic.example.test/form1?token=synthetic"],
            professional_name="Synthetic Professional"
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
            patient_name="Synthetic Patient",
            selected_forms=["form1"],
            form_links=["https://synthetic.example.test/form1?token=synthetic"],
            professional_name="Synthetic Professional"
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
