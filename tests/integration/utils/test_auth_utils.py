"""
Test authentication utility functions for BMH Forms App
Tests all validation, sanitization, and security functions
"""


import pytest

from app.services.auth_helpers import (
    sanitize_input,
    validate_email_format,
    validate_name_format,
    validate_password_strength,
    validate_cpf,
    mask_email,
    is_recaptcha_configured,
    generate_email_verification_token,
    validate_email_verification_token,
    generate_reset_token,
    validate_reset_token
)


class TestInputSanitization:
    """Test input sanitization functions"""
    
    def test_sanitize_basic_input(self, app_context):
        """Test basic input sanitization"""
        # Normal input
        result = sanitize_input("normal text")
        assert result == "normal text"
        
        # HTML escaping
        result = sanitize_input("<script>alert('xss')</script>")
        assert "&lt;script&gt;" in result
        assert "alert(&#39;xss&#39;)" in result
        
        # Whitespace trimming
        result = sanitize_input("  spaced text  ")
        assert result == "spaced text"
        
        # None input
        result = sanitize_input(None)
        assert result == ""
    
    def test_sanitize_with_length_limit(self, app_context):
        """Test sanitization with length limits"""
        long_text = "a" * 100
        result = sanitize_input(long_text, max_length=10)
        assert len(result) == 10
        assert result == "aaaaaaaaaa"
    
    def test_sanitize_allow_html(self, app_context):
        """Test sanitization with HTML allowed"""
        html_input = "<b>bold text</b>"
        result = sanitize_input(html_input, allow_html=True)
        assert result == "<b>bold text</b>"
        
        result = sanitize_input(html_input, allow_html=False)
        assert "&lt;b&gt;" in result


class TestEmailValidation:
    """Test email validation functions"""
    
    def test_valid_emails(self, app_context):
        """Test valid email formats"""
        valid_emails = [
            "test@example.com",
            "user.name@domain-co-uk.example.test",
            "user+tag@example.org",
            "123@numbers-com.example.test"
        ]
        
        for email in valid_emails:
            result = validate_email_format(email)
            assert result['valid'] is True
            assert result['email'] == email
    
    def test_invalid_emails(self, app_context):
        """Test invalid email formats"""
        invalid_emails = [
            "invalid-email",
            "@domain.com",
            "user@",
            "",
            None
        ]
        
        for email in invalid_emails:
            result = validate_email_format(email)
            assert result['valid'] is False
            assert 'message' in result
        
    def test_email_length_limit(self, app_context):
        """Test email length validation"""
        # Create email longer than 254 characters
        long_email = "a" * 250 + "@example.com"
        result = validate_email_format(long_email)
        assert result['valid'] is False


class TestNameValidation:
    """Test name validation functions"""
    
    def test_valid_names(self, app_context):
        """Test valid name formats with proper Portuguese formatting"""
        # Test cases: (input, expected_output)
        valid_names = [
            ("João Silva", "João Silva"),
            ("Maria José da Silva", "Maria José da Silva"),
            ("Ana Paula", "Ana Paula"),
            ("José Carlos de Oliveira Neto", "José Carlos de Oliveira Neto"),
            # Test lowercase input formatting
            ("joão da silva", "João da Silva"),
            ("maria dos santos", "Maria dos Santos"),
            ("maria de castro", "Maria de Castro"),
            # Test uppercase input formatting
            ("JOÃO DA SILVA", "João da Silva"),
            ("MARIA DOS SANTOS", "Maria dos Santos"),
            # Test mixed case formatting
            ("Maria Dos Santos", "Maria dos Santos"),
            ("Ana Paula E Silva", "Ana Paula e Silva"),
            # Test international particles
            ("Pedro van der Berg", "Pedro van Der Berg"),
            ("Maria della Cruz", "Maria della Cruz"),
            ("Antonio di Marco", "Antonio di Marco")
        ]
        
        valid_names += [('da silva joão', 'Da Silva João'), ('ana do carmo', 'Ana do Carmo'),
                        ('maria das neves', 'Maria das Neves')]
        for input_name, expected_output in valid_names:
            result = validate_name_format(input_name)
            assert result['valid'] is True
            assert result['name'] == expected_output, f"Expected '{expected_output}', got '{result['name']}' for input '{input_name}'"
    
    
    @pytest.mark.parametrize('typed, stored', [
        ("D'Ávila", "D'Ávila"), ("D\u2019Ávila", "D\u2019Ávila"), ("d'ávila", "D'Ávila"), ("D'ÁVILA", "D'Ávila"),
        ("o'neill", "O'Neill"), ("João Gonçalves", "João Gonçalves"), ("Antônio de Sá", "Antônio de Sá"),
        ("Maria da Conceição", "Maria da Conceição"), ("José Luís Araújo", "José Luís Araújo"),
        ("Ângela", "Ângela"), ("Müller", "Müller"), ("Ana-Maria", "Ana-Maria"), ("ana-maria", "Ana-Maria"),
        ("ANA-MARIA DA SILVA-SOUZA", "Ana-Maria da Silva-Souza"), ("Ana Jr.", "Ana Jr."), ("ana jr.", "Ana Jr."),
        ("ÁÀÂÃÉÊÍÓÔÕÚÜÇ", "Áàâãéêíóôõúüç"), ("áàâãéêíóôõúüç", "Áàâãéêíóôõúüç"),
        # decomposed accents are the same name as composed ones
        ("Joa\u0303o Gonc\u0327alves", "João Gonçalves"), ("Mu\u0308ller", "Müller"), ("A\u0302ngela", "Ângela"),
    ])
    def test_brazilian_names_are_accepted_and_stored_as_plain_text(self, app_context, typed, stored):
        result = validate_name_format(typed)
        assert result == {'valid': True, 'name': stored}
        assert '&' not in result['name'] and '#' not in result['name']

    def test_decomposed_and_composed_accents_give_the_same_stored_name(self, app_context):
        assert validate_name_format('Jose\u0301')['name'] == validate_name_format('José')['name'] == 'José'

    @pytest.mark.parametrize('typed', [
        '123 Invalid', 'Maria 2', 'Maria2', '<b>Maria</b>', '<script>alert(1)</script>', 'Maria & Silva', 'Maria "Mara"',
        'Maria;Silva', 'Maria,Silva', 'Maria_Silva', 'Maria/Silva', 'Maria@Silva', 'Maria#', 'Maria (Mara)',
        # symbols inside the old À-ÿ range, and other characters that are not letters of the Latin alphabet
        'João×Silva', 'João ÷ Silva', 'Maria\u00aa', 'Maria\u00ba', 'Maria\u00b2', 'Maria\u00a9', '√Maria', 'Maria ∑',
        'Maria 😀', 'Мария', '日本語', 'Maria\u200bSilva', '\u0301Maria',
    ])
    def test_symbols_markup_and_other_alphabets_are_still_rejected(self, app_context, typed):
        result = validate_name_format(typed)
        assert result['valid'] is False
        assert result['message'] == 'Nome contém caracteres inválidos.'

    def test_length_limits_are_kept(self, app_context):
        assert validate_name_format('A')['message'] == 'Nome deve ter pelo menos 2 caracteres.'
        assert validate_name_format('  A  ')['valid'] is False
        assert len(validate_name_format('a' * 200)['name']) == 150
        assert validate_name_format('Ál')['valid'] is True

    def test_invalid_names(self, app_context):
        """Test invalid name formats"""
        invalid_names = [
            "",  # Empty
            None,  # None
        ]
        
        for name in invalid_names:
            result = validate_name_format(name)
            assert result['valid'] is False
            assert 'message' in result
        
        # Test edge cases that might be valid
        # Single character should be invalid (minimum is 2 chars)
        result = validate_name_format("A")
        assert result['valid'] is False  # Should be invalid (less than 2 chars)
        assert 'pelo menos 2 caracteres' in result['message']
        
        # Names with numbers should be invalid
        result = validate_name_format("123 Invalid")
        assert result['valid'] is False
        assert 'caracteres inválidos' in result['message']
        
        # Names with symbols should be invalid
        result = validate_name_format("Name@Symbol")
        assert result['valid'] is False
        assert 'caracteres inválidos' in result['message']
        
        # Note: Very long names get truncated to 150 chars by sanitize_input,
        # so they become valid after truncation


class TestPasswordValidation:
    """Test password strength validation"""
    
    def test_strong_passwords(self, app_context):
        """Test strong password validation"""
        strong_passwords = [
            "StrongP@ssw0rd123",
            "MySecure!Pass1",
            "Complex#Password9"
        ]
        
        for password in strong_passwords:
            result = validate_password_strength(password)
            assert result['valid'] is True
            assert result['message'] == "Senha forte."
    
    def test_weak_passwords(self, app_context):
        """Test weak password validation"""
        weak_passwords = [
            ("weak", "pelo menos 8 caracteres"),
            ("nouppercase123!", "letra maiúscula"),
            ("NOLOWERCASE123!", "letra minúscula"),
            ("NoNumbers!", "número"),
            ("NoSpecialChars123", "caractere especial"),
            ("", "obrigatória"),
            (None, "obrigatória")
        ]
        
        for password, expected_error in weak_passwords:
            result = validate_password_strength(password)
            assert result['valid'] is False
            assert expected_error in result['message']
    
    def test_password_length_limits(self, app_context):
        """Test password length validation"""
        # Too long password
        long_password = "A1!" + "a" * 130
        result = validate_password_strength(long_password)
        assert result['valid'] is False
        assert "muito longa" in result['message']


class TestCPFValidation:
    """Test CPF validation functions"""
    
    def test_cpf_format_validation(self, app_context):
        """Test CPF format validation"""
        # Invalid formats
        invalid_cpfs = [
            "123",  # Too short
            "12345678901234",  # Too long
            "",  # Empty
            None  # None
        ]
        
        for cpf in invalid_cpfs:
            result = validate_cpf(cpf)
            assert result['valid'] is False
            assert "inválido" in result['message']
    
    def test_cpf_with_existing_user(self, app_context, sample_user):
        """Test CPF validation with existing user"""
        result = validate_cpf(sample_user.cpf)
        assert result['valid'] is False
        assert result['user_exists'] is True
        assert "já existe" in result['message']
    
    def test_cpf_with_cvs_member(self, app_context, sample_cvs_member):
        """Test CPF validation with CVS member"""
        result = validate_cpf(sample_cvs_member.cpf)
        assert result['valid'] is True
        assert result['is_member'] is True
        assert result['full_name'] == sample_cvs_member.full_name


class TestEmailMasking:
    """Test email masking for privacy"""
    
    def test_mask_normal_emails(self, app_context):
        """Test masking of normal emails"""
        for email, expected in [
            ('test@example.com', 't***@e******.com'),
            ('a@b.test', 'a*@b*.test'),
            ('long.email@domain.example.test', 'l*********@d*****.example.test'),
        ]:
            assert mask_email(email) == expected

    def test_mask_invalid_emails(self, app_context):
        """Test masking of invalid emails"""
        invalid_emails = ["", None, "no-at-symbol"]
        
        for email in invalid_emails:
            result = mask_email(email)
            assert result == "****@****.***"


class TestRecaptchaConfiguration:
    """Test reCAPTCHA configuration detection"""
    
    def test_recaptcha_not_configured(self, app_context):
        """Test when reCAPTCHA is not configured"""
        # In test environment, reCAPTCHA should not be configured
        result = is_recaptcha_configured()
        assert result is False
    
    def test_recaptcha_with_placeholder_values(self, app, monkeypatch):
        """Test reCAPTCHA detection with placeholder values"""
        with app.app_context():
            # Temporarily set placeholder values
            monkeypatch.setitem(app.config, 'RECAPTCHA_SITE_KEY', 'your_site_key_here')
            monkeypatch.setitem(app.config, 'RECAPTCHA_SECRET_KEY', 'your_secret_key_here')
            
            result = is_recaptcha_configured()
            assert result is False


class TestTokenGeneration:
    """Test token generation and validation"""
    
    
    def test_email_verification_token_validation(self, app_context, sample_user):
        """Test email verification token validation"""
        # Generate token
        token = generate_email_verification_token(sample_user)
        
        # Validate token
        is_valid, user = validate_email_verification_token(token)
        assert is_valid is True
        assert user.id == sample_user.id
        
        # Test invalid token
        is_valid, user = validate_email_verification_token("invalid_token")
        assert is_valid is False
        assert user is None
    
    
    def test_password_reset_token_validation(self, app_context, sample_user):
        """Test password reset token validation"""
        # Generate token
        token = generate_reset_token(sample_user)
        
        # Validate token
        is_valid, user = validate_reset_token(token)
        assert is_valid is True
        assert user.id == sample_user.id
        
        # Test invalid token
        is_valid, user = validate_reset_token("invalid_token")
        assert is_valid is False
        assert user is None
    


            # But the text content might still be there, just escaped
            # javascript: might still be present but escaped
            # The key is that dangerous HTML tags are escaped
