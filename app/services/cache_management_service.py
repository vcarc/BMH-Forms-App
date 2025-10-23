"""
Cache Management Service - Handles all cache operations.
Single responsibility: Manage application caching and invalidation.
"""

import logging
from typing import Optional, Dict, Any
from flask import current_app
from app.extensions import cache

logger = logging.getLogger(__name__)

class CacheManagementService:
    """
    Service for handling all cache operations.
    
    This service encapsulates all business logic related to caching:
    - Invalidating patient-related caches
    - Invalidating user-related caches
    - Clearing all application caches
    - Managing cache keys and patterns
    
    Uses singleton pattern to ensure consistent cache management across the application.
    """
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        # Only initialize once
        if not hasattr(self, '_initialized'):
            self._initialized = True
    
    def _get_cache_prefix(self) -> str:
        """Get the current cache key prefix from app config."""
        try:
            return current_app.config.get('CACHE_KEY_PREFIX', 'bmh_cache:')
        except RuntimeError:
            # Fallback if no app context
            return 'bmh_cache:'
    
    def _delete_cache_pattern(self, pattern: str) -> None:
        """
        Delete cache keys matching a pattern.
        
        Args:
            pattern: Cache key pattern to match (without prefix)
        """
        try:
            prefix = self._get_cache_prefix()
            full_pattern = f'{prefix}{pattern}'
            cache.delete_many(full_pattern)
            logger.debug(f"Cache pattern deleted: {full_pattern}")
        except Exception as e:
            logger.error(f"Error deleting cache pattern {pattern}: {str(e)}")
    
    def delete_pattern(self, pattern: str) -> None:
        """
        Delete cache keys matching a pattern.
        Public method for external use.
        
        Args:
            pattern: Cache key pattern to match (without prefix)
        """
        self._delete_cache_pattern(pattern)
    
    def invalidate_patient_caches(self, professional_id: Optional[int] = None) -> None:
        """
        Invalidate patient-related caches.
        
        Args:
            professional_id: Optional professional ID to invalidate specific caches
        """
        try:
            # Clear patient-related cache patterns
            self._delete_cache_pattern('*get_cached_patients_data*')
            self._delete_cache_pattern('*patients*')
            self._delete_cache_pattern('*patient_data*')
            
            # Clear dashboard caches for this professional if specified
            if professional_id:
                self._delete_cache_pattern(f'*dashboard:{professional_id}*')
            
            logger.info(f"Patient caches invalidated for professional_id: {professional_id}")
        except Exception as e:
            logger.error(f"Error invalidating patient caches: {str(e)}")
    
    def invalidate_user_caches(self, user_id: Optional[int] = None) -> None:
        """
        Invalidate user-related caches.
        
        Args:
            user_id: Optional user ID to invalidate specific caches
        """
        try:
            # Clear user/member-related cache patterns
            self._delete_cache_pattern('*get_cached_members_data*')
            self._delete_cache_pattern('*get_cached_member_counts*')
            self._delete_cache_pattern('*members*')
            self._delete_cache_pattern('*member_data*')
            self._delete_cache_pattern('*user_data*')
            
            logger.info(f"User caches invalidated for user_id: {user_id}")
        except Exception as e:
            logger.error(f"Error invalidating user caches: {str(e)}")
    
    def invalidate_all_related_caches(self, professional_id: Optional[int] = None, user_id: Optional[int] = None) -> None:
        """
        Invalidate all caches related to a professional or user.
        
        Args:
            professional_id: Optional professional ID
            user_id: Optional user ID
        """
        try:
            self.invalidate_patient_caches(professional_id)
            self.invalidate_user_caches(user_id)
            
            # Clear any other related caches
            if professional_id:
                self._delete_cache_pattern(f'*professional:{professional_id}*')
            if user_id:
                self._delete_cache_pattern(f'*user:{user_id}*')
            
            logger.info(f"All related caches invalidated for professional_id: {professional_id}, user_id: {user_id}")
        except Exception as e:
            logger.error(f"Error invalidating all related caches: {str(e)}")
    
    def clear_all_caches(self) -> None:
        """Clear all application caches."""
        try:
            cache.clear()
            logger.info("All application caches cleared")
        except Exception as e:
            logger.error(f"Error clearing all caches: {str(e)}")
    
    def invalidate_form_caches(self, form_name: Optional[str] = None) -> None:
        """
        Invalidate form-related caches.
        
        Args:
            form_name: Optional form name to invalidate specific caches
        """
        try:
            # Clear form-related cache patterns
            self._delete_cache_pattern('*form*')
            self._delete_cache_pattern('*form_result*')
            self._delete_cache_pattern('*form_data*')
            
            if form_name:
                self._delete_cache_pattern(f'*{form_name}*')
            
            logger.info(f"Form caches invalidated for form_name: {form_name}")
        except Exception as e:
            logger.error(f"Error invalidating form caches: {str(e)}")
    
    def invalidate_dashboard_caches(self, professional_id: Optional[int] = None) -> None:
        """
        Invalidate dashboard-related caches.
        
        Args:
            professional_id: Optional professional ID to invalidate specific dashboard caches
        """
        try:
            if professional_id:
                self._delete_cache_pattern(f'*dashboard:{professional_id}*')
            else:
                self._delete_cache_pattern('*dashboard*')
            
            logger.info(f"Dashboard caches invalidated for professional_id: {professional_id}")
        except Exception as e:
            logger.error(f"Error invalidating dashboard caches: {str(e)}")
    
    def get_cache_stats(self) -> Dict[str, Any]:
        """
        Get cache performance and usage statistics.
        
        Returns:
            Dictionary with cache statistics
        """
        try:
            if hasattr(cache, 'cache') and hasattr(cache.cache, '_write_client'):
                redis_client = cache.cache._write_client
                info = redis_client.info()
                
                return {
                    'memory_used_mb': round(info.get('used_memory', 0) / 1024 / 1024, 2),
                    'memory_peak_mb': round(info.get('used_memory_peak', 0) / 1024 / 1024, 2),
                    'keys_count': info.get('db0', {}).get('keys', 0),
                    'uptime_hours': round(info.get('uptime_in_seconds', 0) / 3600, 2),
                    'cache_prefix': self._get_cache_prefix(),
                    'cache_type': current_app.config.get('CACHE_TYPE', 'Unknown')
                }
            else:
                return {
                    'cache_type': current_app.config.get('CACHE_TYPE', 'Unknown'),
                    'cache_prefix': self._get_cache_prefix(),
                    'error': 'Cache client not available for stats'
                }
        except Exception as e:
            logger.error(f"Error getting cache stats: {str(e)}")
            return {'error': str(e)}
    
    def warm_cache(self) -> None:
        """
        Warm up frequently accessed caches.
        Should be called after deployment or cache clearing.
        """
        try:
            logger.info("Starting cache warming...")
            
            # Import here to avoid circular imports
            from app.blueprints.admin.routes import get_cached_patients_data, get_cached_members_data, get_cached_member_counts
            
            # Warm up critical caches
            get_cached_patients_data()
            get_cached_members_data("", "all")
            get_cached_member_counts()
            
            logger.info("Cache warming completed successfully")
        except Exception as e:
            logger.error(f"Error during cache warming: {str(e)}")



