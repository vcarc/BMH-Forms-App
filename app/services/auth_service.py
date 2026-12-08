"""
Authentication Service - Business logic for authentication operations.
Single responsibility: Handle all authentication-related business logic.

This service follows the existing service architecture pattern with clear
separation of concerns.
"""

import logging
from app.logging_config import describe_error
from markupsafe import Markup
from typing import Dict, Optional, Tuple
from flask import current_app, url_for
from app.extensions import db
from app.models import User, CVSMember
from app.services.time_service import TimeService
from app.blueprints.auth.utils import (
    validate_cpf,
    validate_password_strength,
    validate_email_format,
    validate_name_format,
    sanitize_input,
    generate_email_verification_token,
    validate_email_verification_token,
    generate_reset_token,
    validate_reset_token,
    send_confirmation_email,
    send_reset_email,
    mask_email,
    verify_recaptcha,
    get_login_attempts_db,
    record_login_attempt_db,
    clear_login_attempts_db,
    is_recaptcha_configured,
    get_reset_attempts_db,
    record_reset_attempt_db,
    check_rate_limit_cooldown,
    format_cooldown_time_message
)

logger = logging.getLogger(__name__)


class AuthService:
    """
    Service for handling all authentication operations.
    
    This service encapsulates all business logic related to authentication:
    - User login (password verification, rate limiting, CAPTCHA)
    - User registration
    - Password reset
    - Email verification
    - Session management
    """
    
    def __init__(self):
        self.time_service = TimeService()
    
    # ============================================================================
    # LOGIN OPERATIONS
    # ============================================================================
    
    def authenticate_user(self, email: str, password: str, recaptcha_token: str = None) -> Dict:
        """
        Authenticate a user with email and password.
        Handles rate limiting, CAPTCHA, and cooldown checks.
        
        Priority: Cooldown > CAPTCHA > Rate Limiting
        
        Args:
            email: User email address
            password: User password
            recaptcha_token: reCAPTCHA token if required
            
        Returns:
            Dict with:
            - success: bool - Whether authentication was successful
            - user: User object if successful, None otherwise
            - error_type: str - 'cooldown', 'captcha_failed', 'invalid_credentials', None
            - error_message: str - Error message for user
            - flash_message: str - Flash message to display
            - flash_category: str - Flash message category ('error', 'warning', 'success')
            - rate_limit_info: dict - Rate limiting information (cooldown, attempts, etc.)
            - requires_captcha: bool - Whether CAPTCHA is required for next attempt
            - template_context: dict - Additional template context
        """
        # Validate email format
        email_validation = validate_email_format(email)
        if not email_validation['valid']:
            return {
                'success': False,
                'user': None,
                'error_type': 'validation_error',
                'error_message': email_validation['message'],
                'flash_message': email_validation['message'],
                'flash_category': 'error',
                'template_context': {'prefill_email': email}
            }
        
        email = email_validation['email']
        
        # Validate password is provided
        if not password:
            return {
                'success': False,
                'user': None,
                'error_type': 'validation_error',
                'error_message': 'Senha é obrigatória.',
                'flash_message': 'Senha é obrigatória.',
                'flash_category': 'error',
                'template_context': {'prefill_email': email}
            }
        
        # CRITICAL: Check password FIRST before rate limiting
        # This ensures legitimate users with correct passwords can always login,
        # even if they're in cooldown (they may have been unblocked or cooldown expired)
        user = User.query.filter_by(email=email).first()
        password_correct = user and user.check_password(password)
        
        # Get rate limiting info
        login_rate_limit = get_login_attempts_db(email)
        free_attempts = login_rate_limit['free_attempts']
        requires_captcha = login_rate_limit['requires_captcha']
        
        # Log rate limit state for debugging (DEBUG level - only shows when debugging)
        current_app.logger.debug(
            f"Login attempt for {mask_email(email)}: "
            f"is_in_cooldown={login_rate_limit.get('is_in_cooldown', False)}, "
            f"attempts_count={login_rate_limit.get('attempts_count', 0)}, "
            f"free_attempts={free_attempts}, "
            f"requires_captcha={requires_captcha}"
        )
        
        # Handle based on password result
        if password_correct:
            # CORRECT PASSWORD - Use reCAPTCHA score for risk assessment, not hard blocking
            # This ensures legitimate users can always login with correct credentials
            if requires_captcha:
                recaptcha_valid, recaptcha_score, error_msg = verify_recaptcha(recaptcha_token, 'login')
                
                # Log reCAPTCHA score for security monitoring (but don't block)
                if recaptcha_score is not None:
                    if recaptcha_score < 0.3:
                        current_app.logger.warning(
                            f"Very low reCAPTCHA score for successful login: {mask_email(email)} "
                            f"(score: {recaptcha_score:.2f}) - Consider requiring additional verification"
                        )
                    elif recaptcha_score < 0.5:
                        current_app.logger.info(
                            f"Low reCAPTCHA score for successful login: {mask_email(email)} "
                            f"(score: {recaptcha_score:.2f})"
                        )
                    else:
                        current_app.logger.info(
                            f"Successful login with good reCAPTCHA score: {mask_email(email)} "
                            f"(score: {recaptcha_score:.2f})"
                        )
                
                # If reCAPTCHA token is missing or invalid, log but don't block
                if not recaptcha_valid:
                    current_app.logger.warning(
                        f"reCAPTCHA verification failed for successful login: {mask_email(email)} "
                        f"(error: {error_msg}) - Allowing login but logging for security"
                    )
            
            # Always allow login with correct password (reCAPTCHA is just for risk assessment)
            clear_login_attempts_db(email)
            
            return {
                'success': True,
                'user': user,
                'error_type': None,
                'error_message': None,
                'flash_message': None,
                'flash_category': None,
                'template_context': {}
            }
        else:
            # WRONG PASSWORD - Industry Standard Flow:
            # 1. Check cooldown first (if in cooldown, block immediately)
            # 2. If not in cooldown, verify CAPTCHA if required
            # 3. If CAPTCHA fails, block without recording attempt (protects rate limit)
            # 4. If CAPTCHA passes (or not required), record attempt
            # 5. After recording, check if cooldown was triggered
            
            # Step 1: Check cooldown FIRST (highest priority)
            # If user is in cooldown, block immediately - cooldown message takes priority
            is_cooldown, cooldown_msg, remaining_min, remaining_sec = check_rate_limit_cooldown(
                login_rate_limit,
                action_name='tentar novamente'
            )
            
            # Additional safeguard: Check is_in_cooldown flag directly
            if not is_cooldown and login_rate_limit.get('is_in_cooldown', False):
                remaining_min = login_rate_limit.get('remaining_minutes', 0)
                remaining_sec = login_rate_limit.get('remaining_seconds', 0)
                is_cooldown = True
                current_app.logger.debug(
                    f"Cooldown detected via direct flag check: {mask_email(email)}"
                )
            
            if is_cooldown:
                # User is in cooldown - show time remaining (cooldown message takes priority)
                if remaining_min is None:
                    remaining_min = login_rate_limit.get('remaining_minutes', 0)
                if remaining_sec is None:
                    remaining_sec = login_rate_limit.get('remaining_seconds', 0)
                
                current_app.logger.info(
                    f"Login blocked: user in cooldown: {mask_email(email)} "
                    f"(remaining: {remaining_min}m {remaining_sec}s)"
                )
                
                return {
                    'success': False,
                    'user': None,
                    'error_type': 'cooldown',
                    'error_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                    'flash_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                    'flash_category': 'warning',
                    'template_context': {
                        'is_rate_limited': True,
                        'remaining_minutes': remaining_min,
                        'remaining_seconds': remaining_sec,
                        'prefill_email': email
                    }
                }
            
            # Step 2: Check if next attempt would trigger cooldown
            # If so, we need to record the attempt even if CAPTCHA fails, so cooldown can trigger
            current_attempts = login_rate_limit.get('attempts_count', 0)
            next_attempt_count = current_attempts + 1
            would_trigger_cooldown = next_attempt_count > free_attempts
            
            # Step 3: Verify CAPTCHA if required
            # verify_recaptcha() already uses the minimum score from security settings
            # It returns False if score < configured minimum (from database or config)
            # Industry standard: Trust the verification result - it's already configured via settings
            captcha_failed = False
            if requires_captcha:
                recaptcha_valid, recaptcha_score, error_msg = verify_recaptcha(recaptcha_token, 'login')
                
                if not recaptcha_valid:
                    captcha_failed = True
                    
                    # If this attempt would trigger cooldown, record it anyway so cooldown can trigger
                    # This ensures cooldown always happens when it should, even if CAPTCHA fails
                    if would_trigger_cooldown:
                        current_app.logger.info(
                            f"CAPTCHA failed but recording attempt to trigger cooldown: {mask_email(email)} "
                            f"(error: {error_msg}, score: {recaptcha_score}, next_attempt={next_attempt_count})"
                        )
                        # Record the attempt so cooldown can trigger
                        record_login_attempt_db(email)
                        
                        # Get updated attempt information after recording
                        updated_rate_limit = get_login_attempts_db(email)
                        
                        # Check if user is now in cooldown after this attempt
                        is_cooldown, cooldown_msg, remaining_min, remaining_sec = check_rate_limit_cooldown(
                            updated_rate_limit,
                            action_name='tentar novamente'
                        )
                        
                        if is_cooldown:
                            # User has exceeded free attempts and is now in cooldown
                            return {
                                'success': False,
                                'user': None,
                                'error_type': 'cooldown',
                                'error_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                                'flash_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                                'flash_category': 'warning',
                                'rate_limit_info': {
                                    'is_rate_limited': True,
                                    'remaining_minutes': remaining_min,
                                    'remaining_seconds': remaining_sec
                                },
                                'template_context': {
                                    'is_rate_limited': True,
                                    'remaining_minutes': remaining_min,
                                    'remaining_seconds': remaining_sec,
                                    'prefill_email': email
                                }
                            }
                    
                    # If not triggering cooldown, block without recording attempt (protects rate limit)
                    current_app.logger.warning(
                        f"Login blocked: wrong password + reCAPTCHA failed: {mask_email(email)} "
                        f"(error: {error_msg}, score: {recaptcha_score}) - Blocked without consuming rate limit"
                    )
                    return {
                        'success': False,
                        'user': None,
                        'error_type': 'captcha_failed',
                        'error_message': 'Falha na verificação de segurança. Tente novamente.',
                        'flash_message': 'Falha na verificação de segurança. Tente novamente.',
                        'flash_category': 'error',
                        'template_context': {
                            'requires_captcha': True,
                            'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY'),
                            'prefill_email': email
                        }
                    }
                
                # Log score for monitoring (verification passed, so score >= configured minimum)
                if recaptcha_score is not None:
                    current_app.logger.debug(
                        f"Login attempt with reCAPTCHA score: {mask_email(email)} "
                        f"(score: {recaptcha_score:.2f})"
                    )
            
            # Step 4: Rate limiting (record attempt and check cooldown)
            # CAPTCHA passed (or not required) - record the attempt
            # Note: If CAPTCHA failed but would trigger cooldown, attempt was already recorded above
            if not captcha_failed:
                record_login_attempt_db(email)
            
            # Get updated attempt information after recording
            updated_rate_limit = get_login_attempts_db(email)
            current_attempts = updated_rate_limit['attempts_count']
            
            # Check if user is now in cooldown after this attempt
            is_cooldown, cooldown_msg, remaining_min, remaining_sec = check_rate_limit_cooldown(
                updated_rate_limit,
                action_name='tentar novamente'
            )
            
            if is_cooldown:
                # User has exceeded free attempts and is now in cooldown
                return {
                    'success': False,
                    'user': None,
                    'error_type': 'cooldown',
                    'error_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                    'flash_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                    'flash_category': 'warning',
                    'rate_limit_info': {
                        'is_rate_limited': True,
                        'remaining_minutes': remaining_min,
                        'remaining_seconds': remaining_sec
                    },
                    'template_context': {
                        'is_rate_limited': True,
                        'remaining_minutes': remaining_min,
                        'remaining_seconds': remaining_sec,
                        'prefill_email': email
                    }
                }
            
            # Calculate remaining attempts before cooldown
            # Cooldown starts when attempt_count > free_attempts (attempt free_attempts+1 triggers cooldown)
            # Show attempts as: free_attempts, free_attempts-1, ..., 2, 1 (never 0)
            # Formula: remaining_attempts = free_attempts - current_attempts + 1
            remaining_attempts = free_attempts - current_attempts + 1
            
            # Build error message with links
            forgot_password_url = url_for('auth.forgot_password') + f'?email={email}'
            criar_conta_url = url_for('auth.criar_conta')
            error_message = Markup(
                'E-mail ou senha inválidos. Restam {remaining} tentativa{plural}. '
                '<a href="{forgot}" class="hover:underline">Esqueceu sua senha?</a> ou '
                '<a href="{register}" class="hover:underline">Crie sua conta.</a>'
            ).format(remaining=remaining_attempts, plural="s" if remaining_attempts != 1 else "",
                     forgot=forgot_password_url, register=criar_conta_url)
            
            # Check if CAPTCHA will be required for next attempt
            next_requires_captcha = updated_rate_limit.get('requires_captcha', False)
            
            return {
                'success': False,
                'user': None,
                'error_type': 'invalid_credentials',
                'error_message': error_message,
                'flash_message': error_message,
                'flash_category': 'error',
                'requires_captcha': next_requires_captcha,
                'template_context': {
                    'prefill_email': email,
                    'requires_captcha': next_requires_captcha,
                    'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY')
                }
            }
    
    def get_login_page_context(self, email: str = None) -> Dict:
        """
        Get context data for login page (rate limiting, CAPTCHA requirements).
        
        Args:
            email: Optional email to check rate limiting for
            
        Returns:
            Dict with template context
        """
        context = {'prefill_email': email or ''}
        
        if email:
            login_rate_limit = get_login_attempts_db(email)
            
            # Check if user is in cooldown
            if login_rate_limit['is_in_cooldown']:
                context.update({
                    'is_rate_limited': True,
                    'remaining_minutes': login_rate_limit['remaining_minutes'],
                    'remaining_seconds': login_rate_limit['remaining_seconds']
                })
                return context
            
            # Check if CAPTCHA should be shown
            requires_captcha = login_rate_limit['requires_captcha']
            if requires_captcha:
                context.update({
                    'requires_captcha': True,
                    'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY')
                })
        
        return context
    
    def create_user_session(self, user: User) -> Dict:
        """
        Create session data for authenticated user.
        
        Args:
            user: User object
            
        Returns:
            Dict with session data
        """
        return {
            'user_email': user.email,
            'user_id': user.id,
            'is_cvs_member': user.is_cvs_member,
            'is_admin': user.is_admin,
            'full_name': user.full_name
        }
    
    # ============================================================================
    # REGISTRATION OPERATIONS
    # ============================================================================
    
    def register_user(self, email: str, password: str, confirm_password: str,
                     full_name: str, cpf: str, is_cvs_member: bool, 
                     id_dav: str = None) -> Dict:
        """
        Register a new user.
        
        Args:
            email: User email
            password: User password
            confirm_password: Password confirmation
            full_name: User full name
            cpf: User CPF
            is_cvs_member: Whether user is CVS member
            id_dav: CVS ID DAV if applicable
            
        Returns:
            Dict with:
            - success: bool
            - user: User object if successful
            - error_message: str
            - validation_errors: dict
        """
        validation_errors = {}
        
        # Validate email
        email_validation = validate_email_format(email)
        if not email_validation['valid']:
            validation_errors['email'] = email_validation['message']
            return {
                'success': False,
                'user': None,
                'error_message': email_validation['message'],
                'validation_errors': validation_errors
            }
        email = email_validation['email']
        
        # Validate name
        name_validation = validate_name_format(full_name)
        if not name_validation['valid']:
            validation_errors['full_name'] = name_validation['message']
            return {
                'success': False,
                'user': None,
                'error_message': name_validation['message'],
                'validation_errors': validation_errors
            }
        full_name = name_validation['name']
        
        # Validate password
        password_validation = validate_password_strength(password)
        if not password_validation['valid']:
            validation_errors['password'] = password_validation['message']
            return {
                'success': False,
                'user': None,
                'error_message': password_validation['message'],
                'validation_errors': validation_errors
            }
        
        # Check password confirmation
        if password != confirm_password:
            validation_errors['confirm_password'] = 'As senhas não coincidem.'
            return {
                'success': False,
                'user': None,
                'error_message': 'As senhas não coincidem.',
                'validation_errors': validation_errors
            }
        
        # Validate CPF
        cpf_validation = validate_cpf(cpf)
        if not cpf_validation['valid']:
            validation_errors['cpf'] = cpf_validation['message']
            return {
                'success': False,
                'user': None,
                'error_message': cpf_validation['message'],
                'validation_errors': validation_errors
            }
        cpf = cpf_validation['cpf']
        
        # Get validation info from CPF validation
        user_exists = cpf_validation.get('user_exists', False)
        is_member = cpf_validation.get('is_member', False)
        
        # Get existing user if they exist
        existing_user = User.query.filter_by(cpf=cpf).first() if user_exists else None
        
        # Check if member exists in CVS database
        member = CVSMember.query.filter_by(cpf=cpf).first()
        
        # Check if email already exists
        existing_email = User.query.filter_by(email=email).first()
        if existing_email and existing_email.cpf != cpf:
            validation_errors['email'] = 'Um usuário com este email já existe.'
            return {
                'success': False,
                'user': None,
                'error_message': 'Um usuário com este email já existe.',
                'validation_errors': validation_errors
            }
        
        try:
            if existing_user:
                # Update existing pre-registered user
                user = existing_user
                user.email = email
                user.full_name = full_name or (member.full_name if member else user.full_name)
                user.is_cvs_member = bool(member and member.id_dav)
                user.set_password(password)
            else:
                # Create new user
                user = User(
                    cpf=cpf,
                    email=email,
                    full_name=full_name or (member.full_name if member else ''),
                    is_cvs_member=bool(member and member.id_dav),
                    is_preregistered=True
                )
                user.set_password(password)
                db.session.add(user)
            
            # Generate confirmation token
            token = generate_email_verification_token(user)
            
            # Commit changes
            db.session.commit()
            
            # Send confirmation email
            send_confirmation_email(user, token)
            
            return {
                'success': True,
                'user': user,
                'error_message': None,
                'validation_errors': {}
            }
            
        except Exception as e:
            db.session.rollback()
            logger.error("Error registering user: %s", describe_error(e))
            return {
                'success': False,
                'user': None,
                'error_message': 'Erro ao criar conta. Por favor, tente novamente.',
                'validation_errors': {}
            }
    
    # ============================================================================
    # PASSWORD RESET OPERATIONS
    # ============================================================================
    
    def request_password_reset(self, email: str, recaptcha_token: str = None) -> Dict:
        """
        Request password reset for a user.
        
        Args:
            email: User email
            recaptcha_token: reCAPTCHA token if required
            
        Returns:
            Dict with success status and messages
        """
        # Validate email
        email_validation = validate_email_format(email)
        if not email_validation['valid']:
            return {
                'success': False,
                'error_message': email_validation['message'],
                'template_context': {}
            }
        
        email = email_validation['email']
        
        # Get rate limiting info
        session_rate_limit = get_reset_attempts_db(email)
        current_attempts = session_rate_limit['attempts_count']
        
        # Check cooldown using DRY helper function
        is_cooldown, cooldown_msg, remaining_min, remaining_sec = check_rate_limit_cooldown(
            session_rate_limit,
            action_name='tentar novamente'
        )
        
        if is_cooldown:
            # User is blocked - show cooldown message
            return {
                'success': False,
                'error_message': cooldown_msg,
                'flash_message': cooldown_msg,
                'flash_category': 'warning',
                'template_context': {
                    'is_rate_limited': True,
                    'remaining_minutes': remaining_min,
                    'remaining_seconds': remaining_sec
                }
            }
        
        # reCAPTCHA verification for attempts 2+ (progressive protection)
        requires_captcha = (current_attempts >= 1) and is_recaptcha_configured()
        
        if requires_captcha:
            is_valid, score, error_msg = verify_recaptcha(recaptcha_token, 'forgot_password')
            
            if not is_valid:
                # Record failed attempt with reCAPTCHA failure reason
                failure_reason = 'recaptcha_missing' if not recaptcha_token else 'recaptcha_failed'
                record_reset_attempt_db(email, failure_reason=failure_reason)
                current_app.logger.warning(f"reCAPTCHA failed for {mask_email(email)}: {error_msg}")
                return {
                    'success': False,
                    'error_message': 'Falha na verificação de segurança. Tente novamente.',
                    'flash_message': 'Falha na verificação de segurança. Tente novamente.',
                    'flash_category': 'error',
                    'template_context': {
                        'requires_captcha': True,
                        'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY')
                    }
                }
        
        # Show progressive warning messages based on what the NEXT delay will be
        next_attempt_number = current_attempts + 1
        flash_messages = []
        if current_attempts == 1:  # This will be attempt #2 - warn about 3 minute delay
            flash_messages.append(('info', 'Atenção: Após esta tentativa, você precisará aguardar 3 minutos.'))
        elif current_attempts == 2:  # This will be attempt #3 - warn about 10 minute delay
            flash_messages.append(('warning', 'Última tentativa antes do bloqueio de 10 minutos!'))
        
        # Record the attempt
        record_reset_attempt_db(email)
        
        # Get updated attempt information after recording for CAPTCHA calculation
        updated_session_rate_limit = get_reset_attempts_db(email)
        next_requires_captcha = updated_session_rate_limit.get('requires_captcha', False)
        
        # Now check if user exists and send email if appropriate
        user = User.query.filter_by(email=email).first()
        
        # Only send reset email to users who have:
        # 1. Completed registration (have password_hash)
        # 2. Confirmed their email
        if user and user.password_hash and user.is_confirmed:
            token = generate_reset_token(user)
            send_reset_email(user, token)
            return {
                'success': True,
                'error_message': None,
                'flash_messages': flash_messages,
                'template_context': {
                    'requires_captcha': next_requires_captcha,
                    'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY')
                }
            }
        else:
            # Don't reveal if email exists or not (security best practice)
            # But still record the attempt for rate limiting
            return {
                'success': True,
                'error_message': None,
                'flash_messages': flash_messages,
                'template_context': {
                    'requires_captcha': next_requires_captcha,
                    'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY')
                }
            }
    
    def reset_password(self, token: str, new_password: str) -> Dict:
        """
        Reset password using token.
        
        Args:
            token: Password reset token
            new_password: New password
            
        Returns:
            Dict with success status
        """
        # Validate token
        is_valid, user = validate_reset_token(token)
        
        if not is_valid or not user:
            return {
                'success': False,
                'error_message': 'Token inválido ou expirado.',
                'user': None
            }
        
        # Validate password strength
        password_validation = validate_password_strength(new_password)
        if not password_validation['valid']:
            return {
                'success': False,
                'error_message': password_validation['message'],
                'user': user
            }
        
        try:
            # Update password
            user.set_password(new_password)
            db.session.commit()
            
            return {
                'success': True,
                'error_message': None,
                'user': user
            }
        except Exception as e:
            db.session.rollback()
            logger.error("Error resetting password: %s", describe_error(e))
            return {
                'success': False,
                'error_message': 'Erro ao redefinir senha. Por favor, tente novamente.',
                'user': user
            }
    
    # ============================================================================
    # EMAIL VERIFICATION OPERATIONS
    # ============================================================================
    
    def verify_email(self, token: str) -> Dict:
        """
        Verify user email with token.
        
        Args:
            token: Email verification token
            
        Returns:
            Dict with success status and user info
        """
        is_valid, user = validate_email_verification_token(token)
        
        if not is_valid or not user:
            return {
                'success': False,
                'error_message': 'Token inválido ou expirado.',
                'user': None
            }
        
        try:
            # Mark email as confirmed
            user.is_confirmed = True
            db.session.commit()
            
            return {
                'success': True,
                'error_message': None,
                'user': user
            }
        except Exception as e:
            db.session.rollback()
            logger.error("Error verifying email: %s", describe_error(e))
            return {
                'success': False,
                'error_message': 'Erro ao confirmar email. Por favor, tente novamente.',
                'user': user
            }
    
    def resend_verification_email(self, email: str) -> Dict:
        """
        Resend email verification.
        
        Args:
            email: User email
            
        Returns:
            Dict with success status
        """
        # Validate email
        email_validation = validate_email_format(email)
        if not email_validation['valid']:
            return {
                'success': False,
                'error_message': email_validation['message']
            }
        
        email = email_validation['email']
        
        # Find user
        user = User.query.filter_by(email=email).first()
        
        if not user:
            # Don't reveal if user exists (security best practice)
            return {
                'success': True,
                'error_message': None
            }
        
        if user.is_confirmed:
            return {
                'success': False,
                'error_message': 'Este email já foi confirmado.'
            }
        
        try:
            # Generate new token
            token = generate_email_verification_token(user)
            db.session.commit()
            
            # Send confirmation email
            send_confirmation_email(user, token)
            
            return {
                'success': True,
                'error_message': None
            }
        except Exception as e:
            db.session.rollback()
            logger.error("Error resending verification email: %s", describe_error(e))
            return {
                'success': False,
                'error_message': 'Erro ao reenviar email. Por favor, tente novamente.'
            }

