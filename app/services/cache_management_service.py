"""
Simplified Cache Management Service - Direct key deletion only.
No pattern matching, no cache warming, optimized for small app.

Cache Strategy:
- Static data: Long TTL (1 day), never invalidate
  * Form questions (never change)
  * Completed form results (immutable once completed)
  * Form result summaries (immutable once completed)
  * Generated PDFs (immutable once generated)
- Member data: Short TTL (3 min), invalidate on member changes
  * Member lists (invalidated on add/edit/delete)
  * Member counts (invalidated on add/edit/delete)
- Dashboard: NO CACHING - Always fetch fresh data for accuracy
  * Patient lists (not cached)
  * Form status (not cached)
  * Dashboard statistics (not cached)
"""

import logging
from typing import Optional, Dict, Any, List
from datetime import datetime
from flask import current_app
from app.extensions import cache

logger = logging.getLogger(__name__)

class CacheTTL:
    """Cache TTL constants to avoid magic numbers."""
    STATIC_DATA = 86400      # 1 day - for form questions, completed results, PDFs
    MEMBERS = 180            # 3 minutes - for member lists and counts

class UnsupportedCacheTarget(ValueError):
    """A component or page that cache clearing does not know."""


class CacheManagementService:
    """
    Simplified cache management for small app.
    
    Key principles:
    - Direct key deletion only (no pattern matching)
    - Cache what's expensive to compute and changes rarely
    - Use TTLs as safety net
    - Keep cache keys predictable and limited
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
    
    # ============================================================================
    # STATIC DATA CACHING (Never changes)
    # ============================================================================
    
    def get_form_questions(self, form_name: str) -> List[str]:
        """Get cached form questions (1 day TTL - never changes)."""
        cache_key = f"form:questions:{form_name}"
        cached_questions = cache.get(cache_key)
        if cached_questions:
            logger.debug(f"Cache hit: form questions for {form_name}")
            return cached_questions
        
        # Load questions from module
        questions = self._load_questions_from_module(form_name)
        
        # Cache for 1 day (static data - never changes)
        cache.set(cache_key, questions, timeout=CacheTTL.STATIC_DATA)
        logger.debug(f"Cached form questions for {form_name}")
        
        return questions
    
    def _load_questions_from_module(self, form_name: str) -> List[str]:
        """Load questions from the appropriate form module."""
        try:
            if form_name == 'form1':
                from app.blueprints.forms.form1.questions import QUESTIONS
                return QUESTIONS
            elif form_name == 'form2':
                from app.blueprints.forms.form2.questions import QUESTIONS
                return QUESTIONS
            elif form_name == 'form3':
                from app.blueprints.forms.form3.questions import QUESTIONS
                return QUESTIONS
            elif form_name == 'form4':
                from app.blueprints.forms.form4.questions import QUESTIONS
                return QUESTIONS
            else:
                logger.error(f"Unknown form name: {form_name}")
                return []
        except ImportError as e:
            logger.error(f"Error importing questions for {form_name}: {str(e)}")
            return []
    
    # ============================================================================
    # COMPLETED RESULTS CACHING (Never changes once completed)
    # ============================================================================
    
    def get_completed_form_result(self, result_id: int) -> Optional[Dict[str, Any]]:
        """Get cached completed form result (1 day TTL - never changes)."""
        cache_key = f"result:{result_id}"
        cached_result = cache.get(cache_key)
        if cached_result:
            logger.debug(f"Cache hit: completed result {result_id}")
            return cached_result
        
        # Load result from database
        from app.models import FormResult
        result = FormResult.query.get(result_id)
        
        if not result or result.submission_status != 'completed':
            return None
        
        # Convert to dictionary format
        result_data = {
            'id': result.id,
            'short_id': result.short_id,
            'user_identifier': result.user_identifier,
            'form_name': result.form_name,
            'professional_id': result.professional_id,
            'created_at': result.created_at,
            'form_data': result.get_form_answers(),
            'result_data': result.get_result_summary(),
            'submission_status': result.submission_status
        }
        
        # Cache for 1 day (completed results are immutable)
        cache.set(cache_key, result_data, timeout=CacheTTL.STATIC_DATA)
        logger.debug(f"Cached completed result {result_id}")
        
        return result_data
    
    def get_form_result_summary(self, result_id: int) -> Optional[Dict[str, Any]]:
        """Get cached form result summary (1 day TTL - never changes)."""
        cache_key = f"result:summary:{result_id}"
        cached_summary = cache.get(cache_key)
        if cached_summary:
            logger.debug(f"Cache hit: result summary {result_id}")
            return cached_summary
        
        # Load result from database
        from app.models import FormResult
        result = FormResult.query.get(result_id)
        
        if not result or result.submission_status != 'completed':
            return None
        
        # Get the result summary
        summary = result.get_result_summary()
        
        # Cache for 1 day (completed results are immutable)
        cache.set(cache_key, summary, timeout=CacheTTL.STATIC_DATA)
        logger.debug(f"Cached result summary {result_id}")
        
        return summary
    
    # ============================================================================
    # PDF CACHING (Never changes once generated)
    # ============================================================================
    
    def get_cached_pdf(self, short_id: str) -> Optional[bytes]:
        """Get cached PDF content (1 day TTL - never changes)."""
        cache_key = f"pdf:{short_id}"
        cached_pdf = cache.get(cache_key)
        if cached_pdf:
            logger.debug(f"Cache hit: PDF for {short_id}")
            return cached_pdf
        return None
    
    def cache_pdf(self, short_id: str, pdf_content: bytes) -> None:
        """Cache PDF content (1 day TTL - never changes)."""
        cache_key = f"pdf:{short_id}"
        cache.set(cache_key, pdf_content, timeout=CacheTTL.STATIC_DATA)
        logger.debug(f"Cached PDF for {short_id}")
    
    def clear_pdf_caches(self) -> None:
        """Clear all cached PDFs by pattern matching."""
        try:
            # Get cache prefix from config
            cache_prefix = current_app.config.get('CACHE_KEY_PREFIX', 'bmh_cache:')
            pdf_pattern = f"{cache_prefix}pdf:*"
            
            # Access Redis client directly for pattern deletion
            if hasattr(cache, 'cache') and hasattr(cache.cache, '_write_client'):
                redis_client = cache.cache._write_client
                
                # Use SCAN to find all PDF keys (safer than KEYS for production)
                deleted_count = 0
                cursor = 0
                while True:
                    cursor, keys = redis_client.scan(cursor, match=pdf_pattern, count=100)
                    if keys:
                        # Delete keys in batches
                        redis_client.delete(*keys)
                        deleted_count += len(keys)
                    if cursor == 0:
                        break
                
                logger.info(f"Cleared {deleted_count} PDF cache entries")
            else:
                # Fallback: clear all caches if Redis client not available
                logger.warning("Redis client not available, clearing all caches as fallback")
                cache.clear()
                
        except Exception as e:
            logger.error(f"Error clearing PDF caches: {str(e)}")
            raise
    
    # ============================================================================
    # MEMBER CACHING (Admin data)
    # ============================================================================
    
    def get_members_data(self, search_query: Optional[str] = None, member_type: str = 'all') -> Optional[Dict]:
        """Get cached member data (3 min TTL)."""
        cache_key = f"members:list:{member_type}:{search_query or 'all'}"
        cached_data = cache.get(cache_key)
        if cached_data:
            logger.debug(f"Cache hit: members data for {member_type}")
            return cached_data
        return None
    
    def cache_members_data(self, search_query: Optional[str] = None, member_type: str = 'all', data: Dict = None) -> None:
        """Cache member data (3 min TTL)."""
        cache_key = f"members:list:{member_type}:{search_query or 'all'}"
        cache.set(cache_key, data, timeout=CacheTTL.MEMBERS)
        logger.debug(f"Cached members data for {member_type}")
    
    def get_member_counts(self) -> Optional[tuple]:
        """Get cached member counts (3 min TTL)."""
        cache_key = "members:count"
        cached_counts = cache.get(cache_key)
        if cached_counts:
            logger.debug("Cache hit: member counts")
            return cached_counts
        return None
    
    def cache_member_counts(self, counts: tuple) -> None:
        """Cache member counts (3 min TTL)."""
        cache_key = "members:count"
        cache.set(cache_key, counts, timeout=CacheTTL.MEMBERS)
        logger.debug("Cached member counts")
    
    def invalidate_member_caches(self) -> None:
        """Invalidate all member-related caches (direct deletion)."""
        # Delete member list caches (multiple search combinations)
        cache.delete("members:list:all:all")
        cache.delete("members:list:cvs:all")
        cache.delete("members:list:registered:all")
        cache.delete("members:count")
        logger.info("Invalidated member caches (4 keys)")
    
    # ============================================================================
    # ADMIN OPERATIONS
    # ============================================================================
    
    def clear_all_caches(self) -> None:
        """Clear all application caches (admin only)."""
        cache.clear()
        logger.info("All application caches cleared")
    
    def _get_all_professional_ids(self) -> List[int]:
        """Get all professional IDs for targeted cache invalidation."""
        try:
            from app.models import User
            from app.extensions import db
            professional_ids = db.session.query(User.id).filter(User.is_admin == False).all()
            return [pid[0] for pid in professional_ids]
        except Exception as e:
            logger.error(f"Error getting professional IDs: {str(e)}")
            return []
    
    # ============================================================================
    # URL-BASED CACHE CLEARING (for cache manager page compatibility)
    # ============================================================================
    
    def clear_url_caches(self, url_path: str) -> None:
        """
        Clear caches for a specific URL/page.
        Maps URLs to specific cache keys in our optimized strategy.
        
        Args:
            url_path: The URL path to clear caches for (e.g., '/dashboard', '/admin/database-manager')
        """
        try:
            if url_path == '/dashboard':
                # Dashboard uses no caching - no action needed
                logger.info("Dashboard uses no caching - no clearing needed")
                
            elif url_path == '/admin/database-manager':
                # Clear member-related caches and Base de Dados de Pacientes (patient counts)
                self.invalidate_member_caches()
                cache.delete("get_cached_patients_data")
                
            elif url_path.startswith('/form'):
                # Clear form-related caches (questions and metadata are static, so no need to clear)
                logger.info(f"Form caches are static - no clearing needed for {url_path}")
                
            elif url_path == '/resultados':
                # Clear completed result caches (these are immutable, so no need to clear)
                logger.info("Result caches are immutable - no clearing needed")
                
            elif url_path == '/avaliacoes':
                # Clear form management caches (no specific caching in our strategy)
                logger.info("Form management has no specific caching - no clearing needed")
                
            else:
                # Unknown URL: refuse; emptying every cache is only done by the explicit clear-all action
                raise UnsupportedCacheTarget(f"Unsupported URL path: {url_path!r}")
                
            logger.info(f"Cleared URL caches for: {url_path}")
            
        except UnsupportedCacheTarget:
            raise
        except Exception as e:
            logger.error(f"Error clearing URL caches for {url_path}: {str(e)}")
            raise
    
    def clear_component_caches(self, component: str, professional_id: Optional[int] = None) -> None:
        """
        Clear caches for a specific data component.
        Maps components to specific cache keys in our optimized strategy.
        
        Args:
            component: The component to clear (e.g., 'members', 'patients', 'form_results')
            professional_id: Optional professional ID for targeted clearing
        """
        try:
            if component == 'members':
                self.invalidate_member_caches()
                
            elif component == 'patients':
                # Admin "Base de Dados de Pacientes" uses get_cached_patients_data
                cache.delete("get_cached_patients_data")
                logger.info("Cleared patients data cache (get_cached_patients_data)")
                
            elif component == 'form_questions':
                # Form questions are static - no clearing needed
                logger.info("Form questions are static - no clearing needed")
                
            elif component == 'form_status':
                # Form status is not cached (dashboard uses no caching)
                logger.info("Form status is not cached - no clearing needed")
                
            elif component == 'completed_results':
                # Completed results are immutable - no clearing needed
                logger.info("Completed results are immutable - no clearing needed")
                
            elif component == 'generated_pdfs':
                # Clear all cached PDFs
                self.clear_pdf_caches()
                
            elif component == 'dashboard_stats':
                # Dashboard uses no caching - no action needed
                logger.info("Dashboard uses no caching - no clearing needed")
                    
            elif component == 'auth_sessions':
                # Auth sessions are not cached in our strategy - no action needed
                logger.info("Auth sessions are not cached in optimized strategy - no clearing needed")
                
            else:
                # Unknown component: refuse; emptying every cache is only done by the explicit clear-all action
                raise UnsupportedCacheTarget(f"Unsupported component: {component!r}")
                
            logger.info(f"Cleared component caches for: {component}")
            
        except UnsupportedCacheTarget:
            raise
        except Exception as e:
            logger.error(f"Error clearing component caches for {component}: {str(e)}")
            raise
    
    def get_cache_stats(self) -> Dict[str, Any]:
        """Get cache performance and usage statistics."""
        try:
            if hasattr(cache, 'cache') and hasattr(cache.cache, '_write_client'):
                redis_client = cache.cache._write_client
                info = redis_client.info()
                
                return {
                    'memory_used_mb': round(info.get('used_memory', 0) / 1024 / 1024, 2),
                    'memory_peak_mb': round(info.get('used_memory_peak', 0) / 1024 / 1024, 2),
                    'keys_count': info.get('db0', {}).get('keys', 0),
                    'uptime_hours': round(info.get('uptime_in_seconds', 0) / 3600, 2),
                    'cache_prefix': current_app.config.get('CACHE_KEY_PREFIX', 'bmh_cache:'),
                    'cache_type': current_app.config.get('CACHE_TYPE', 'Unknown')
                }
            else:
                return {
                    'cache_type': current_app.config.get('CACHE_TYPE', 'Unknown'),
                    'cache_prefix': current_app.config.get('CACHE_KEY_PREFIX', 'bmh_cache:'),
                    'error': 'Estatísticas de cache indisponíveis.'
                }
        except Exception as e:
            logger.error(f"Error getting cache stats: {str(e)}")
            return {'error': 'Não foi possível obter as estatísticas do cache.'}
