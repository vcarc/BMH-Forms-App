"""
Time Service - Centralized time operations across the application.

This module handles all time-related operations including:
- UTC time operations for database storage
- Timezone conversion and localization
- Datetime formatting for display
- Form expiration calculations
- User timezone detection and management
- Relative time descriptions

Single Responsibility: Handle all time operations, timezone conversions, and time formatting.

Design Notes:
- All database operations use UTC (timezone-aware or naive UTC)
- Display operations convert to user's local timezone
- MySQL DATETIME columns are naive (no timezone), so comparisons use naive UTC
- User timezone is detected from session, headers, or defaults to Brazil timezone
"""

# ============================================================================
# IMPORTS
# ============================================================================

from datetime import datetime, timezone, timedelta
from typing import Optional, Union
import logging

# Third-party imports
import pytz

# Flask imports
from flask import request, session

# ============================================================================
# LOGGING SETUP
# ============================================================================

logger = logging.getLogger(__name__)


# ============================================================================
# TIME SERVICE CLASS
# ============================================================================

class TimeService:
    """
    Service class for all time operations across the application.
    
    This service provides a centralized interface for time operations, ensuring
    consistent timezone handling, formatting, and calculations throughout the
    application. It handles the complexity of timezone conversions, database
    compatibility (MySQL naive datetimes), and user timezone detection.
    
    Responsibilities:
    - Provide UTC time for database storage
    - Convert between UTC and local timezones for display
    - Format datetimes consistently across the application
    - Calculate form expiration times
    - Detect and manage user timezone preferences
    - Generate relative time descriptions
    
    Design Principles:
    - Database operations: Use UTC (timezone-aware or naive)
    - Display operations: Convert to user's local timezone
    - MySQL compatibility: Normalize to naive UTC for database comparisons
    - User timezone: Detect from session, headers, or use default
    """
    
    # ========================================================================
    # SECTION 1: CONFIGURATION AND CONSTANTS
    # ========================================================================
    
    # Default timezone for the application (Brazil/São Paulo)
    DEFAULT_TIMEZONE = 'America/Sao_Paulo'
    
    # ========================================================================
    # SECTION 2: UTC TIME OPERATIONS
    # ========================================================================
    
    @staticmethod
    def get_current_utc() -> datetime:
        """
        Get current UTC time for database storage.
        
        Returns a timezone-aware UTC datetime object suitable for database
        storage. All timestamps stored in the database should use UTC to
        ensure consistency regardless of user timezone.
        
        Returns:
            datetime: Current UTC time (timezone-aware)
            
        Use Case:
            Used when creating timestamps for database records (e.g., created_at,
            updated_at). UTC ensures consistency and allows proper timezone
            conversion for display.
        """
        return datetime.now(timezone.utc)
    
    @staticmethod
    def to_naive_utc(dt: datetime) -> Optional[datetime]:
        """
        Convert timezone-aware datetime to naive UTC datetime for database queries.
        
        MySQL DATETIME columns don't support timezone info, so when comparing
        timezone-aware datetimes (from TimeService) with database values (naive),
        we need to normalize both to naive UTC. This method strips timezone info
        while preserving the UTC time value.
        
        Args:
            dt: Datetime object (timezone-aware or naive)
            
        Returns:
            Optional[datetime]: Naive datetime in UTC (timezone info stripped,
                               time preserved), or None if input is None
            
        Use Case:
            Used when comparing TimeService datetimes (timezone-aware) with
            database values (naive). Ensures both are in the same format for
            comparison operations.
            
        Note:
            Assumes naive datetimes are already in UTC. If input is timezone-aware,
            timezone info is stripped but the time value is preserved (not converted).
        """
        if dt is None:
            return None
        if dt.tzinfo is not None:
            # Strip timezone info (assumes already in UTC, not converting)
            return dt.replace(tzinfo=None)
        return dt
    
    # ========================================================================
    # SECTION 3: TIMEZONE CONVERSION
    # ========================================================================
    
    @staticmethod
    def get_current_local() -> datetime:
        """
        Get current local time in user's timezone for display.
        
        Returns the current time in the user's detected timezone. Used for
        display purposes and relative time calculations that need to consider
        the user's local time.
        
        Returns:
            datetime: Current time in user's timezone (timezone-aware)
            
        Use Case:
            Used when displaying current time to users or calculating relative
            time differences (e.g., "Today", "Yesterday") that should be based
            on user's local time, not UTC.
        """
        user_tz = TimeService._get_user_timezone()
        local_tz = pytz.timezone(user_tz)
        return datetime.now(local_tz)
    
    @staticmethod
    def utc_to_local(utc_dt: datetime, target_tz: Optional[str] = None) -> Optional[datetime]:
        """
        Convert UTC datetime to local timezone for display.
        
        Converts a UTC datetime to the user's local timezone (or specified
        timezone). Handles both timezone-aware and naive UTC datetimes. If
        input is naive, it's assumed to be UTC.
        
        Args:
            utc_dt: UTC datetime to convert (timezone-aware or naive)
            target_tz: Target timezone name (e.g., 'America/Sao_Paulo').
                      If None, uses user's detected timezone.
            
        Returns:
            Optional[datetime]: Datetime in target timezone (timezone-aware),
                              or None if input is None
                              
        Use Case:
            Used when displaying datetimes to users. All database timestamps
            are in UTC, so they must be converted to user's local timezone
            for display.
        """
        if utc_dt is None:
            return None
        
        if utc_dt.tzinfo is None:
            utc_dt = utc_dt.replace(tzinfo=timezone.utc)
        
        target_tz = target_tz or TimeService._get_user_timezone()
        local_tz = pytz.timezone(target_tz)
        return utc_dt.astimezone(local_tz)
    
    # ========================================================================
    # SECTION 4: DATETIME FORMATTING
    # ========================================================================
    
    @staticmethod
    def format_datetime(dt: datetime, format_type: str = 'datetime') -> str:
        """
        Format datetime consistently across the application.
        
        Provides standardized datetime formatting for display. All datetimes
        are converted to user's local timezone before formatting. Supports
        multiple format types for different display needs.
        
        Args:
            dt: Datetime to format (UTC, will be converted to local timezone)
            format_type: Format type to use:
                - 'date': Short date (dd/mm/yy)
                - 'date-full': Full date (dd/mm/yyyy)
                - 'time': Time only (HH:MM)
                - 'datetime': Short datetime (dd/mm/yy às HH:MM)
                - 'datetime-full': Full datetime (dd/mm/yyyy HH:MM)
                - Default: Short datetime format
                
        Returns:
            str: Formatted datetime string, or 'Data indisponível' if dt is None
            
        Use Case:
            Used throughout the application for consistent datetime display.
            Ensures all datetimes are shown in user's local timezone with
            consistent formatting.
            
        Note:
            Always converts to local timezone before formatting. Input datetime
            is assumed to be UTC (from database).
        """
        if dt is None:
            return 'Data indisponível'
        
        local_dt = TimeService.utc_to_local(dt)
        
        if format_type == 'date':
            return local_dt.strftime('%d/%m/%y')
        elif format_type == 'date-full':
            return local_dt.strftime('%d/%m/%Y')
        elif format_type == 'time':
            return local_dt.strftime('%H:%M')
        elif format_type == 'datetime':
            return local_dt.strftime('%d/%m/%y às %H:%M')
        elif format_type == 'datetime-full':
            return local_dt.strftime('%d/%m/%Y %H:%M')
        else:
            return local_dt.strftime('%d/%m/%y às %H:%M')
    
    # ========================================================================
    # SECTION 5: FORM EXPIRATION CHECKS
    # ========================================================================
    
    @staticmethod
    def is_form_expired(created_at: datetime, hours: int = 24) -> bool:
        """
        Check if a form has expired based on creation time.
        
        Determines if a form has passed its expiration time. Expiration is
        calculated from the form's creation time plus the specified number
        of hours. All comparisons are done in UTC for consistency.
        
        Args:
            created_at: Form creation timestamp (timezone-aware or naive UTC)
            hours: Number of hours until expiration (default: 24)
            
        Returns:
            bool: True if form has expired, True if created_at is None (fail-safe)
            
        Use Case:
            Used to check if form links are still valid before allowing access.
            Forms expire after a certain period (e.g., 24 hours, 7 days) to
            ensure data freshness and security.
            
        Note:
            If created_at is None, returns True (expired) as a fail-safe.
            Assumes naive datetimes are in UTC.
        """
        if created_at is None:
            return True
        
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        
        expiry_time = created_at + timedelta(hours=hours)
        return TimeService.get_current_utc() > expiry_time
    
    @staticmethod
    def get_time_until_expiry(created_at: datetime, hours: int = 24) -> Optional[timedelta]:
        """
        Get time remaining until form expires.
        
        Calculates the time difference between now and the form's expiration
        time. Returns a timedelta representing how much time is left before
        expiration, or timedelta(0) if already expired.
        
        Args:
            created_at: Form creation timestamp (timezone-aware or naive UTC)
            hours: Number of hours until expiration (default: 24)
            
        Returns:
            Optional[timedelta]: Time remaining until expiry, timedelta(0) if
                               already expired, or None if created_at is None
                               
        Use Case:
            Used to display countdown timers or expiration warnings to users.
            Shows how much time is left before a form link expires.
            
        Note:
            Returns timedelta(0) if form is already expired (not negative).
            Assumes naive datetimes are in UTC.
        """
        if created_at is None:
            return None
        
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        
        expiry_time = created_at + timedelta(hours=hours)
        now = TimeService.get_current_utc()
        
        if now >= expiry_time:
            return timedelta(0)
        
        return expiry_time - now
    
    # ========================================================================
    # SECTION 6: USER TIMEZONE MANAGEMENT
    # ========================================================================
    
    @staticmethod
    def _get_user_timezone() -> str:
        """
        Get user's timezone from session, headers, or use default.
        
        Detects the user's timezone through multiple fallback mechanisms:
        1. Session preference (explicitly set by user)
        2. Request header (X-Timezone with timezone name)
        3. Session offset (stored timezone offset in minutes)
        4. Request header offset (X-Timezone-Offset from browser)
        5. Default timezone (America/Sao_Paulo)
        
        Returns:
            str: Timezone name (e.g., 'America/Sao_Paulo', 'UTC')
            
        Priority Order:
            1. Session 'user_timezone' (explicit user preference)
            2. Request header 'X-Timezone' (timezone name from client)
            3. Session 'user_timezone_offset' (stored offset, converted to timezone)
            4. Request header 'X-Timezone-Offset' (browser offset, converted to timezone)
            5. DEFAULT_TIMEZONE (fallback)
            
        Note:
            Timezone offset conversion is approximate - maps common offsets to
            timezone names. For precise timezone detection, use timezone names
            instead of offsets.
        """
        try:
            if 'user_timezone' in session:
                return session['user_timezone']
        except Exception:
            pass
        
        try:
            if hasattr(request, 'headers'):
                tz_header = request.headers.get('X-Timezone')
                if tz_header and tz_header in pytz.all_timezones:
                    return tz_header
        except Exception:
            pass
        
        try:
            if 'user_timezone_offset' in session:
                offset_minutes = session['user_timezone_offset']
                # Approximate mapping of offsets to timezone names
                if offset_minutes == 0:
                    return 'UTC'
                elif offset_minutes == 180:  # UTC+3
                    return 'Europe/Moscow'
                elif offset_minutes == 120:  # UTC+2
                    return 'Europe/Berlin'
                elif offset_minutes == -180:  # UTC-3
                    return 'America/Sao_Paulo'
                elif offset_minutes == -300:  # UTC-5
                    return 'America/New_York'
                elif offset_minutes == -480:  # UTC-8
                    return 'America/Los_Angeles'
        except Exception:
            pass
        
        try:
            if hasattr(request, 'headers'):
                tz_offset = request.headers.get('X-Timezone-Offset')
                if tz_offset:
                    offset_minutes = int(tz_offset)
                    # Approximate mapping of offsets to timezone names
                    if offset_minutes == 0:
                        return 'UTC'
                    elif offset_minutes == 180:  # UTC+3
                        return 'Europe/Moscow'
                    elif offset_minutes == 120:  # UTC+2
                        return 'Europe/Berlin'
                    elif offset_minutes == -180:  # UTC-3
                        return 'America/Sao_Paulo'
                    elif offset_minutes == -300:  # UTC-5
                        return 'America/New_York'
                    elif offset_minutes == -480:  # UTC-8
                        return 'America/Los_Angeles'
        except Exception:
            pass
        
        return TimeService.DEFAULT_TIMEZONE
    
    @staticmethod
    def set_user_timezone(timezone_name: str) -> bool:
        """
        Set user's timezone preference in session.
        
        Stores the user's timezone preference in the session for future use.
        This allows users to explicitly set their timezone, which takes priority
        over automatic detection.
        
        Args:
            timezone_name: Timezone name (e.g., 'America/Sao_Paulo', 'UTC')
                          Must be a valid pytz timezone name.
            
        Returns:
            bool: True if timezone was set successfully, False otherwise
            
        Use Case:
            Called when user explicitly sets their timezone preference (e.g.,
            from user settings page). This preference will be used for all
            future timezone conversions.
            
        Note:
            Only accepts valid pytz timezone names. Invalid timezones are
            rejected and False is returned.
        """
        try:
            if timezone_name in pytz.all_timezones:
                session['user_timezone'] = timezone_name
                return True
        except Exception:
            pass
        return False
    
    # ========================================================================
    # SECTION 7: RELATIVE TIME DISPLAY
    # ========================================================================
    
    @staticmethod
    def get_relative_time(dt: datetime) -> str:
        """
        Get relative time description in Portuguese (Today, Yesterday, X days ago).
        
        Generates a human-readable relative time description based on the
        difference between the given datetime and the current time. All
        calculations are done in the user's local timezone to ensure accuracy.
        
        Args:
            dt: Datetime to describe (UTC, will be converted to local timezone)
            
        Returns:
            str: Relative time description:
                - 'Hoje' (Today) - if same day
                - 'Ontem' (Yesterday) - if 1 day ago
                - 'X dias atrás' (X days ago) - if X days ago
                - 'Amanhã' (Tomorrow) - if 1 day in future
                - 'Em X dias' (In X days) - if X days in future
                - 'Data indisponível' (Unavailable) - if dt is None
                
        Use Case:
            Used for displaying user-friendly relative timestamps (e.g., in
            activity feeds, notifications, form lists). Provides context
            without requiring users to calculate time differences.
            
        Note:
            All calculations use local timezone to ensure "Today" and "Yesterday"
            are accurate based on user's local date, not UTC date.
        """
        if dt is None:
            return 'Data indisponível'
        
        local_dt = TimeService.utc_to_local(dt)
        now = TimeService.get_current_local()
        days_diff = (now.date() - local_dt.date()).days
        
        if days_diff == 0:
            return 'Hoje'
        elif days_diff == 1:
            return 'Ontem'
        elif days_diff < 0:
            abs_days = abs(days_diff)
            if abs_days == 1:
                return 'Amanhã'
            else:
                return f'Em {abs_days} dias'
        else:
            return f'{days_diff} dias atrás'