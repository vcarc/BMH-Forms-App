"""
Security Management Service - Business logic for security panel operations.
Single responsibility: Handle all security-related admin operations including
blocked user analysis.

This service follows the existing service architecture pattern with clear
separation of concerns.
"""

import logging
from app.logging_config import describe_error
from typing import Dict, List, Tuple, Optional
from datetime import datetime, timedelta
from app.extensions import db
from app.models import (
    User, SecurityAttempt, SecuritySettings
)
from app.services.time_service import TimeService
from app.blueprints.auth.utils import (
    RATE_LIMIT_CONFIGS, get_db_attempts, clear_db_attempts, is_recaptcha_configured, get_rate_limit_config
)
from flask import current_app

logger = logging.getLogger(__name__)


class SecurityManagementService:
    """
    Security management service for admin operations.
    
    This service handles:
    - Blocked user analysis (users with rate limiting issues)
    - Security attempt clearing
    - Audit logging for security operations
    """
    
    def __init__(self):
        self.time_service = TimeService()
    
    # ============================================================================
    # BLOCKED USER ANALYSIS
    # ============================================================================
    
    def get_blocked_users(self, limit: int = 100, attempt_type: Optional[str] = None) -> List[Dict]:
        """
        Get list of users with active rate limiting blocks.
        
        Args:
            limit: Maximum number of blocked users to return
            attempt_type: 'login', 'forgot_password', or None for both
        
        Returns list of dicts with:
        - email: User email
        - attempt_count: Number of failed attempts
        - attempt_type: Type of attempt ('login' or 'forgot_password')
        - is_in_cooldown: Whether user is currently blocked
        - remaining_minutes: Minutes until unblock (if blocked)
        - remaining_seconds: Seconds until unblock (if blocked)
        - last_attempt: Timestamp of last attempt
        - user_info: User object if exists in database
        """
        current_time = self.time_service.get_current_utc()
        
        # Determine which attempt types to check
        attempt_types_to_check = ['login', 'forgot_password'] if attempt_type is None else [attempt_type]
        
        blocked_users = []
        
        for check_type in attempt_types_to_check:
            try:
                config = get_rate_limit_config(check_type)
            except Exception:
                # Fallback to default if function fails
                config = RATE_LIMIT_CONFIGS.get(check_type, {})
            
            free_attempts = config.get('free_attempts', 0)
            delay_schedule = config.get('delay_schedule', {})
            
            # Get all unique emails with attempts of this type (from database, not filtered)
            # This ensures we show ALL users with attempts, even if they've expired (1-hour rule)
            # This allows admins to manually unblock any user
            all_emails = db.session.query(SecurityAttempt.email).filter_by(
                attempt_type=check_type
            ).distinct().all()
            
            for (email,) in all_emails:
                # Get ALL attempts from database (not filtered by 1-hour expiration)
                # This ensures users appear in the list even if attempts have expired
                all_attempts = SecurityAttempt.query.filter_by(
                    email=email,
                    attempt_type=check_type
                ).order_by(SecurityAttempt.attempted_at.desc()).all()
                
                # Count ALL attempts in database (not just valid ones)
                total_attempts_in_db = len(all_attempts)
                
                # Only show users who have attempts in the database
                if total_attempts_in_db > 0:
                    # Get rate limit status for display (this uses filtered attempts for current status)
                    rate_limit_info = get_db_attempts(email, check_type)
                    user = User.query.filter_by(email=email).first()
                    
                    # Get the latest attempt for display
                    latest_attempt = all_attempts[0] if all_attempts else None
                    last_attempt_time = latest_attempt.attempted_at if latest_attempt else None
                    
                    blocked_users.append({
                        'email': email,
                        'attempt_count': total_attempts_in_db,  # Show total attempts in DB, not filtered count
                        'attempt_type': check_type,
                        'is_in_cooldown': rate_limit_info.get('is_in_cooldown', False),
                        'remaining_minutes': rate_limit_info.get('remaining_minutes', 0),
                        'remaining_seconds': rate_limit_info.get('remaining_seconds', 0),
                        'requires_captcha': rate_limit_info.get('requires_captcha', False),
                        'last_attempt': last_attempt_time,
                        'user_info': {
                            'id': user.id if user else None,
                            'full_name': user.full_name if user else None,
                            'is_confirmed': user.is_confirmed if user else None,
                            'created_at': user.created_at.isoformat() if user and user.created_at else None
                        } if user else None
                    })
        
        # Sort by attempt count (descending) and then by last attempt (descending)
        blocked_users.sort(key=lambda x: (x['attempt_count'], x['last_attempt'] or datetime.min), reverse=True)
        
        return blocked_users[:limit]
    
    def _get_last_attempt_time(self, email: str, attempt_type: str = 'login') -> Optional[datetime]:
        """Get timestamp of last attempt for an email and attempt type"""
        last_attempt = SecurityAttempt.query.filter_by(
            email=email,
            attempt_type=attempt_type
        ).order_by(SecurityAttempt.attempted_at.desc()).first()
        
        return last_attempt.attempted_at if last_attempt else None
    
    # ============================================================================
    # SECURITY ATTEMPT MANAGEMENT
    # ============================================================================
    
    def clear_security_attempts(
        self, 
        email: str, 
        attempt_type: Optional[str] = None
    ) -> Tuple[bool, str, int]:
        """
        Clear security attempts for an email.
        
        Args:
            email: Email address to clear attempts for
            attempt_type: 'login', 'forgot_password', or None for both
        
        Returns:
            Tuple of (success: bool, message: str, cleared_count: int)
        """
        if not email:
            return False, 'Email é obrigatório.', 0
        
        email = email.lower().strip()
        
        cleared_count = 0
        
        try:
            if attempt_type:
                # Clear specific type
                cleared_count = SecurityAttempt.query.filter_by(
                    email=email,
                    attempt_type=attempt_type
                ).delete()
                db.session.commit()
            else:
                # Clear all types
                cleared_count = SecurityAttempt.query.filter_by(
                    email=email
                ).delete()
                db.session.commit()
            
            logger.info(f"Cleared {cleared_count} security attempts for {email}")
            return True, 'Usuário desbloqueado com sucesso.', cleared_count
        except Exception as e:
            db.session.rollback()
            logger.error("Error clearing security attempts for %s: %s", email, describe_error(e))
            return False, 'Não foi possível limpar as tentativas de acesso. Tente novamente.', 0
    
    # ============================================================================
    # SECURITY SETTINGS UPDATE
    # ============================================================================
    
    def update_security_setting(self, setting_key: str, value, setting_type: str = 'string', admin_id: Optional[int] = None) -> Tuple[bool, str]:
        """
        Update a security setting.
        
        Args:
            setting_key: Key of the setting to update
            value: New value for the setting
            setting_type: Type of the setting (string, int, float, bool, json)
            admin_id: ID of admin performing the update
        
        Returns:
            Tuple of (success: bool, message: str)
        """
        try:
            SecuritySettings.set_setting(
                key=setting_key,
                value=value,
                setting_type=setting_type,
                updated_by=admin_id
            )
            logger.info(f"Security setting {setting_key} updated to {value} by admin {admin_id}")
            return True, f'Configuração atualizada com sucesso.'
        except Exception as e:
            logger.error("Error updating security setting %s: %s", setting_key, describe_error(e))
            return False, 'Não foi possível atualizar a configuração. Tente novamente.'
    
    # ============================================================================
    # SECURITY SETTINGS & CONFIGURATION
    # ============================================================================
    
    def get_security_settings(self) -> Dict:
        """
        Get current security settings and configuration.
        
        Returns dict with:
        - recaptcha: Configuration and status
        - rate_limiting: Login and forgot password settings
        - password_policy: Password requirements
        - session: Session configuration
        - statistics: Security statistics
        """
        app = current_app._get_current_object()
        
        # reCAPTCHA Settings - check for overrides in SecuritySettings
        recaptcha_enabled_override = SecuritySettings.get_setting('recaptcha_enabled', None)
        recaptcha_site_key = app.config.get('RECAPTCHA_SITE_KEY', '')
        recaptcha_secret_key = app.config.get('RECAPTCHA_SECRET_KEY', '')
        recaptcha_min_score_override = SecuritySettings.get_setting('recaptcha_minimum_score', None)
        recaptcha_min_score = recaptcha_min_score_override if recaptcha_min_score_override is not None else app.config.get('RECAPTCHA_MINIMUM_SCORE', 0.5)
        
        # If override exists, use it; otherwise check if configured
        if recaptcha_enabled_override is not None:
            recaptcha_enabled = bool(recaptcha_enabled_override)
        else:
            try:
                recaptcha_enabled = is_recaptcha_configured()
            except Exception:
                # Fallback if function fails
                recaptcha_enabled = bool(recaptcha_site_key and recaptcha_secret_key)
        
        # Mask keys for display
        masked_site_key = self._mask_key(recaptcha_site_key) if recaptcha_site_key else 'Not configured'
        masked_secret_key = self._mask_key(recaptcha_secret_key) if recaptcha_secret_key else 'Not configured'
        
        # Rate Limiting Settings - read from database first, then config
        try:
            login_config = get_rate_limit_config('login')
            forgot_password_config = get_rate_limit_config('forgot_password')
        except Exception:
            # Fallback to defaults if function fails
            login_config = RATE_LIMIT_CONFIGS.get('login', {})
            forgot_password_config = RATE_LIMIT_CONFIGS.get('forgot_password', {})
        
        # Session Settings
        session_lifetime = app.config.get('PERMANENT_SESSION_LIFETIME')
        session_lifetime_hours = session_lifetime.total_seconds() / 3600 if session_lifetime else None
        
        # Security Statistics
        stats = self.get_security_statistics()
        
        return {
            'recaptcha': {
                'enabled': recaptcha_enabled,
                'site_key': masked_site_key,
                'secret_key': masked_secret_key,
                'minimum_score': recaptcha_min_score,
                'type': 'v3',
                'verify_url': app.config.get('RECAPTCHA_VERIFY_URL', 'https://www.google.com/recaptcha/api/siteverify')
            },
            'rate_limiting': {
                'login': {
                    'free_attempts': login_config.get('free_attempts', 4),
                    'delay_schedule': login_config.get('delay_schedule', {}),
                    'captcha_threshold': login_config.get('captcha_threshold', 5)
                },
                'forgot_password': {
                    'free_attempts': forgot_password_config.get('free_attempts', 0),
                    'delay_schedule': forgot_password_config.get('delay_schedule', {}),
                    'captcha_threshold': forgot_password_config.get('captcha_threshold', 2)
                }
            },
            'password_policy': self._get_password_policy(),
            'session': {
                'lifetime_hours': session_lifetime_hours,
                'cookie_httponly': app.config.get('SESSION_COOKIE_HTTPONLY', True),
                'cookie_secure': app.config.get('SESSION_COOKIE_SECURE', False),
                'cookie_samesite': app.config.get('SESSION_COOKIE_SAMESITE', 'Lax')
            },
            'statistics': stats
        }
    
    def get_security_statistics(self) -> Dict:
        """
        Get security statistics.
        
        Returns dict with:
        - total_blocked_users: Count of users with active blocks
        - total_security_attempts: Total security attempts (last 24h)
        - recent_failed_logins: Failed login attempts (last 24h)
        """
        current_time = self.time_service.get_current_utc()
        last_24h = current_time - timedelta(hours=24)
        
        # Count blocked users
        blocked_users = self.get_blocked_users(limit=1000)
        total_blocked = len(blocked_users)
        
        # Count recent security attempts
        recent_attempts = SecurityAttempt.query.filter(
            SecurityAttempt.attempted_at >= last_24h
        ).count()
        
        # Count recent failed logins
        failed_logins = SecurityAttempt.query.filter(
            SecurityAttempt.attempt_type == 'login',
            SecurityAttempt.was_successful == False,
            SecurityAttempt.attempted_at >= last_24h
        ).count()
        
        return {
            'total_blocked_users': total_blocked,
            'total_security_attempts_24h': recent_attempts,
            'failed_logins_24h': failed_logins
        }
    
    def _get_password_policy(self) -> Dict:
        """Get password policy from database first, then config defaults"""
        app = current_app._get_current_object()
        
        # Try to get from database
        db_policy = SecuritySettings.get_setting('password_policy', None)
        if db_policy and isinstance(db_policy, dict):
            return db_policy
        
        # Fallback to config defaults
        default_policy = app.config.get('DEFAULT_PASSWORD_POLICY', {
            'min_length': 8,
            'max_length': 128,
            'requires_uppercase': True,
            'requires_lowercase': True,
            'requires_number': True,
            'requires_special': True
        })
        return default_policy
    
    def _mask_key(self, key: str, visible_chars: int = 4) -> str:
        """Mask a secret key showing only first and last few characters"""
        if not key or len(key) <= visible_chars * 2:
            return '*' * len(key) if key else ''
        return f"{key[:visible_chars]}...{key[-visible_chars:]}"

