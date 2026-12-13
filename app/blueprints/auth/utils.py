import copy
import re
import secrets
import unicodedata
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple, Optional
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

NAME_PUNCTUATION = "-'\u2019."

def is_name_character(character):
    """Whether a character may appear in a person's name."""
    if character.isspace() or character in NAME_PUNCTUATION:
        return True
    return character.isalpha() and unicodedata.name(character, '').startswith('LATIN')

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
    
    # NFC makes composed and decomposed accents the same text. The name is kept as plain text, not HTML-escaped: the
    # character check below is what keeps markup out, and every output escapes for its own context.
    clean_name = sanitize_input(unicodedata.normalize('NFC', str(full_name)), max_length=150, allow_html=True)
    
    # Check minimum length (at least 2 characters)
    if len(clean_name) < 2:
        return {'valid': False, 'message': 'Nome deve ter pelo menos 2 caracteres.'}
    
    # Letters of the Latin alphabet (accented ones included), spaces, hyphens, apostrophes (straight or typographic)
    # and periods. Symbols such as × and ÷ are not letters.
    if not all(is_name_character(character) for character in clean_name):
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
            formatted_words.append(capitalize_name_word(clean_word))
        # Check if it's a lowercase particle (preposition/conjunction)
        elif clean_word.lower() in lowercase_particles:
            formatted_words.append(clean_word.lower())
        # Regular name part - capitalize
        else:
            formatted_words.append(capitalize_name_word(clean_word))
    
    return ' '.join(formatted_words)

def capitalize_name_word(word):
    """Capitalize a word and each part of it after a hyphen, apostrophe or period (D'Ávila, Ana-Maria, Jr.)."""
    return ''.join(part.capitalize() for part in re.split("([-'\u2019.])", word))

# The defaults in every environment; get_rate_limit_config() applies the stored settings over them.
RATE_LIMIT_CONFIGS = {
    'login': {
        'free_attempts': 4,
        'delay_schedule': {5: 1, 6: 3, 7: 10},
        'captcha_threshold': 5,
        'session_key': 'login_attempts'
    },
    'forgot_password': {
        'free_attempts': 0,
        'delay_schedule': {1: 1, 2: 3, 3: 10},
        'captcha_threshold': 2,
        'session_key': 'reset_attempts'
    }
}

def is_count(value):
    """A stored count: a whole number, not negative (JSON true/false are not counts)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0

def read_delay_schedule(value):
    """A stored delay schedule with whole-number keys, or None when it cannot be read.

    JSON stores the attempt numbers as text ("5"); the login checks look them up as numbers.
    """
    if not isinstance(value, dict) or not value:
        return None
    try:
        schedule = {int(attempt): minutes for attempt, minutes in value.items()}
    except (TypeError, ValueError):
        return None
    if len(schedule) != len(value) or not all(attempt > 0 and is_count(minutes) for attempt, minutes in schedule.items()):
        return None
    return dict(sorted(schedule.items()))

def load_rate_limit_config(attempt_type='login'):
    """The settings in effect: each stored field over the default, one field at a time.

    Returns (config, unreadable). A missing field takes its default; so does one that cannot be read,
    and its name is listed in unreadable. The stored row itself is never changed here.
    """
    from app.models import SecuritySettings
    config = copy.deepcopy(RATE_LIMIT_CONFIGS[attempt_type])
    row = SecuritySettings.query.filter_by(setting_key=f'rate_limit_{attempt_type}').first()
    if row is None or row.setting_value is None:
        return config, []
    try:
        stored = json.loads(row.setting_value)
    except ValueError:
        return config, ['setting']
    if not isinstance(stored, dict):
        return config, ['setting']
    unreadable = []
    for field in ('free_attempts', 'captcha_threshold'):
        if field in stored:
            if is_count(stored[field]):
                config[field] = stored[field]
            else:
                unreadable.append(field)
    if 'delay_schedule' in stored:
        schedule = read_delay_schedule(stored['delay_schedule'])
        if schedule is None:
            unreadable.append('delay_schedule')
        else:
            config['delay_schedule'] = schedule
    return config, unreadable

def get_rate_limit_config(attempt_type='login'):
    """The rate limit settings in effect for login or forgot_password; the defaults when the database cannot answer."""
    try:
        config, unreadable = load_rate_limit_config(attempt_type)
    except Exception:
        logging.warning('Rate limit settings could not be read; the defaults apply')
        return copy.deepcopy(RATE_LIMIT_CONFIGS[attempt_type])
    if unreadable:
        logging.warning('Stored %s rate limit fields cannot be read and use their defaults: %s',
                        attempt_type, ', '.join(unreadable))
    return config

def development_recaptcha_bypass():
    """Local substitute; neither debug mode nor a production flag enables it."""
    return (
        current_app.config.get('APP_ENV') == 'development'
        and current_app.config.get('RECAPTCHA_BYPASS') is True
    )


def is_recaptcha_configured():
    """
    Check if reCAPTCHA is properly configured and enabled.
    Priority: Database override → Config keys check
    If disabled in database, returns False even if keys exist in environment.
    """
    if development_recaptcha_bypass():
        return False
    try:
        from app.models import SecuritySettings
        from flask import current_app
        
        # Check database override first - if explicitly disabled, return False
        try:
            db_enabled = SecuritySettings.get_setting('recaptcha_enabled', None)
            if db_enabled is False:
                # Explicitly disabled in database, even if keys exist
                return False
        except Exception:
            # Table doesn't exist, continue to check keys
            pass
        
        # If enabled in DB or not set, check if keys exist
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
            
        # If enabled in DB or not set, and keys are valid, return True
        return True
    except Exception:
        # On error, fall back to checking keys only
        try:
            secret_key = current_app.config.get('RECAPTCHA_SECRET_KEY')
            site_key = current_app.config.get('RECAPTCHA_SITE_KEY')
            return bool(secret_key and site_key)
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
            result['full_name'] = sanitize_input(member.full_name, max_length=150, allow_html=True)
            result['id_dav'] = sanitize_input(member.id_dav, max_length=50)
            result['is_cvs_member'] = True
            result['name_readonly'] = True  # CVS member names should be read-only
        # Otherwise use the existing user's info
        else:
            result['full_name'] = sanitize_input(existing_user.full_name, max_length=150, allow_html=True)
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
        result['full_name'] = sanitize_input(member.full_name, max_length=150, allow_html=True)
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
    config = get_rate_limit_config(attempt_type)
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
        logging.info(f"Sending confirmation email to {mask_email(user.email)}")
        
        # Render email template (already exists!)
        html_body = render_template('auth/emails/confirmation.html',
                                   patient_first_name=first_name,
                                   confirm_url=confirm_url)
        
        # Use centralized email system
        success = send_email(
            subject='Confirme sua conta - 360BMH',
            recipients=[user.email],
            html_body=html_body
        )
        
        if success:
            logging.info(f"Confirmation email sent successfully to {mask_email(user.email)}")
        
        return success
        
    except Exception as e:
        logging.error(f"Error sending confirmation email: {str(e)}")
        return False

def send_account_creation_email(user):
    """Send the link to the account creation page (no token: the page itself checks the CPF). Returns whether it was sent."""
    if not is_email_configured():
        logging.error("Email is not configured properly. Cannot send account creation email.")
        return False
    first_name = user.full_name.split()[0] if user.full_name else None
    try:
        html_body = render_template('auth/emails/account_creation.html', patient_first_name=first_name,
                                    account_url=url_for('auth.criar_conta', _external=True))
        sent = send_email(subject='Crie sua conta - 360BMH', recipients=[user.email], html_body=html_body)
    except Exception as error:
        logging.error(f"Account creation email to {mask_email(user.email)} failed: {type(error).__name__}")
        return False
    if not sent:
        logging.error(f"Account creation email to {mask_email(user.email)} was not sent")
    return bool(sent)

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
        logging.info(f"Sending password reset email to {mask_email(user.email)}")
        
        # Render email template (already exists!)
        html_body = render_template('auth/emails/reset_password.html',
                                   patient_first_name=first_name,
                                   reset_url=reset_url)
        
        # Use centralized email system
        success = send_email(
            subject='Redefinição de Senha - 360BMH',
            recipients=[user.email],
            html_body=html_body
        )
        
        if success:
            logging.info(f"Password reset email sent successfully to {mask_email(user.email)}")
        
        return success
        
    except Exception as e:
        logging.error(f"Error sending reset email: {str(e)}")
        return False

def verify_recaptcha(recaptcha_token, action='forgot_password', require_action=False):
    """
    Verify reCAPTCHA v3 token with Google's API
    Returns (is_valid, score, error_message)
    Checks database setting first - if disabled, allows request even if keys exist.
    require_action: refuse a token made for another action (login passes True).
    Google unreachable, or refusing our own secret, lets the request through: an outage of the check is not a user's failure.
    """
    if development_recaptcha_bypass():
        current_app.logger.info("Development-only reCAPTCHA bypass enabled")
        return True, 1.0, None
    # Check database setting first - if disabled, allow request
    try:
        from app.models import SecuritySettings
        db_enabled = SecuritySettings.get_setting('recaptcha_enabled', None)
        if db_enabled is False:
            current_app.logger.info("reCAPTCHA disabled in database - allowing request")
            return True, 1.0, None
    except Exception:
        pass  # Fall through to key check
    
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
    
    # Get minimum score from database first, then config
    try:
        from app.models import SecuritySettings
        minimum_score = SecuritySettings.get_setting('recaptcha_minimum_score', None)
        if minimum_score is None:
            minimum_score = current_app.config.get('RECAPTCHA_MINIMUM_SCORE', 0.5)
    except Exception:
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
            if any(code in ('missing-input-secret', 'invalid-input-secret') for code in error_codes):
                current_app.logger.error(f"reCAPTCHA secret refused by Google: {error_codes}; allowing request")
                return True, 1.0, None
            current_app.logger.warning(f"reCAPTCHA verification failed: {error_codes}, score: {score}")
            # Return the score even on failure for risk assessment purposes
            return False, score, f"reCAPTCHA verification failed: {', '.join(error_codes)}"
        
        # Verify the action matches (optional but recommended)
        returned_action = result.get('action', '')
        if action and returned_action != action:
            current_app.logger.warning(f"reCAPTCHA action mismatch: expected '{action}', got '{returned_action}'")
            if require_action:
                return False, score, 'reCAPTCHA action mismatch'
        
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
    config = get_rate_limit_config(attempt_type)
    free_attempts = config['free_attempts']
    delay_schedule = config['delay_schedule']
    
    current_time = TimeService.get_current_utc()
    
    # Get all attempts for this email and type, ordered by time
    all_attempts = SecurityAttempt.query.filter_by(
        email=email,
        attempt_type=attempt_type
    ).order_by(SecurityAttempt.attempted_at.desc()).all()
    
    # Clean up old attempts based on progressive delays AND automatic expiration
    # Industry best practice: Automatically expire all attempts after 1 hour
    # This fully unblocks users (rate limiting + CAPTCHA reset) and prevents permanent blocks
    # After 1 hour, users start fresh: no rate limiting, no CAPTCHA requirement
    # Note: Database cleanup task still removes old records after 30 days for maintenance
    expiration_cutoff = current_time - timedelta(hours=1)
    
    valid_attempts = []
    # Failures within the hour, including those whose delay has ended: the CAPTCHA threshold counts these,
    # so a threshold above the free attempts is still reached.
    recent_failures = 0
    for attempt in all_attempts:
        attempt_count = attempt.attempt_count
        attempt_time = attempt.attempted_at
        
        # Ensure attempt_time is timezone-aware for comparison
        if attempt_time and attempt_time.tzinfo is None:
            attempt_time = attempt_time.replace(tzinfo=timezone.utc)
        
        # Automatic expiration: Remove attempts older than 1 hour (industry best practice)
        # This fully unblocks users and prevents permanent blocks
        if attempt_time < expiration_cutoff:
            # Attempt is older than 1 hour - skip it (will be cleaned up by scheduled task)
            continue
        recent_failures += 1
        
        # Only apply delays after free attempts are exhausted
        if attempt_count <= free_attempts:
            # Free attempts expire after 1 hour (handled above)
            valid_attempts.append(attempt)
        else:
            # Determine cooldown period for this attempt
            delay_minutes = delay_schedule.get(attempt_count, max(delay_schedule.values()))
            cutoff_time = current_time - timedelta(minutes=delay_minutes)
            
            # Keep attempt if still within cooldown period (and not expired by 1-hour rule)
            if attempt_time > cutoff_time:
                valid_attempts.append(attempt)
    
    attempts_count = len(valid_attempts)
    
    # Check if user is currently in cooldown
    # Use valid_attempts (already filtered by 1-hour expiration) to check cooldown
    # This ensures users are fully unblocked after 1 hour (cooldown + CAPTCHA reset)
    if valid_attempts:
        # Get the most recent valid attempt (already filtered by 1-hour expiration)
        latest_attempt = valid_attempts[0]  # Already ordered by desc
        latest_time = latest_attempt.attempted_at
        latest_count = latest_attempt.attempt_count
        
        # Ensure latest_time is timezone-aware for comparison
        if latest_time and latest_time.tzinfo is None:
            latest_time = latest_time.replace(tzinfo=timezone.utc)
        
        # Only check cooldown if this attempt is beyond free attempts
        if latest_count > free_attempts:
            # Calculate when user can try again based on this latest attempt
            delay_minutes = delay_schedule.get(latest_count, max(delay_schedule.values()))
            time_until_reset = latest_time + timedelta(minutes=delay_minutes)
            remaining_time = time_until_reset - current_time
            
            if remaining_time.total_seconds() > 0:
                # User is in cooldown from the latest attempt
                remaining_min = max(0, int(remaining_time.total_seconds() / 60))
                remaining_sec = max(0, int(remaining_time.total_seconds() % 60))
                # Log cooldown detection at DEBUG level (only for troubleshooting)
                logging.debug(
                    f"get_db_attempts: User in cooldown - email={email[:10]}..., "
                    f"latest_count={latest_count}, free_attempts={free_attempts}, "
                    f"remaining={remaining_min}m {remaining_sec}s"
                )
                return {
                    'has_recent_request': True,
                    'is_in_cooldown': True,
                    'attempts_count': attempts_count,
                    'free_attempts': free_attempts,
                    'latest_attempt_count': latest_count,
                    'delay_minutes': delay_minutes,
                    'remaining_minutes': remaining_min,
                    'remaining_seconds': remaining_sec,
                    # During a delay every attempt needs the CAPTCHA, so a right password can still sign in, but not by guessing.
                    'requires_captcha': is_recaptcha_configured()
                }
            else:
                # Cooldown expired but user still has attempts > free_attempts
                # Log at DEBUG level (only for troubleshooting)
                logging.debug(
                    f"get_db_attempts: Cooldown expired - email={email[:10]}..., "
                    f"latest_count={latest_count}, free_attempts={free_attempts}, "
                    f"remaining_time={remaining_time.total_seconds()}s"
                )
    
    # Fallback: Check if user has exceeded free attempts based on valid attempts count
    # This handles edge cases where all attempts have expired but we still want to track the count
    if attempts_count > free_attempts and valid_attempts:
        # Get the most recent valid attempt to calculate remaining time
        latest_valid_attempt = valid_attempts[0]  # Already ordered by desc
        latest_time = latest_valid_attempt.attempted_at
        latest_count = latest_valid_attempt.attempt_count
        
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
                'requires_captcha': is_recaptcha_configured()
            }
    
    # Determine next delay and CAPTCHA requirement
    next_attempt_count = attempts_count + 1
    next_delay_minutes = delay_schedule.get(next_attempt_count, max(delay_schedule.values())) if next_attempt_count > free_attempts else 0
    
    # Only require CAPTCHA if it's configured
    requires_captcha = (recent_failures + 1 >= config['captcha_threshold']) and is_recaptcha_configured()
    
    return {
        'has_recent_request': attempts_count > 0,
        'is_in_cooldown': False,
        'attempts_count': attempts_count,
        'free_attempts': free_attempts,
        'next_delay_minutes': next_delay_minutes,
        'requires_captcha': requires_captcha
    }

def record_db_attempt(email, attempt_type='login', was_successful=False, failure_reason=None):
    """Record attempt in database with same logic as session system"""
    # Get the maximum attempt_count from existing valid attempts to ensure continuity
    # This handles cases where old attempts have expired
    config = get_rate_limit_config(attempt_type)
    free_attempts = config['free_attempts']
    delay_schedule = config['delay_schedule']
    current_time = TimeService.get_current_utc()
    
    # Get all attempts to find max attempt_count from valid attempts only
    all_attempts = SecurityAttempt.query.filter_by(
        email=email,
        attempt_type=attempt_type
    ).all()
    
    max_attempt_count = 0
    valid_attempts_count = 0
    for attempt in all_attempts:
        attempt_time = attempt.attempted_at
        if attempt_time and attempt_time.tzinfo is None:
            attempt_time = attempt_time.replace(tzinfo=timezone.utc)
        
        # Check if this attempt is still valid (same logic as get_db_attempts)
        is_valid = False
        if attempt.attempt_count <= free_attempts:
            # Free attempts never expire
            is_valid = True
        else:
            delay_minutes = delay_schedule.get(attempt.attempt_count, max(delay_schedule.values()))
            cutoff_time = current_time - timedelta(minutes=delay_minutes)
            if attempt_time > cutoff_time:
                is_valid = True
        
        if is_valid:
            max_attempt_count = max(max_attempt_count, attempt.attempt_count)
            valid_attempts_count += 1
    
    # Next attempt number should be max + 1, or valid_attempts_count + 1, whichever is higher
    # This ensures we don't reuse attempt numbers from expired attempts
    next_attempt_number = max(max_attempt_count + 1, valid_attempts_count + 1)
    
    # Record the attempt (failure_reason column will be added via migration)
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

def record_login_attempt_db(email, was_successful=False, failure_reason=None):
    """Record login attempt in database"""
    return record_db_attempt(email, 'login', was_successful, failure_reason)

def clear_login_attempts_db(email):
    """Clear login attempts after successful login"""
    return clear_db_attempts(email, 'login')

def get_reset_attempts_db(email):
    """Get forgot password attempts with database storage"""
    return get_db_attempts(email, 'forgot_password')

def record_reset_attempt_db(email, failure_reason=None):
    """Record forgot password attempt in database"""
    return record_db_attempt(email, 'forgot_password', was_successful=True, failure_reason=failure_reason)

# ============================================================================
# RATE LIMITING UI HELPERS (DRY - Shared by login and forgot password)
# ============================================================================

def format_cooldown_time_message(remaining_minutes: int, remaining_seconds: int) -> str:
    """
    Format cooldown time into a user-friendly message.
    
    Args:
        remaining_minutes: Minutes remaining in cooldown
        remaining_seconds: Seconds remaining in cooldown
        
    Returns:
        Formatted time message string
    """
    if remaining_minutes > 0:
        time_msg = f"{remaining_minutes} minuto{'s' if remaining_minutes != 1 else ''}"
        if remaining_seconds > 0:
            time_msg += f" e {remaining_seconds} segundo{'s' if remaining_seconds != 1 else ''}"
    else:
        time_msg = f"{remaining_seconds} segundo{'s' if remaining_seconds != 1 else ''}"
    
    return time_msg

def check_rate_limit_cooldown(rate_limit_info: Dict, action_name: str = 'tentar novamente') -> Tuple[bool, Optional[str], Optional[int], Optional[int]]:
    """
    Check if user is in cooldown and return formatted message.
    
    This is a DRY helper to avoid duplication between login and forgot_password routes.
    Follows separation of concerns: rate limiting logic is separate from route handling.
    
    Args:
        rate_limit_info: Rate limit information dict from get_db_attempts()
        action_name: Action name for the message (e.g., 'tentar novamente', 'fazer login')
        
    Returns:
        Tuple of (is_in_cooldown: bool, time_message: str or None, remaining_minutes: int or None, remaining_seconds: int or None)
    """
    if not rate_limit_info.get('is_in_cooldown', False):
        return False, None, None, None
    
    remaining_min = rate_limit_info.get('remaining_minutes', 0)
    remaining_sec = rate_limit_info.get('remaining_seconds', 0)
    
    # Format time message using helper function
    time_msg = format_cooldown_time_message(remaining_min, remaining_sec)
    cooldown_message = f'Muitas tentativas. Aguarde {time_msg} antes de {action_name}.'
    
    return True, cooldown_message, remaining_min, remaining_sec
