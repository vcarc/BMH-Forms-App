"""
Centralized Time Service - Handles all time operations across the application
"""
from datetime import datetime, timezone, timedelta
from typing import Optional, Union
import pytz
from flask import request, session
import logging

logger = logging.getLogger(__name__)

class TimeService:
    """
    Single service for all time operations across the application.
    Handles timezone conversion, formatting, and time calculations.
    """
    
    # Default timezone for the application (Brazil)
    DEFAULT_TIMEZONE = 'America/Sao_Paulo'
    
    @staticmethod
    def get_current_utc() -> datetime:
        """Get current UTC time for database storage"""
        return datetime.now(timezone.utc)
    
    @staticmethod
    def get_current_local() -> datetime:
        """Get current local time for display"""
        user_tz = TimeService._get_user_timezone()
        local_tz = pytz.timezone(user_tz)
        return datetime.now(local_tz)
    
    @staticmethod
    def utc_to_local(utc_dt: datetime, target_tz: Optional[str] = None) -> datetime:
        """Convert UTC datetime to local timezone for display"""
        if utc_dt is None:
            return None
        
        if utc_dt.tzinfo is None:
            utc_dt = utc_dt.replace(tzinfo=timezone.utc)
        
        target_tz = target_tz or TimeService._get_user_timezone()
        local_tz = pytz.timezone(target_tz)
        return utc_dt.astimezone(local_tz)
    
    @staticmethod
    def format_datetime(dt: datetime, format_type: str = 'datetime') -> str:
        """Format datetime consistently across the application"""
        if dt is None:
            return 'Data indisponível'
        
        # Convert to local time for display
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
    
    @staticmethod
    def is_form_expired(created_at: datetime, hours: int = 24) -> bool:
        """Check if a form has expired based on creation time"""
        if created_at is None:
            return True
        
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        
        expiry_time = created_at + timedelta(hours=hours)
        return TimeService.get_current_utc() > expiry_time
    
    @staticmethod
    def get_time_until_expiry(created_at: datetime, hours: int = 24) -> Optional[timedelta]:
        """Get time remaining until form expires"""
        if created_at is None:
            return None
        
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        
        expiry_time = created_at + timedelta(hours=hours)
        now = TimeService.get_current_utc()
        
        if now >= expiry_time:
            return timedelta(0)
        
        return expiry_time - now
    
    @staticmethod
    def _get_user_timezone() -> str:
        """Get user's timezone from session or use default"""
        try:
            # Try to get from session first
            if 'user_timezone' in session:
                return session['user_timezone']
            
            # Try to get from request headers
            if hasattr(request, 'headers'):
                tz_header = request.headers.get('X-Timezone')
                if tz_header and tz_header in pytz.all_timezones:
                    return tz_header
        except:
            pass
        
        # Try to detect from stored timezone offset
        try:
            if 'user_timezone_offset' in session:
                offset_minutes = session['user_timezone_offset']
                # Convert offset to timezone name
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
        except:
            pass
        
        # Try to detect from browser timezone offset in headers
        try:
            if hasattr(request, 'headers'):
                # Get timezone offset from client
                tz_offset = request.headers.get('X-Timezone-Offset')
                if tz_offset:
                    offset_minutes = int(tz_offset)
                    # Convert offset to timezone name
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
        except:
            pass
        
        # Fall back to default timezone
        return TimeService.DEFAULT_TIMEZONE
    
    @staticmethod
    def set_user_timezone(timezone_name: str) -> bool:
        """Set user's timezone preference"""
        try:
            if timezone_name in pytz.all_timezones:
                session['user_timezone'] = timezone_name
                return True
        except:
            pass
        return False
    
    @staticmethod
    def get_relative_time(dt: datetime) -> str:
        """Get relative time description (Today, Yesterday, X days ago)"""
        if dt is None:
            return 'Data indisponível'
        
        # Convert to local time for proper comparison
        local_dt = TimeService.utc_to_local(dt)
        now = TimeService.get_current_local()
        
        days_diff = (now.date() - local_dt.date()).days
        
        if days_diff == 0:
            return 'Hoje'
        elif days_diff == 1:
            return 'Ontem'
        elif days_diff < 0:
            # Future date
            abs_days = abs(days_diff)
            if abs_days == 1:
                return 'Amanhã'
            else:
                return f'Em {abs_days} dias'
        else:
            return f'{days_diff} dias atrás'