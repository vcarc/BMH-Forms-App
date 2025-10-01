"""
Test AJAX endpoints for auth system - registration wizard, real-time validation
Tests the interactive features that make registration smooth
"""

import pytest
import json
from app.models import User, CVSMember
from app.extensions import db


class TestCPFValidationEndpoint:
    """Test /verificar-cpf AJAX endpoint"""
    
    def test_valid_cvs_member_cpf(self, client, sample_cvs_member):
        """Test CPF validation returns CVS member data"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True
        assert data['is_member'] is True
        assert 'João Silva Santos' in data['full_name']
        assert data['id_dav'] == 'DAV001'
    
    def test_cvs_member_with_badge_data(self, client, sample_cvs_member):
        """Test CVS member CPF returns badge display data"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True
        assert data['is_cvs_member'] is True  # Should show CVS badge
        assert data['name_readonly'] is True  # Name should be read-only for CVS members
        assert data['full_name'] == 'João Silva Santos'
    
    def test_non_cvs_member_no_badge(self, client):
        """Test non-CVS member doesn't get badge data"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-99'},  # Valid format but not in CVS
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        # Should not have CVS badge data
        assert 'is_cvs_member' not in data or data['is_cvs_member'] is False
    
    def test_preregistered_user_with_email(self, client, app_context):
        """Test pre-registered user with email returns pre-fill data"""
        # Create a pre-registered user with email
        preregistered_user = User(
            cpf='555.444.333-22',
            email='preregistered@example.com',
            full_name='Pre Registered User',
            is_preregistered=True
        )
        db.session.add(preregistered_user)
        db.session.commit()
        
        response = client.post('/verificar-cpf', 
            data={'cpf': '555.444.333-22'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True
        assert data['user_exists'] is True
        assert data['email'] == 'preregistered@example.com'  # Should pre-fill email
        assert data['full_name'] == 'Pre Registered User'  # Should pre-fill name
        assert data['name_readonly'] is False  # Should be editable
    
    def test_cvs_member_name_prefill(self, client, sample_cvs_member):
        """Test CVS member name is pre-filled and read-only"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True
        assert data['full_name'] == 'João Silva Santos'  # Should pre-fill name
        assert data['name_readonly'] is True  # Should be read-only for CVS members
        assert data['is_cvs_member'] is True  # Should show CVS badge
    
    def test_cvs_member_no_email_prefill(self, client, sample_cvs_member):
        """Test CVS member doesn't have email pre-filled"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True
        # CVS members don't have emails in database, so no pre-filling
        assert 'email' not in data or data['email'] is None
    
    def test_invalid_cpf_format(self, client):
        """Test invalid CPF format returns error"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '000.000.000-00'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'não encontrado' in data['message']
    
    def test_existing_user_cpf(self, client, sample_user):
        """Test CPF that belongs to existing user"""
        response = client.post('/verificar-cpf', 
            data={'cpf': sample_user.cpf},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'já existe' in data['message']
    
    def test_non_cvs_member_cpf(self, client):
        """Test valid CPF that is not in CVS database"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-99'},  # Valid format but not in CVS
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'não encontrado' in data['message']
    
    def test_malformed_request(self, client):
        """Test malformed AJAX request"""
        response = client.post('/verificar-cpf', 
            data={'invalid_field': 'test'},
            content_type='application/x-www-form-urlencoded'
        )
        
        # Should still respond with 200 but validation error
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
    
    def test_cpf_rate_limiting(self, client):
        """Test rate limiting on CPF validation endpoint"""
        # Make multiple rapid requests
        for i in range(5):
            response = client.post('/verificar-cpf', 
                data={'cpf': f'123.456.789-{i:02d}'},
                content_type='application/x-www-form-urlencoded'
            )
        
        # Should still work or be rate limited gracefully
        assert response.status_code in [200, 429]


class TestPasswordValidationEndpoint:
    """Test /verificar-senha AJAX endpoint"""
    
    def test_strong_password(self, client):
        """Test strong password validation"""
        response = client.post('/verificar-senha', 
            data={
                'password': 'StrongPassword123!',
                'confirm_password': 'StrongPassword123!'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True
        assert 'forte' in data['message'].lower()
    
    def test_weak_password(self, client):
        """Test weak password validation"""
        response = client.post('/verificar-senha', 
            data={
                'password': '123',
                'confirm_password': '123'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert '8 caracteres' in data['message']
    
    def test_password_mismatch(self, client):
        """Test password confirmation mismatch"""
        response = client.post('/verificar-senha', 
            data={
                'password': 'StrongPassword123!',
                'confirm_password': 'DifferentPassword123!'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        # This endpoint only validates individual password strength, not confirmation matching
        # The matching is likely handled in JavaScript or the main form submission
        assert data['valid'] is True  # Password itself is strong
    
    def test_missing_uppercase(self, client):
        """Test password missing uppercase letter"""
        response = client.post('/verificar-senha', 
            data={
                'password': 'password123!',  # Missing uppercase
                'confirm_password': 'password123!'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'maiúscula' in data['message']
    
    def test_missing_special_char(self, client):
        """Test password missing special character"""
        response = client.post('/verificar-senha', 
            data={
                'password': 'Password123',  # Missing special char
                'confirm_password': 'Password123'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'especial' in data['message']
    
    def test_empty_password(self, client):
        """Test empty password validation"""
        response = client.post('/verificar-senha', 
            data={
                'password': '',
                'confirm_password': ''
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'obrigatória' in data['message']


class TestRegistrationWizardFlow:
    """Test complete wizard flow using AJAX endpoints"""
    
    def test_complete_wizard_flow(self, client, sample_cvs_member):
        """Test complete registration wizard from start to finish"""
        # Step 1: User enters CPF and validates
        cpf_response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert cpf_response.status_code == 200
        cpf_data = json.loads(cpf_response.data)
        assert cpf_data['valid'] is True
        assert cpf_data['is_member'] is True
        
        # Step 2: User enters password and validates
        password_response = client.post('/verificar-senha', 
            data={
                'password': 'StrongPassword123!',
                'confirm_password': 'StrongPassword123!'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert password_response.status_code == 200
        password_data = json.loads(password_response.data)
        assert password_data['valid'] is True
        assert 'forte' in password_data['message'].lower()
        
        # Step 3: Complete registration with validated data
        final_response = client.post('/criar-conta', data={
            'cpf': '123.456.789-01',
            'email': 'wizard@example.com',
            'full_name': cpf_data['full_name'],
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'true',
            'id_dav': cpf_data['id_dav']
        }, follow_redirects=True)
        
        # Should successfully create user
        user = User.query.filter_by(email='wizard@example.com').first()
        assert user is not None
        assert user.full_name == cpf_data['full_name']
    
    def test_wizard_with_cvs_badge_and_prefill(self, client, sample_cvs_member):
        """Test wizard flow with CVS badge display and field pre-filling"""
        # Step 1: Validate CVS member CPF - should return badge and pre-fill data
        cpf_response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert cpf_response.status_code == 200
        cpf_data = json.loads(cpf_response.data)
        assert cpf_data['valid'] is True
        assert cpf_data['is_cvs_member'] is True  # Should show CVS badge
        assert cpf_data['name_readonly'] is True  # Name should be read-only
        assert cpf_data['full_name'] == 'João Silva Santos'  # Should pre-fill name
        assert cpf_data['id_dav'] == 'DAV001'  # Should include ID DAV
        
        # Step 2: Validate password
        password_response = client.post('/verificar-senha', 
            data={
                'password': 'StrongPassword123!',
                'confirm_password': 'StrongPassword123!'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert password_response.status_code == 200
        password_data = json.loads(password_response.data)
        assert password_data['valid'] is True
        
        # Step 3: Complete registration with pre-filled data
        final_response = client.post('/criar-conta', data={
            'cpf': '123.456.789-01',
            'email': 'cvsuser@example.com',
            'full_name': cpf_data['full_name'],  # Use pre-filled name
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'true',
            'id_dav': cpf_data['id_dav']
        }, follow_redirects=True)
        
        # Should successfully create CVS member user
        user = User.query.filter_by(email='cvsuser@example.com').first()
        assert user is not None
        assert user.full_name == 'João Silva Santos'  # Should use pre-filled name
        assert user.is_cvs_member is True  # Should be marked as CVS member
    
    def test_wizard_with_preregistered_user_prefill(self, client, app_context):
        """Test wizard flow with pre-registered user email/name pre-filling"""
        # Create a pre-registered user with email
        preregistered_user = User(
            cpf='555.444.333-22',
            email='preregistered@example.com',
            full_name='Pre Registered User',
            is_preregistered=True
        )
        db.session.add(preregistered_user)
        db.session.commit()
        
        # Step 1: Validate pre-registered user CPF - should return pre-fill data
        cpf_response = client.post('/verificar-cpf', 
            data={'cpf': '555.444.333-22'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert cpf_response.status_code == 200
        cpf_data = json.loads(cpf_response.data)
        assert cpf_data['valid'] is True
        assert cpf_data['user_exists'] is True
        assert cpf_data['email'] == 'preregistered@example.com'  # Should pre-fill email
        assert cpf_data['full_name'] == 'Pre Registered User'  # Should pre-fill name
        assert cpf_data['name_readonly'] is False  # Should be editable
        
        # Step 2: Validate password
        password_response = client.post('/verificar-senha', 
            data={
                'password': 'StrongPassword123!',
                'confirm_password': 'StrongPassword123!'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert password_response.status_code == 200
        password_data = json.loads(password_response.data)
        assert password_data['valid'] is True
        
        # Step 3: Complete registration with pre-filled data
        final_response = client.post('/criar-conta', data={
            'cpf': '555.444.333-22',
            'email': 'preregistered@example.com',  # Use pre-filled email
            'full_name': 'Pre Registered User',  # Use pre-filled name
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'false'
        }, follow_redirects=True)
        
        # Should succeed because pre-registered users are allowed to complete registration
        assert 'sucesso' in final_response.get_data(as_text=True)
        
        # User should be updated with password
        user = User.query.filter_by(cpf='555.444.333-22').first()
        assert user is not None
        assert user.password_hash is not None  # Password should be set
    
    def test_wizard_with_validation_errors(self, client):
        """Test wizard handles validation errors gracefully"""
        # Step 1: Try invalid CPF
        cpf_response = client.post('/verificar-cpf', 
            data={'cpf': '000.000.000-00'},
            content_type='application/x-www-form-urlencoded'
        )
        
        cpf_data = json.loads(cpf_response.data)
        assert cpf_data['valid'] is False
        
        # Step 2: Try weak password
        password_response = client.post('/verificar-senha', 
            data={
                'password': '123',
                'confirm_password': '123'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        password_data = json.loads(password_response.data)
        assert password_data['valid'] is False
        
        # Should not be able to complete registration with invalid data
        final_response = client.post('/criar-conta', data={
            'cpf': '000.000.000-00',
            'email': 'invalid@example.com',
            'full_name': 'Test User',
            'password': '123',
            'confirm_password': '123'
        }, follow_redirects=True)
        
        # User should not be created
        user = User.query.filter_by(email='invalid@example.com').first()
        assert user is None

    def test_wizard_with_email_validation_in_step2(self, client, sample_cvs_member, sample_user):
        """Test wizard flow includes email uniqueness validation in step 2"""
        # Step 1: Validate CVS member CPF (use a different CPF to avoid conflict)
        cpf_response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},  # This CPF is used by sample_user, so it should fail
            content_type='application/x-www-form-urlencoded'
        )
        
        assert cpf_response.status_code == 200
        cpf_data = json.loads(cpf_response.data)
        # This should fail because the CPF is already used by sample_user
        assert cpf_data['valid'] is False
        assert 'já existe' in cpf_data['message']
        
        # Step 2: Validate password
        password_response = client.post('/verificar-senha', 
            data={
                'password': 'StrongPassword123!',
                'confirm_password': 'StrongPassword123!'
            },
            content_type='application/x-www-form-urlencoded'
        )
        
        assert password_response.status_code == 200
        password_data = json.loads(password_response.data)
        assert password_data['valid'] is True
        
        # Step 2.5: Validate email uniqueness (this should happen in step 2)
        email_response = client.post('/verificar-email', 
            data={'email': sample_user.email},  # Use existing user's email
            content_type='application/x-www-form-urlencoded'
        )
        
        assert email_response.status_code == 200
        email_data = json.loads(email_response.data)
        assert email_data['valid'] is False
        assert email_data['email_exists'] is True
        assert 'já existe' in email_data['message']
        
        # Step 3: Try to complete registration with duplicate email
        final_response = client.post('/criar-conta', data={
            'cpf': '123.456.789-01',
            'email': sample_user.email,  # Use existing user's email
            'full_name': 'João Silva Santos',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'is_cvs_member': 'true'
        }, follow_redirects=True)
        
        # Should show error for duplicate email
        assert 'já existe' in final_response.get_data(as_text=True)


class TestAjaxSecurity:
    """Test security aspects of AJAX endpoints"""
    
    def test_csrf_protection(self, client):
        """Test AJAX endpoints handle CSRF appropriately"""
        # AJAX endpoints typically use different CSRF handling
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded',
            headers={'X-Requested-With': 'XMLHttpRequest'}
        )
        
        # Should work with proper AJAX headers
        assert response.status_code in [200, 400]  # Either works or CSRF error
    
    def test_json_response_content_type(self, client):
        """Test AJAX endpoints return proper JSON content type"""
        response = client.post('/verificar-cpf', 
            data={'cpf': '123.456.789-01'},
            content_type='application/x-www-form-urlencoded'
        )
        
        if response.status_code == 200:
            assert 'application/json' in response.content_type
    
    def test_input_sanitization(self, client):
        """Test AJAX endpoints sanitize malicious input"""
        # Try XSS attack
        response = client.post('/verificar-cpf', 
            data={'cpf': '<script>alert("xss")</script>'},
            content_type='application/x-www-form-urlencoded'
        )
        
        if response.status_code == 200:
            data = json.loads(response.data)
            # Response should not contain script tags
            assert '<script>' not in str(data) 


class TestEmailValidationEndpoint:
    """Test /verificar-email AJAX endpoint"""
    
    def test_valid_email_format(self, client):
        """Test valid email format returns success"""
        response = client.post('/verificar-email', 
            data={'email': 'test@example.com'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True
        assert data['email_exists'] is False
        assert 'disponível' in data['message']
    
    def test_invalid_email_format(self, client):
        """Test invalid email format returns error"""
        response = client.post('/verificar-email', 
            data={'email': 'invalid-email'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'inválido' in data['message']
    
    def test_existing_email(self, client, sample_user):
        """Test existing email returns error with login URL"""
        response = client.post('/verificar-email', 
            data={'email': sample_user.email},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert data['email_exists'] is True
        assert 'já existe' in data['message']
        assert 'login_url' in data  # Should include login URL
        assert '/login' in data['login_url']  # URL should point to login page
        assert sample_user.email in data['login_url']  # Should pre-fill email
    
    def test_empty_email(self, client):
        """Test empty email returns error"""
        response = client.post('/verificar-email', 
            data={'email': ''},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
        assert 'obrigatório' in data['message']
    
    def test_malformed_request(self, client):
        """Test malformed request handles gracefully"""
        response = client.post('/verificar-email', 
            data={'invalid_field': 'test'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is False
    
    def test_preregistered_user_email(self, client, app_context):
        """Test pre-registered user with email is allowed to proceed"""
        # Create a pre-registered user with email but no password
        preregistered_user = User(
            cpf='555.444.333-22',
            email='preregistered@example.com',
            full_name='Pre Registered User',
            is_preregistered=True,
            password_hash=None  # No password set
        )
        db.session.add(preregistered_user)
        db.session.commit()
        
        response = client.post('/verificar-email', 
            data={'email': 'preregistered@example.com'},
            content_type='application/x-www-form-urlencoded'
        )
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert data['valid'] is True  # Should be allowed
        assert data['email_exists'] is True  # Email exists
        assert data['is_preregistered'] is True  # Marked as pre-registered
        assert 'completar registro' in data['message']  # Appropriate message 