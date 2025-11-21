import re
import secrets
import logging
from datetime import datetime, timedelta, timezone
from app.services.time_service import TimeService
from flask import url_for, session, render_template, current_app
import requests
import json
from markupsafe import escape

from app.extensions import db
from app.models import User, CVSMember, PasswordResetToken, SecurityAttempt, EmailVerificationToken
from app.email_service import send_email, is_email_configured
from werkzeug.security import generate_password_hash, check_password_hash

# Input sanitization and validation
def sanitize_input(value, max_length=None, allow_html=False):
    """
    Sanitize user input to prevent injection attacks and ensure data integrity.
    
    Args:
        value: Input value to sanitize
        max_length: Maximum allowed length (None for no limit)
        allow_html: Whether to allow HTML (default False - will escape HTML)
    
    Returns:
        Sanitized string
    """
    if value is None:
        return ''
    
    # Convert to string and strip whitespace
    clean_value = str(value).strip()
    
    # Apply length limit if specified
    if max_length and len(clean_value) > max_length:
        clean_value = clean_value[:max_length]
    
    # Escape HTML unless explicitly allowed
    if not allow_html:
        clean_value = str(escape(clean_value))  # Convert Markup object back to string
    
    return clean_value

def validate_email_format(email):
    """
    Validate email format and length according to RFC standards.
    
    Args:
        email: Email address to validate
        
    Returns:
        dict with 'valid' (bool) and 'message' (str) keys
    """
    if not email:
        return {'valid': False, 'message': 'E-mail é obrigatório.'}
    
    # Sanitize and apply RFC 5321 length limit
    clean_email = sanitize_input(email, max_length=254)
    
    # Basic email format validation
    email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    if not re.match(email_pattern, clean_email):
        return {'valid': False, 'message': 'Formato de e-mail inválido.'}
    
    return {'valid': True, 'email': clean_email}

def validate_name_format(full_name):
    """
    Validate full name format and length.
    
    Args:
        full_name: Full name to validate
        
    Returns:
        dict with 'valid' (bool), 'message' (str), and 'name' (str) keys
    """
    if not full_name:
        return {'valid': False, 'message': 'Nome completo é obrigatório.'}
    
    # Sanitize and apply reasonable length limit
    clean_name = sanitize_input(full_name, max_length=150)
    
    # Check minimum length (at least 2 characters)
    if len(clean_name) < 2:
        return {'valid': False, 'message': 'Nome deve ter pelo menos 2 caracteres.'}
    
    # Basic name format validation (letters, spaces, hyphens, apostrophes)
    name_pattern = r'^[a-zA-ZÀ-ÿ\s\-\'\.]+$'
    if not re.match(name_pattern, clean_name):
        return {'valid': False, 'message': 'Nome contém caracteres inválidos.'}
    
    # Apply proper Portuguese name formatting
    formatted_name = format_portuguese_name(clean_name)
    
    return {'valid': True, 'name': formatted_name}

def format_portuguese_name(name):
    """
    Format Portuguese names with proper capitalization.
    Keeps prepositions and conjunctions lowercase while capitalizing proper names.
    
    Args:
        name: Name to format
        
    Returns:
        Properly formatted Portuguese name
    """
    if not name:
        return name
    
    # Portuguese prepositions and conjunctions that should remain lowercase
    # when they appear in the middle of names (not at the beginning)
    lowercase_particles = {
        'da', 'das', 'de', 'do', 'dos', 'del', 'della', 'delle', 'dello',
        'e', 'y', 'van', 'von', 'la', 'le', 'di', 'du', 'el'
    }
    
    # Split the name into words
    words = name.strip().split()
    formatted_words = []
    
    for i, word in enumerate(words):
        # Clean the word (remove extra spaces)
        clean_word = word.strip()
        if not clean_word:
            continue
            
        # Always capitalize the first word
        if i == 0:
            formatted_words.append(clean_word.capitalize())
        # Check if it's a lowercase particle (preposition/conjunction)
        elif clean_word.lower() in lowercase_particles:
            formatted_words.append(clean_word.lower())
        # Regular name part - capitalize
        else:
            formatted_words.append(clean_word.capitalize())
    
    return ' '.join(formatted_words)

# Rate limiting configurations
RATE_LIMIT_CONFIGS = {
    'login': {
        'free_attempts': 4,  # First 4 attempts have no delays
        'delay_schedule': {5: 1, 6: 3, 7: 10},  # Delays start at attempt 5: 1min, 3min, 10min
        'captcha_threshold': 5,  # CAPTCHA starting at attempt 5
        'session_key': 'login_attempts'
    },
    'forgot_password': {
        'free_attempts': 0,  # No free attempts
        'delay_schedule': {1: 1, 2: 3, 3: 10},  # Delays start immediately: 1min, 3min, 10min  
        'captcha_threshold': 2,  # CAPTCHA starting at attempt 2
        'session_key': 'reset_attempts'
    }
}

def is_recaptcha_configured():
    """Check if reCAPTCHA is properly configured"""
    try:
        secret_key = current_app.config.get('RECAPTCHA_SECRET_KEY')
        site_key = current_app.config.get('RECAPTCHA_SITE_KEY')
        
        # Check if keys exist and are not empty
        if not secret_key or not site_key:
            return False
            
        # Check for common placeholder values that should be treated as unconfigured
        placeholder_values = [
            'your_site_key_here',
            'your_secret_key_here', 
            'YOUR_SITE_KEY_HERE',
            'YOUR_SECRET_KEY_HERE',
            'placeholder',
            'PLACEHOLDER'
        ]
        
        if secret_key in placeholder_values or site_key in placeholder_values:
            return False
            
        return True
    except:
        return False

def validate_cpf(cpf, validation_mode='user_registration'):
    """
    Validate CPF format and check if it exists in our database.
    Also check if a user already exists with this CPF.
    
    Args:
        cpf: CPF to validate
        validation_mode: 'user_registration' (restrictive) or 'admin_creation' (flexible)
        
    Returns:
        dict with validation result and user information
    """
    # Sanitize input first
    clean_cpf_input = sanitize_input(cpf, max_length=20)  # Allow for formatted CPF
    
    # Clean and format CPF (remove everything except digits)
    clean_cpf = ''.join(filter(str.isdigit, clean_cpf_input))
    
    # Basic validation (length check)
    if len(clean_cpf) != 11:
        return {'valid': False, 'message': 'CPF inválido. Deve conter 11 dígitos.'}
    
    # Format for database lookup
    formatted_cpf = f"{clean_cpf[:3]}.{clean_cpf[3:6]}.{clean_cpf[6:9]}-{clean_cpf[9:]}"
    
    # For admin creation mode, skip database checks and allow any valid CPF
    if validation_mode == 'admin_creation':
        return {
            'valid': True,
            'cpf': formatted_cpf,
            'user_exists': False,
            'is_member': False,
            'is_cvs_member': False,
            'name_readonly': False
        }
    
    # For database manager mode, check if CPF already exists (like current database manager logic)
    if validation_mode == 'database_manager':
        existing_user = User.query.filter_by(cpf=formatted_cpf).first()
        existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
        
        if existing_user or existing_member:
            return {
                'valid': False,
                'message': f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.',
                'cpf': formatted_cpf,
                'user_exists': True
            }
        
        return {
            'valid': True,
            'cpf': formatted_cpf,
            'user_exists': False
        }
    
    # For database manager edit mode, allow existing CPF (for editing same user)
    if validation_mode == 'database_manager_edit':
        return {
            'valid': True,
            'cpf': formatted_cpf,
            'user_exists': False
        }
    
    # Check if user already exists with this CPF
    existing_user = User.query.filter_by(cpf=formatted_cpf).first()
    
    # Check if exists in CVSMember database
    member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
    
    # If user exists and has password, they're already registered
    if existing_user and existing_user.password_hash:
        return {
            'valid': False, 
            'message': 'Um usuário com este CPF já existe.',
            'cpf': formatted_cpf,
            'user_exists': True,
            'is_member': bool(member and member.id_dav)
        }
    
    # If user exists but no password, check if they're legitimately pre-registered
    if existing_user and not existing_user.password_hash:
        # Security check: ensure they're either a CVS member OR were pre-registered by admin
        if not member and not existing_user.is_preregistered:
            return {
                'valid': False,
                'message': 'Este CPF não está autorizado para criar conta.',
                'cpf': formatted_cpf,
                'user_exists': True,
                'is_member': False
            }
        
        # Legitimate pre-registered user can proceed
        result = {
            'valid': True,
            'cpf': formatted_cpf,
            'user_exists': True,
            'is_member': bool(member and member.id_dav)
        }
        # If they're also a CVS member, include that info
        if member:
            result['full_name'] = sanitize_input(member.full_name, max_length=150)
            result['id_dav'] = sanitize_input(member.id_dav, max_length=50)
            result['is_cvs_member'] = True
            result['name_readonly'] = True  # CVS member names should be read-only
        # Otherwise use the existing user's info
        else:
            result['full_name'] = sanitize_input(existing_user.full_name, max_length=150)
            result['is_cvs_member'] = False
            result['name_readonly'] = False
        
        # Always include email if available (for pre-filling)
        if existing_user.email and existing_user.email.strip():
            result['email'] = sanitize_input(existing_user.email, max_length=254)
            
        return result
    
    # If no existing user, check if they're a CVS member
    if not existing_user and member:
        # CVS member can create account
        result = {
            'valid': True,
            'cpf': formatted_cpf,
            'user_exists': False,
            'is_member': bool(member.id_dav),  # Only consider as CVS member if has ID DAV
            'is_cvs_member': bool(member.id_dav),
            'name_readonly': bool(member.id_dav)  # CVS member names should be read-only
        }
        result['full_name'] = sanitize_input(member.full_name, max_length=150)
        result['id_dav'] = sanitize_input(member.id_dav, max_length=50) if member.id_dav else None
        
        # CVS members don't have emails in the database, so no email pre-filling
        # They will need to provide their email during account creation
        
        return result
    
    # For user registration, deny if neither pre-registered user nor CVS member
    return {
        'valid': False,
        'message': 'CPF não encontrado em nossa base. Apenas usuários previamente cadastrados podem criar conta.',
        'cpf': formatted_cpf,
        'user_exists': False,
        'is_member': False
    }

def validate_password_strength(password):
    """
    Validate password strength against common security requirements
    Returns a dict with 'valid' (bool) and 'message' (str) keys
    """
    # Sanitize input but allow all characters for passwords (don't escape HTML)
    if not password:
        return {
            'valid': False, 
            'message': 'Senha é obrigatória.'
        }
    
    # Apply reasonable maximum length for security (prevent DoS attacks)
    if len(password) > 128:
        return {
            'valid': False, 
            'message': 'Senha muito longa. Máximo de 128 caracteres.'
        }
    
    # Password length check
    if len(password) < 8:
        return {
            'valid': False, 
            'message': 'A senha deve ter pelo menos 8 caracteres.'
        }
    
    # Check for uppercase letters
    if not re.search(r'[A-Z]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos uma letra maiúscula.'
        }
    
    # Check for lowercase letters
    if not re.search(r'[a-z]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos uma letra minúscula.'
        }
    
    # Check for numbers
    if not re.search(r'[0-9]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos um número.'
        }
    
    # Check for special characters
    if not re.search(r'[!@#$%^&*(),.?":{}|<>]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos um caractere especial (!@#$%^&*(),.?":{}|<>).'
        }
    
    # Password is strong
    return {
        'valid': True, 
        'message': 'Senha forte.'
    }

def generate_email_verification_token(user):
    """Generate a unique token for email verification using separate table"""
    # First, invalidate any existing email verification tokens for this user
    EmailVerificationToken.invalidate_user_tokens(user.id)
    
    # Generate a new cryptographically secure token
    token = secrets.token_urlsafe(32)
    
    # Set expiration time (24 hours from now)
    expires_at = TimeService.get_current_utc() + timedelta(hours=24)
    
    # Create new token record
    verification_token = EmailVerificationToken(
        user_id=user.id,
        token=token,
        expires_at=expires_at
    )
    
    db.session.add(verification_token)
    db.session.commit()
    
    # Clean up expired tokens while we're here
    EmailVerificationToken.cleanup_expired_tokens()
    
    return token

def validate_email_verification_token(token):
    """
    Validate an email verification token from database
    Returns (is_valid, user) tuple
    """
    if not token:
        return False, None
    
    # Find the token record
    token_record = EmailVerificationToken.query.filter_by(
        token=token,
        is_used=False
    ).first()
    
    if not token_record:
        return False, None
    
    # Check if token is still valid (not expired)
    if not token_record.is_valid():
        return False, None
    
    return True, token_record.user

# Keep the old function name for backward compatibility during transition
def generate_confirmation_token(user):
    """Legacy function - redirects to new email verification token generation"""
    return generate_email_verification_token(user)

def generate_reset_token(user):
    """
    Generate a password reset token stored in database
    This replaces the old session-based method for better security
    """
    # First, invalidate any existing tokens for this user
    PasswordResetToken.invalidate_user_tokens(user.id)
    
    # Generate a new cryptographically secure token
    raw_token = secrets.token_urlsafe(32)
    
    # Hash the token before storing (never store raw tokens)
    token_hash = generate_password_hash(raw_token)
    
    # Set expiration time (2 hours from now)
    expires_at = TimeService.get_current_utc() + timedelta(hours=2)
    
    # Create new token record
    reset_token = PasswordResetToken(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=expires_at
    )
    
    db.session.add(reset_token)
    db.session.commit()
    
    # Clean up expired tokens while we're here
    PasswordResetToken.cleanup_expired_tokens()
    
    # Return the raw token (this is what gets sent in email)
    return raw_token

def validate_reset_token(token):
    """
    Validate a password reset token from database
    Returns (is_valid, user) tuple
    """
    if not token:
        return False, None
    
    # Find all non-used, non-expired tokens
    active_tokens = PasswordResetToken.query.filter_by(
        is_used=False
    ).filter(
        PasswordResetToken.expires_at > TimeService.get_current_utc()
    ).all()
    
    # Check if the provided token matches any of the stored hashes
    for token_record in active_tokens:
        if check_password_hash(token_record.token_hash, token):
            return True, token_record.user
    
    return False, None

def check_recent_reset_request(user):
    """
    Check if user has requested a password reset recently (within 5 minutes)
    Returns dict with detailed information for better UX
    """
    cutoff_time = TimeService.get_current_utc() - timedelta(minutes=5)
    
    # Get all recent requests (within 5 minutes)
    recent_tokens = PasswordResetToken.query.filter_by(
        user_id=user.id
    ).filter(
        PasswordResetToken.created_at > cutoff_time
    ).order_by(PasswordResetToken.created_at.desc()).all()
    
    if not recent_tokens:
        return {
            'has_recent_request': False,
            'attempts_count': 0,
            'remaining_attempts': 3,
            'time_until_reset': None
        }
    
    # Count attempts in the last 5 minutes
    attempts_count = len(recent_tokens)
    max_attempts = 3  # Allow 3 attempts per 5-minute window
    
    # Get the most recent request time
    latest_request = recent_tokens[0].created_at
    time_until_reset = latest_request + timedelta(minutes=5)
    remaining_time = time_until_reset - TimeService.get_current_utc()
    
    # If user has exceeded max attempts, they're in cooldown
    if attempts_count >= max_attempts:
        return {
            'has_recent_request': True,
            'is_in_cooldown': True,
            'attempts_count': attempts_count,
            'remaining_attempts': 0,
            'time_until_reset': time_until_reset,
            'remaining_minutes': max(0, int(remaining_time.total_seconds() / 60)),
            'remaining_seconds': max(0, int(remaining_time.total_seconds() % 60))
        }
    
    # User has made requests but hasn't exceeded limit
    return {
        'has_recent_request': True,
        'is_in_cooldown': False,
        'attempts_count': attempts_count,
        'remaining_attempts': max_attempts - attempts_count,
        'time_until_reset': time_until_reset,
        'remaining_minutes': max(0, int(remaining_time.total_seconds() / 60)),
        'remaining_seconds': max(0, int(remaining_time.total_seconds() % 60))
    }

def get_session_attempts(email, attempt_type='login'):
    """
    Generic session-based rate limiting for any attempt type
    Returns dict with attempt information and progressive delays
    """
    config = RATE_LIMIT_CONFIGS.get(attempt_type, RATE_LIMIT_CONFIGS['login'])
    session_key = config['session_key']
    free_attempts = config['free_attempts']
    delay_schedule = config['delay_schedule']
    
    if session_key not in session:
        session[session_key] = {}
    
    current_time = TimeService.get_current_utc()
    
    # Clean up old attempts based on progressive delays
    if email in session[session_key]:
        valid_attempts = []
        for attempt_data in session[session_key][email]:
            # Handle backwards compatibility: old format was just timestamp strings
            if isinstance(attempt_data, str):
                # Old format: convert string timestamp to new dict format
                attempt_time = datetime.fromisoformat(attempt_data)
                attempt_count = 1  # Assume it was attempt #1 for old data
            else:
                # New format: dictionary with timestamp and count
                attempt_time = datetime.fromisoformat(attempt_data['timestamp'])
                attempt_count = attempt_data['count']
            
            # Only apply delays after free attempts are exhausted
            if attempt_count <= free_attempts:
                # Free attempts never expire (until success)
                valid_attempts.append({
                    'timestamp': attempt_time.isoformat(),
                    'count': attempt_count
                })
            else:
                # Determine cooldown period for this attempt
                delay_minutes = delay_schedule.get(attempt_count, max(delay_schedule.values()))
                cutoff_time = current_time - timedelta(minutes=delay_minutes)
                
                # Keep attempt if still within cooldown period
                if attempt_time > cutoff_time:
                    valid_attempts.append({
                        'timestamp': attempt_time.isoformat(),
                        'count': attempt_count
                    })
        
        session[session_key][email] = valid_attempts
    else:
        session[session_key][email] = []
    
    attempts_count = len(session[session_key][email])
    
    # Check if user is currently in cooldown (only applies after free attempts)
    if attempts_count > free_attempts:
        # Get the most recent attempt to calculate remaining time
        latest_attempt = session[session_key][email][-1]
        latest_time = datetime.fromisoformat(latest_attempt['timestamp'])
        latest_count = latest_attempt['count']
        
        # Calculate when user can try again
        delay_minutes = delay_schedule.get(latest_count, max(delay_schedule.values()))
        time_until_reset = latest_time + timedelta(minutes=delay_minutes)
        remaining_time = time_until_reset - current_time
        
        if remaining_time.total_seconds() > 0:
            # User is in cooldown
            return {
                'has_recent_request': True,
                'is_in_cooldown': True,
                'attempts_count': attempts_count,
                'free_attempts': free_attempts,
                'latest_attempt_count': latest_count,
                'delay_minutes': delay_minutes,
                'remaining_minutes': max(0, int(remaining_time.total_seconds() / 60)),
                'remaining_seconds': max(0, int(remaining_time.total_seconds() % 60)),
                'requires_captcha': (attempts_count >= config['captcha_threshold']) and is_recaptcha_configured()
            }
    
    # Determine next delay and CAPTCHA requirement
    next_attempt_count = attempts_count + 1
    next_delay_minutes = delay_schedule.get(next_attempt_count, max(delay_schedule.values())) if next_attempt_count > free_attempts else 0
    
    # Only require CAPTCHA if it's configured
    requires_captcha = (next_attempt_count >= config['captcha_threshold']) and is_recaptcha_configured()
    
    return {
        'has_recent_request': attempts_count > 0,
        'is_in_cooldown': False,
        'attempts_count': attempts_count,
        'free_attempts': free_attempts,
        'next_delay_minutes': next_delay_minutes,
        'requires_captcha': requires_captcha
    }

def record_session_attempt(email, attempt_type='login'):
    """Generic attempt recording for any attempt type"""
    config = RATE_LIMIT_CONFIGS.get(attempt_type, RATE_LIMIT_CONFIGS['login'])
    session_key = config['session_key']
    
    if session_key not in session:
        session[session_key] = {}
    
    if email not in session[session_key]:
        session[session_key][email] = []
    
    # Get current attempt count
    current_attempts = len(session[session_key][email])
    next_attempt_number = current_attempts + 1
    
    # Record the attempt with timestamp and count
    attempt_data = {
        'timestamp': TimeService.get_current_utc().isoformat(),
        'count': next_attempt_number
    }
    
    session[session_key][email].append(attempt_data)

def clear_session_attempts(email, attempt_type='login'):
    """Clear attempts for successful authentication"""
    config = RATE_LIMIT_CONFIGS.get(attempt_type, RATE_LIMIT_CONFIGS['login'])
    session_key = config['session_key']
    
    if session_key in session and email in session[session_key]:
        del session[session_key][email]

# Convenience functions for specific attempt types
def get_session_reset_attempts(email):
    """Get forgot password attempts (maintains backward compatibility)"""
    return get_session_attempts(email, 'forgot_password')

def record_session_reset_attempt(email):
    """Record forgot password attempt (maintains backward compatibility)"""
    return record_session_attempt(email, 'forgot_password')

def get_login_attempts(email):
    """Get login attempts with login-specific configuration"""
    return get_session_attempts(email, 'login')

def record_login_attempt(email):
    """Record login attempt"""
    return record_session_attempt(email, 'login')

def clear_login_attempts(email):
    """Clear login attempts after successful login"""
    return clear_session_attempts(email, 'login')

def mask_email(email):
    """Mask email for privacy in format: a****@g****.com"""
    if not email or '@' not in email:
        return "****@****.***"
    
    # Split email at '@'
    local_part, domain = email.split('@', 1)
    
    # Mask the local part
    if len(local_part) <= 1:
        masked_local = local_part[0] + "*" if local_part else "*"
    else:
        masked_local = local_part[0] + "*" * (len(local_part) - 1)
    
    # Split domain at '.'
    domain_parts = domain.split('.')
    
    # Mask the domain part before the TLD
    if len(domain_parts) >= 2:
        domain_name = domain_parts[0]
        if len(domain_name) <= 1:
            masked_domain = domain_name[0] + "*" if domain_name else "*"
        else:
            masked_domain = domain_name[0] + "*" * (len(domain_name) - 1)
        
        # Keep the TLD visible
        tld = "." + ".".join(domain_parts[1:])
        
        return f"{masked_local}@{masked_domain}{tld}"
    else:
        # If no TLD, just mask everything after @
        return f"{masked_local}@{'*' * len(domain)}"

def send_confirmation_email(user, token):
    """Send an email with confirmation link to the user"""
    # First check if email is configured
    if not is_email_configured():
        logging.error("Email is not configured properly. Cannot send confirmation email.")
        return False
        
    confirm_url = url_for('auth.confirm_email', token=token, _external=True)
    first_name = user.full_name.split()[0] if user.full_name else "Usuário"
    
    try:
        logging.info(f"Sending confirmation email to {user.email}")
        
        # Render email template (already exists!)
        html_body = render_template('auth/emails/confirmation.html',
                                   patient_first_name=first_name,
                                   confirm_url=confirm_url)
        
        # Use centralized email system
        success = send_email(
            subject='Confirme sua conta',
            recipients=[user.email],
            html_body=html_body
        )
        
        if success:
            logging.info(f"Confirmation email sent successfully to {user.email}")
            print(f"Confirmation email sent to {user.email}")
        
        return success
        
    except Exception as e:
        logging.error(f"Error sending confirmation email: {str(e)}")
        print(f"Error sending confirmation email: {str(e)}")
        return False

def send_reset_email(user, token):
    """Send an email with password reset link to the user"""
    # First check if email is configured
    if not is_email_configured():
        logging.error("Email is not configured properly. Cannot send reset email.")
        return False
        
    # Use the clean reset password route
    reset_url = url_for('auth.reset_password', token=token, _external=True)
    first_name = user.full_name.split()[0] if user.full_name else "Usuário"
    
    try:
        logging.info(f"Sending password reset email to {user.email}")
        
        # Render email template (already exists!)
        html_body = render_template('auth/emails/reset_password.html',
                                   patient_first_name=first_name,
                                   reset_url=reset_url)
        
        # Use centralized email system
        success = send_email(
            subject='Redefinição de Senha',
            recipients=[user.email],
            html_body=html_body
        )
        
        if success:
            logging.info(f"Password reset email sent successfully to {user.email}")
            print(f"Password reset email sent to {user.email}")
        
        return success
        
    except Exception as e:
        logging.error(f"Error sending reset email: {str(e)}")
        print(f"Error sending reset email: {str(e)}")
        return False

def verify_recaptcha(recaptcha_token, action='forgot_password'):
    """
    Verify reCAPTCHA v3 token with Google's API
    Returns (is_valid, score, error_message)
    """
    # Check if reCAPTCHA is configured
    secret_key = current_app.config.get('RECAPTCHA_SECRET_KEY')
    site_key = current_app.config.get('RECAPTCHA_SITE_KEY')
    
    # If reCAPTCHA is not configured, allow all requests (development/test mode)
    if not secret_key or not site_key:
        current_app.logger.info("reCAPTCHA not configured - allowing request in development mode")
        return True, 1.0, None
    
    # If no token provided but reCAPTCHA is configured, that's suspicious
    if not recaptcha_token:
        current_app.logger.warning("No reCAPTCHA token provided but reCAPTCHA is configured")
        # Return score 0.0 to indicate high risk, but still return score for risk assessment
        return False, 0.0, "No reCAPTCHA token provided"
    
    verify_url = current_app.config.get('RECAPTCHA_VERIFY_URL')
    minimum_score = current_app.config.get('RECAPTCHA_MINIMUM_SCORE', 0.5)
    
    # Prepare verification request
    data = {
        'secret': secret_key,
        'response': recaptcha_token,
        'remoteip': None  # Optional, can be added if needed
    }
    
    try:
        # Send verification request to Google
        response = requests.post(verify_url, data=data, timeout=10)
        result = response.json()
        
        # Get the score (0.0 - 1.0, higher is more likely human)
        # Always try to get the score, even if verification failed
        score = result.get('score', 0.0)
        
        # Check if verification was successful
        if not result.get('success', False):
            error_codes = result.get('error-codes', [])
            current_app.logger.warning(f"reCAPTCHA verification failed: {error_codes}, score: {score}")
            # Return the score even on failure for risk assessment purposes
            return False, score, f"reCAPTCHA verification failed: {', '.join(error_codes)}"
        
        # Verify the action matches (optional but recommended)
        returned_action = result.get('action', '')
        if action and returned_action != action:
            current_app.logger.warning(f"reCAPTCHA action mismatch: expected '{action}', got '{returned_action}'")
        
        # Check if score meets minimum threshold
        if score < minimum_score:
            current_app.logger.info(f"reCAPTCHA score too low: {score} < {minimum_score}")
            return False, score, f"Verification failed (score: {score:.2f})"
        
        current_app.logger.info(f"reCAPTCHA verification successful: score={score:.2f}, action={returned_action}")
        return True, score, None
        
    except requests.exceptions.RequestException as e:
        current_app.logger.error(f"reCAPTCHA verification request failed: {e}")
        return True, 1.0, None  # Allow on network errors to avoid blocking users
    except (json.JSONDecodeError, KeyError) as e:
        current_app.logger.error(f"reCAPTCHA response parsing failed: {e}")
        return True, 1.0, None  # Allow on parsing errors to avoid blocking users

def get_db_attempts(email, attempt_type='login'):
    """
    Database-based rate limiting that replicates exact session behavior
    Returns dict with same structure as get_session_attempts
    """
    config = RATE_LIMIT_CONFIGS.get(attempt_type, RATE_LIMIT_CONFIGS['login'])
    free_attempts = config['free_attempts']
    delay_schedule = config['delay_schedule']
    
    current_time = TimeService.get_current_utc()
    
    # Get all attempts for this email and type, ordered by time
    all_attempts = SecurityAttempt.query.filter_by(
        email=email,
        attempt_type=attempt_type
    ).order_by(SecurityAttempt.attempted_at.desc()).all()
    
    # Clean up old attempts based on progressive delays (same logic as session)
    valid_attempts = []
    for attempt in all_attempts:
        attempt_count = attempt.attempt_count
        attempt_time = attempt.attempted_at
        
        # Ensure attempt_time is timezone-aware for comparison
        if attempt_time and attempt_time.tzinfo is None:
            attempt_time = attempt_time.replace(tzinfo=timezone.utc)
        
        # Only apply delays after free attempts are exhausted
        if attempt_count <= free_attempts:
            # Free attempts never expire (until success)
            valid_attempts.append(attempt)
        else:
            # Determine cooldown period for this attempt
            delay_minutes = delay_schedule.get(attempt_count, max(delay_schedule.values()))
            cutoff_time = current_time - timedelta(minutes=delay_minutes)
            
            # Keep attempt if still within cooldown period
            if attempt_time > cutoff_time:
                valid_attempts.append(attempt)
    
    attempts_count = len(valid_attempts)
    
    # Check if user is currently in cooldown (only applies after free attempts)
    if attempts_count > free_attempts:
        # Get the most recent attempt to calculate remaining time
        latest_attempt = valid_attempts[0]  # Already ordered by desc
        latest_time = latest_attempt.attempted_at
        latest_count = latest_attempt.attempt_count
        
        # Ensure latest_time is timezone-aware for comparison
        if latest_time and latest_time.tzinfo is None:
            latest_time = latest_time.replace(tzinfo=timezone.utc)
        
        # Calculate when user can try again
        delay_minutes = delay_schedule.get(latest_count, max(delay_schedule.values()))
        time_until_reset = latest_time + timedelta(minutes=delay_minutes)
        remaining_time = time_until_reset - current_time
        
        if remaining_time.total_seconds() > 0:
            # User is in cooldown
            return {
                'has_recent_request': True,
                'is_in_cooldown': True,
                'attempts_count': attempts_count,
                'free_attempts': free_attempts,
                'latest_attempt_count': latest_count,
                'delay_minutes': delay_minutes,
                'remaining_minutes': max(0, int(remaining_time.total_seconds() / 60)),
                'remaining_seconds': max(0, int(remaining_time.total_seconds() % 60)),
                'requires_captcha': (attempts_count >= config['captcha_threshold']) and is_recaptcha_configured()
            }
    
    # Determine next delay and CAPTCHA requirement
    next_attempt_count = attempts_count + 1
    next_delay_minutes = delay_schedule.get(next_attempt_count, max(delay_schedule.values())) if next_attempt_count > free_attempts else 0
    
    # Only require CAPTCHA if it's configured
    requires_captcha = (next_attempt_count >= config['captcha_threshold']) and is_recaptcha_configured()
    
    return {
        'has_recent_request': attempts_count > 0,
        'is_in_cooldown': False,
        'attempts_count': attempts_count,
        'free_attempts': free_attempts,
        'next_delay_minutes': next_delay_minutes,
        'requires_captcha': requires_captcha
    }

def record_db_attempt(email, attempt_type='login', was_successful=False):
    """Record attempt in database with same logic as session system"""
    current_attempts = SecurityAttempt.query.filter_by(
        email=email,
        attempt_type=attempt_type
    ).count()
    
    next_attempt_number = current_attempts + 1
    
    # Record the attempt
    attempt = SecurityAttempt(
        email=email,
        attempt_type=attempt_type,
        was_successful=was_successful,
        attempt_count=next_attempt_number
    )
    
    db.session.add(attempt)
    db.session.commit()

def clear_db_attempts(email, attempt_type='login'):
    """Clear attempts for successful authentication"""
    attempts = SecurityAttempt.query.filter_by(
        email=email,
        attempt_type=attempt_type
    ).all()
    
    for attempt in attempts:
        db.session.delete(attempt)
    
    if attempts:
        db.session.commit()

# New convenience functions that replace session-based ones
def get_login_attempts_db(email):
    """Get login attempts with database storage"""
    return get_db_attempts(email, 'login')

def record_login_attempt_db(email, was_successful=False):
    """Record login attempt in database"""
    return record_db_attempt(email, 'login', was_successful)

def clear_login_attempts_db(email):
    """Clear login attempts after successful login"""
    return clear_db_attempts(email, 'login')

def get_reset_attempts_db(email):
    """Get forgot password attempts with database storage"""
    return get_db_attempts(email, 'forgot_password')

def record_reset_attempt_db(email):
    """Record forgot password attempt in database"""
    return record_db_attempt(email, 'forgot_password', was_successful=True)
