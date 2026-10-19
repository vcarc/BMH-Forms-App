"""
Greeting Service - Centralized time-based greeting logic.
Single responsibility: Provide consistent greeting text and icons based on time of day.

This service eliminates the flickering issue by providing correct greetings
on the server-side, following DRY principles and proper separation of concerns.
"""

import logging
from datetime import datetime
from typing import Dict, Any
from flask import current_app
from app.extensions import cache

logger = logging.getLogger(__name__)

class GreetingService:
    """
    Service for handling time-based greetings and icons.
    
    This service provides:
    - Time-appropriate greeting text (Bom dia, Boa tarde, Boa noite)
    - Corresponding icon selection
    - Cached results for performance
    - Consistent behavior across the application
    """
    
    # Time periods configuration
    TIME_PERIODS = {
        'morning': {
            'start_hour': 6,
            'end_hour': 12,
            'greeting': 'Bom dia',
            'icon': 'sun-icon.png',
            'icon_alt': 'Sun Icon'
        },
        'afternoon': {
            'start_hour': 12,
            'end_hour': 18,
            'greeting': 'Boa tarde',
            'icon': 'sun-clouds-icon.png',
            'icon_alt': 'Sun with Clouds Icon'
        },
        'night': {
            'start_hour': 18,
            'end_hour': 6,
            'greeting': 'Boa noite',
            'icon': 'moon-icon.png',
            'icon_alt': 'Moon Icon'
        }
    }
    
    @staticmethod
    def get_current_time_period() -> str:
        """
        Determine current time period based on hour.
        
        Returns:
            str: Current time period ('morning', 'afternoon', 'night')
        """
        current_hour = datetime.now().hour
        
        if current_hour >= 18 or current_hour < 6:
            return 'night'
        elif current_hour >= 12:
            return 'afternoon'
        else:
            return 'morning'
    
    @staticmethod
    def get_time_based_greeting() -> str:
        """
        Get the appropriate greeting for current time.
        
        Returns:
            str: Time-appropriate greeting text
        """
        period = GreetingService.get_current_time_period()
        return GreetingService.TIME_PERIODS[period]['greeting']
    
    @staticmethod
    def get_time_based_icon() -> Dict[str, str]:
        """
        Get the appropriate icon for current time.
        
        Returns:
            Dict[str, str]: Icon information with src and alt
        """
        period = GreetingService.get_current_time_period()
        icon_info = GreetingService.TIME_PERIODS[period]
        
        # Use Flask's url_for for proper URL generation
        try:
            from flask import url_for
            icon_src = url_for('static', filename=f'images/greetings/{icon_info["icon"]}')
        except Exception:
            # Fallback if url_for is not available
            icon_src = f"/static/images/greetings/{icon_info['icon']}"
        
        return {
            'src': icon_src,
            'alt': icon_info['icon_alt']
        }
    
    @staticmethod
    def format_first_name(full_name: str) -> str:
        """
        Format full name to get properly capitalized first name.
        
        Args:
            full_name: User's full name
            
        Returns:
            str: Formatted first name or "Usuário" if empty
        """
        if not full_name:
            return "Usuário"
        
        name_parts = full_name.split()
        if not name_parts:
            return "Usuário"
        first_name = name_parts[0]
            
        return first_name[0].upper() + first_name[1:].lower()
    
    @staticmethod
    def get_cached_greeting(user_name: str) -> str:
        """
        Get cached full greeting with user name.
        
        Args:
            user_name: User's full name
            
        Returns:
            str: Complete greeting with time-appropriate text and user name
        """
        try:
            # Try to use cache if available
            from flask import has_app_context
            if has_app_context():
                return GreetingService._get_cached_greeting_impl(user_name)
        except Exception:
            pass
        
        # Fallback to direct calculation
        greeting = GreetingService.get_time_based_greeting()
        first_name = GreetingService.format_first_name(user_name)
        return f"{greeting}, {first_name}!"
    
    @staticmethod
    @cache.memoize(timeout=3600)  # Cache for 1 hour
    def _get_cached_greeting_impl(user_name: str) -> str:
        """Internal cached implementation."""
        greeting = GreetingService.get_time_based_greeting()
        first_name = GreetingService.format_first_name(user_name)
        return f"{greeting}, {first_name}!"
    
    @staticmethod
    def get_cached_icon() -> Dict[str, str]:
        """
        Get cached icon information for current time period.
        
        Returns:
            Dict[str, str]: Cached icon information
        """
        try:
            # Try to use cache if available
            from flask import has_app_context
            if has_app_context():
                return GreetingService._get_cached_icon_impl()
        except Exception:
            pass
        
        # Fallback to direct calculation
        return GreetingService.get_time_based_icon()
    
    @staticmethod
    @cache.memoize(timeout=3600)  # Cache for 1 hour
    def _get_cached_icon_impl() -> Dict[str, str]:
        """Internal cached implementation."""
        return GreetingService.get_time_based_icon()
    
    @staticmethod
    def get_greeting_data(user_name: str) -> Dict[str, Any]:
        """
        Get complete greeting data including text and icon.
        
        Args:
            user_name: User's full name
            
        Returns:
            Dict[str, Any]: Complete greeting data
        """
        return {
            'greeting_text': GreetingService.get_cached_greeting(user_name),
            'icon': GreetingService.get_cached_icon(),
            'time_period': GreetingService.get_current_time_period()
        }
    
    @staticmethod
    def invalidate_greeting_cache() -> None:
        """
        Invalidate greeting-related cache entries.
        Call this when time period changes or cache needs refresh.
        """
        try:
            # Clear cached greeting and icon
            cache.delete_memoized(GreetingService._get_cached_greeting_impl)
            cache.delete_memoized(GreetingService._get_cached_icon_impl)
            logger.info("Greeting cache invalidated successfully")
        except Exception as e:
            logger.error(f"Error invalidating greeting cache: {e}")
