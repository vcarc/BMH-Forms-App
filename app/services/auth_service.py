"""
Authentication Service - Business logic for authentication operations.
Single responsibility: Handle all authentication-related business logic.

This service follows the existing service architecture pattern with clear
separation of concerns.
"""

import logging
from app.logging_config import describe_error
from markupsafe import Markup
from typing import Dict
from flask import current_app, url_for
from app.extensions import db
from app.models import User, CVSMember
from app.services.time_service import TimeService
from app.session_security import ACCOUNT_STAMP, account_stamp
from app.services.auth_helpers import (
    validate_cpf,
    find_by_cpf,
    validate_password_strength,
    validate_email_format,
    validate_name_format,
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
    get_reset_attempts_db,
    record_reset_attempt_db,
    check_rate_limit_cooldown,
    get_rate_limit_config,
    delay_for_failure,
    DELAY_TIERS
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
    
    def _login_cooldown(self, email: str, rate_limit: Dict) -> Dict:
        """The existing countdown answer: no password check and nothing recorded."""
        remaining_min = rate_limit.get('remaining_minutes', 0)
        remaining_sec = rate_limit.get('remaining_seconds', 0)
        current_app.logger.info(
            f"Login blocked: user in cooldown: {mask_email(email)} (remaining: {remaining_min}m {remaining_sec}s)"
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
                'requires_captcha': rate_limit['requires_captcha'],
                'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY'),
                'prefill_email': email
            }
        }

    def _login_captcha_failed(self, email: str) -> Dict:
        """The existing refused-CAPTCHA answer: no password check and nothing recorded, so it never extends a restriction."""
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
        
        # Order: a running cooldown answers alone; from the CAPTCHA threshold a passing CAPTCHA comes before the
        # password. Neither a cooldown nor a refused CAPTCHA checks the password or records anything.
        login_rate_limit = get_login_attempts_db(email)
        free_attempts = login_rate_limit['free_attempts']
        current_app.logger.debug(
            f"Login attempt for {mask_email(email)}: "
            f"is_in_cooldown={login_rate_limit.get('is_in_cooldown', False)}, "
            f"attempts_count={login_rate_limit.get('attempts_count', 0)}, "
            f"free_attempts={free_attempts}, "
            f"requires_captcha={login_rate_limit['requires_captcha']}"
        )
        if login_rate_limit.get('is_in_cooldown'):
            return self._login_cooldown(email, login_rate_limit)

        captcha_verified = False
        if login_rate_limit['requires_captcha']:
            # Asked of Google before the account is locked, so the lock never waits for the network.
            captcha_verified, recaptcha_score, error_msg = verify_recaptcha(recaptcha_token, 'login', require_action=True)
            if not captcha_verified:
                current_app.logger.warning(
                    f"Login refused before the password check: reCAPTCHA failed for {mask_email(email)} "
                    f"(error: {error_msg}, score: {recaptcha_score})"
                )
                return self._login_captcha_failed(email)

        user = User.query.filter_by(email=email).first()
        if user:
            # One attempt at a time per account: a fresh transaction takes the account's row lock before reading the
            # failures, so a parallel request waits and then sees the failure this one records. Recording or clearing
            # commits, which releases the lock. An unknown email has no row and no password to guess.
            # The id is kept first: reading it after the commit would reload the row before the lock and fix the
            # transaction's snapshot too early (MySQL REPEATABLE READ), hiding a parallel request's failure.
            user_id = user.id
            db.session.commit()
            user = User.query.filter_by(id=user_id).with_for_update().first()
            login_rate_limit = get_login_attempts_db(email)
            if login_rate_limit.get('is_in_cooldown'):
                db.session.commit()
                return self._login_cooldown(email, login_rate_limit)
            if login_rate_limit['requires_captcha'] and not captcha_verified:
                db.session.commit()
                return self._login_captcha_failed(email)

        password_correct = user and user.check_password(password)

        if password_correct:
            # Past the threshold a right password has passed the CAPTCHA above.
            clear_login_attempts_db(email)
            db.session.commit()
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
            # WRONG PASSWORD: recorded, which may start a delay.
            record_login_attempt_db(email)

            # Get updated attempt information after recording
            updated_rate_limit = get_login_attempts_db(email)
            current_attempts = updated_rate_limit['attempts_count']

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
                        'requires_captcha': updated_rate_limit['requires_captcha'],
                        'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY'),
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
                    'remaining_seconds': login_rate_limit['remaining_seconds'],
                    'requires_captcha': login_rate_limit['requires_captcha'],
                    'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY')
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
            'full_name': user.full_name,
            ACCOUNT_STAMP: account_stamp(user)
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
        
        # Get existing user if they exist
        existing_user = find_by_cpf(User, cpf) if user_exists else None
        
        # Check if member exists in CVS database
        member = find_by_cpf(CVSMember, cpf)
        
        # Check if email already exists
        existing_email = User.query.filter_by(email=email).first()
        if existing_email and existing_email is not existing_user:
            validation_errors['email'] = 'Um usuário com este email já existe.'
            return {
                'success': False,
                'user': None,
                'error_message': 'Um usuário com este email já existe.',
                'validation_errors': validation_errors
            }
        
        try:
            if member:
                member.cpf = cpf  # the account and its CVS member are matched by CPF
            if existing_user:
                # Update existing pre-registered user
                user = existing_user
                user.cpf = cpf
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
        
        def cooldown_answer(rate_limit):
            """The countdown during a delay, or None: nothing is recorded and no email is sent."""
            is_cooldown, _, remaining_min, remaining_sec = check_rate_limit_cooldown(
                rate_limit,
                action_name='tentar novamente'
            )
            if not is_cooldown:
                return None
            # The same fixed text as login: the button's live countdown shows the time, so the message never goes stale.
            return {
                'success': False,
                'error_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                'flash_message': 'Muitas tentativas. Aguarde antes de tentar novamente.',
                'flash_category': 'warning',
                'template_context': {
                    'is_rate_limited': True,
                    'remaining_minutes': remaining_min,
                    'remaining_seconds': remaining_sec,
                    'requires_captcha': rate_limit['requires_captcha'],
                    'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY')
                }
            }

        def captcha_failed_answer():
            """Not recorded, like login: a refused CAPTCHA never extends the wait."""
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

        session_rate_limit = get_reset_attempts_db(email)
        current_attempts = session_rate_limit['attempts_count']
        answer = cooldown_answer(session_rate_limit)
        if answer:
            return answer
        
        requires_captcha = session_rate_limit['requires_captcha']
        
        if requires_captcha:
            if recaptcha_token is None:
                # No token field: the page was opened without the CAPTCHA, before the address was known. Nothing is
                # recorded or sent; the page comes back with the CAPTCHA and submits itself once. That submission
                # has the field, even when empty, so it never reaches this answer again.
                return {
                    'success': False,
                    'error_message': None,
                    'template_context': {
                        'requires_captcha': True,
                        'captcha_site_key': current_app.config.get('RECAPTCHA_SITE_KEY'),
                        'prefill_email': email,
                        'submit_with_captcha': True
                    }
                }
            is_valid, score, error_msg = verify_recaptcha(recaptcha_token, 'forgot_password')
            
            if not is_valid:
                current_app.logger.warning(f"reCAPTCHA failed for {mask_email(email)}: {error_msg}")
                return captcha_failed_answer()

        user = User.query.filter_by(email=email).first()
        if user:
            # One request at a time per account, as login: the row lock comes first in a fresh transaction, so the
            # failures read next include a parallel request's. Recording commits and releases it before any email.
            # The id is kept first: reading it after the commit would reload the row before the lock and fix the
            # transaction's snapshot too early (MySQL REPEATABLE READ), hiding a parallel request's failure.
            user_id = user.id
            db.session.commit()
            user = User.query.filter_by(id=user_id).with_for_update().first()
            session_rate_limit = get_reset_attempts_db(email)
            current_attempts = session_rate_limit['attempts_count']
            answer = cooldown_answer(session_rate_limit)
            if answer:
                db.session.commit()
                return answer
            if session_rate_limit['requires_captcha'] and not requires_captcha:
                db.session.commit()
                return captcha_failed_answer()

        # Before the request that starts a longer delay, say how long it will be. The count is per email, whether or
        # not an account exists, so the warning reveals nothing about registration.
        flash_messages = []
        config = get_rate_limit_config('forgot_password')
        delay_now = delay_for_failure(current_attempts, config['free_attempts'], config['delay_schedule'])
        delay_next = session_rate_limit['next_delay_minutes']
        if delay_now and delay_next > delay_now:
            last_tier = current_attempts + 1 - config['free_attempts'] > DELAY_TIERS[-1]
            flash_messages.append(('warning' if last_tier else 'info',
                                   f"Atenção: Após esta tentativa, você precisará aguardar {delay_next} minuto{'s' if delay_next != 1 else ''}."))

        # Record the attempt
        record_reset_attempt_db(email)
        
        # Get updated attempt information after recording for CAPTCHA calculation
        updated_session_rate_limit = get_reset_attempts_db(email)
        next_requires_captcha = updated_session_rate_limit.get('requires_captcha', False)
        
        # The account was looked up above: send only to a completed, confirmed account.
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
            # The new password and the clearing of the login failures are saved together: the helper commits the
            # session when it deletes rows, and the commit below saves the password when there were none. A failure
            # before either commit rolls both back. The forgot-password history stays, so requests remain limited.
            user.set_password(new_password)
            clear_login_attempts_db(user.email)
            db.session.commit()

            return {
                'success': True,
                'error_message': None,
                'user': user
            }
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error resetting password: {str(e)}")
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
            logger.error(f"Error verifying email: {str(e)}")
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
            logger.error(f"Error resending verification email: {str(e)}")
            return {
                'success': False,
                'error_message': 'Erro ao reenviar email. Por favor, tente novamente.'
            }

