"""
Cache Management Service - Handles all cache operations.
Single responsibility: Manage application caching and invalidation.
"""

import logging
from typing import Optional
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
    """
    
    def invalidate_patient_caches(self, professional_id: Optional[int] = None) -> None:
        """
        Invalidate patient-related caches.
        
        Args:
            professional_id: Optional professional ID to invalidate specific caches
        """
        try:
            # Clear the main patients data cache
            from app.blueprints.admin.routes import get_cached_patients_data
            cache.delete_memoized(get_cached_patients_data)
            
            # Clear cache keys with patterns
            cache.delete_many('bmh_cache:get_cached_patients_data*')
            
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
            # Clear member-related caches
            from app.blueprints.admin.routes import get_cached_members_data, get_cached_member_counts
            cache.delete_memoized(get_cached_members_data)
            cache.delete_memoized(get_cached_member_counts)
            
            # Clear cache keys with patterns
            cache.delete_many('bmh_cache:get_cached_members_data*')
            cache.delete_many('bmh_cache:get_cached_member_counts*')
            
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
            # Clear any form-related caches
            cache.delete_many('bmh_cache:form*')
            
            logger.info(f"Form caches invalidated for form_name: {form_name}")
        except Exception as e:
            logger.error(f"Error invalidating form caches: {str(e)}")



