"""
Unit tests for CacheManagementService.
Tests cache operations for the simplified API: form questions, results, members, PDFs, clear operations.
"""

import pytest
from unittest.mock import patch, MagicMock
from app.services.cache_management_service import CacheManagementService, CacheTTL
from app.extensions import cache


class TestCacheManagementService:
    """Test cases for CacheManagementService."""

    def setup_method(self):
        """Set up test fixtures."""
        CacheManagementService._instance = None
        self.service = CacheManagementService()

    def test_singleton_pattern(self):
        """Test that CacheManagementService follows singleton pattern."""
        service1 = CacheManagementService()
        service2 = CacheManagementService()
        assert service1 is service2
        assert service1 is self.service

    def test_initialization_flag(self):
        """Test that initialization flag is set correctly."""
        CacheManagementService._instance = None
        service = CacheManagementService()
        assert hasattr(service, '_initialized')
        assert service._initialized is True

    # ---------------------------------------------------------------------------
    # Form questions
    # ---------------------------------------------------------------------------

    @patch('app.services.cache_management_service.cache')
    def test_get_form_questions_cache_miss_loads_from_module(self, mock_cache, app_context):
        """get_form_questions loads from module when not cached and caches result."""
        mock_cache.get.return_value = None
        with patch.object(self.service, '_load_questions_from_module', return_value=['Q1', 'Q2']) as load:
            result = self.service.get_form_questions('form1')
            assert result == ['Q1', 'Q2']
            load.assert_called_once_with('form1')
            mock_cache.set.assert_called_once()
            args, kwargs = mock_cache.set.call_args
            assert args[0] == 'form:questions:form1'
            assert args[1] == ['Q1', 'Q2']
            assert kwargs.get('timeout') == CacheTTL.STATIC_DATA

    @patch('app.services.cache_management_service.cache')
    def test_get_form_questions_cache_hit(self, mock_cache, app_context):
        """get_form_questions returns cached list on hit."""
        mock_cache.get.return_value = ['Cached Q1', 'Cached Q2']
        result = self.service.get_form_questions('form1')
        assert result == ['Cached Q1', 'Cached Q2']
        mock_cache.set.assert_not_called()

    # ---------------------------------------------------------------------------
    # Member caching
    # ---------------------------------------------------------------------------

    @patch('app.services.cache_management_service.cache')
    def test_get_members_data_returns_none_when_miss(self, mock_cache):
        """get_members_data returns None when not cached."""
        mock_cache.get.return_value = None
        assert self.service.get_members_data() is None
        assert self.service.get_members_data(search_query='x', member_type='cvs') is None

    # ---------------------------------------------------------------------------
    # Completed result caching
    # ---------------------------------------------------------------------------

    @patch('app.services.cache_management_service.cache')
    def test_get_completed_form_result_cache_miss_no_result(self, mock_cache, app_context):
        """get_completed_form_result returns None when result_id not in DB or not completed."""
        mock_cache.get.return_value = None
        assert self.service.get_completed_form_result(99999) is None

    @patch('app.services.cache_management_service.cache')
    def test_get_completed_form_result_cache_miss_loads_and_caches(self, mock_cache, app_context, confirmed_user, sample_form_result):
        """get_completed_form_result loads from DB on cache miss and caches result."""
        mock_cache.get.return_value = None
        result = self.service.get_completed_form_result(sample_form_result.id)
        assert result is not None
        assert result.get('form_name') == 'form1'
        assert result.get('short_id') == sample_form_result.short_id
        assert result.get('submission_status') == 'completed'
        mock_cache.set.assert_called_once()
        args = mock_cache.set.call_args[0]
        assert args[0] == f"result:{sample_form_result.id}"
        assert args[1].get('form_name') == 'form1'

    @patch('app.services.cache_management_service.cache')
    def test_get_form_result_summary_cache_miss_returns_none_for_pending(self, mock_cache, app_context, confirmed_user):
        """get_form_result_summary returns None for non-completed result."""
        from app.models import FormResult
        mock_cache.get.return_value = None
        fr = FormResult(
            form_name="form1",
            user_identifier="u@x-com.example.test",
            professional_id=str(confirmed_user.id),
            submission_status="pending",
        )
        from app.extensions import db
        db.session.add(fr)
        db.session.commit()
        assert self.service.get_form_result_summary(fr.id) is None

    @patch('app.services.cache_management_service.cache')
    def test_get_form_result_summary_cache_miss_loads_and_caches(self, mock_cache, app_context, sample_form_result):
        """get_form_result_summary loads from DB on cache miss and caches."""
        mock_cache.get.return_value = None
        summary = self.service.get_form_result_summary(sample_form_result.id)
        assert summary is not None
        mock_cache.set.assert_called_once()
        args = mock_cache.set.call_args[0]
        assert args[0] == f"result:summary:{sample_form_result.id}"

    @patch('app.services.cache_management_service.cache')
    def test_cache_members_data_and_get(self, mock_cache):
        """cache_members_data stores and get_members_data retrieves."""
        data = {'all_members': [], 'cvs_members_list': []}
        self.service.cache_members_data(data=data)
        mock_cache.set.assert_called_once()
        args, kwargs = mock_cache.set.call_args
        assert args[0] == 'members:list:all:all'
        assert args[1] == data
        assert kwargs.get('timeout') == CacheTTL.MEMBERS

        mock_cache.get.return_value = data
        assert self.service.get_members_data() == data

    @patch('app.services.cache_management_service.cache')
    def test_get_member_counts_and_cache_member_counts(self, mock_cache):
        """get_member_counts returns cached tuple; cache_member_counts stores it."""
        mock_cache.get.return_value = None
        assert self.service.get_member_counts() is None

        counts = (10, 5, 3)
        self.service.cache_member_counts(counts)
        mock_cache.set.assert_called_once()
        args, kwargs = mock_cache.set.call_args
        assert args[0] == 'members:count' and args[1] == counts
        assert kwargs.get('timeout') == CacheTTL.MEMBERS

        mock_cache.get.return_value = counts
        assert self.service.get_member_counts() == counts

    @patch('app.services.cache_management_service.cache')
    def test_invalidate_member_caches_deletes_keys(self, mock_cache):
        """invalidate_member_caches deletes the four member keys."""
        self.service.invalidate_member_caches()
        assert mock_cache.delete.call_count == 4
        deleted_keys = [call[0][0] for call in mock_cache.delete.call_args_list]
        assert 'members:list:all:all' in deleted_keys
        assert 'members:list:cvs:all' in deleted_keys
        assert 'members:list:registered:all' in deleted_keys
        assert 'members:count' in deleted_keys

    # ---------------------------------------------------------------------------
    # PDF caching
    # ---------------------------------------------------------------------------

    @patch('app.services.cache_management_service.cache')
    def test_get_cached_pdf_and_cache_pdf(self, mock_cache):
        """get_cached_pdf returns None on miss; cache_pdf stores bytes."""
        mock_cache.get.return_value = None
        assert self.service.get_cached_pdf('abc') is None

        pdf_bytes = b'%PDF-1.4 fake'
        self.service.cache_pdf('abc', pdf_bytes)
        mock_cache.set.assert_called_with('pdf:abc', pdf_bytes, timeout=CacheTTL.STATIC_DATA)

        mock_cache.get.return_value = pdf_bytes
        assert self.service.get_cached_pdf('abc') == pdf_bytes

    # ---------------------------------------------------------------------------
    # clear_all_caches
    # ---------------------------------------------------------------------------

    @patch('app.services.cache_management_service.cache')
    def test_clear_all_caches_success(self, mock_cache):
        """clear_all_caches calls cache.clear()."""
        self.service.clear_all_caches()
        mock_cache.clear.assert_called_once()

    @patch('app.services.cache_management_service.cache')
    def test_clear_all_caches_error_propagates(self, mock_cache):
        """clear_all_caches lets clear() exceptions propagate."""
        mock_cache.clear.side_effect = Exception("Clear error")
        with pytest.raises(Exception, match="Clear error"):
            self.service.clear_all_caches()

    # ---------------------------------------------------------------------------
    # clear_url_caches / clear_component_caches
    # ---------------------------------------------------------------------------

    @patch.object(CacheManagementService, 'invalidate_member_caches')
    @patch('app.services.cache_management_service.cache')
    def test_clear_url_caches_database_manager(self, mock_cache, mock_invalidate):
        """clear_url_caches for /admin/database-manager invalidates members and deletes patients key."""
        self.service.clear_url_caches('/admin/database-manager')
        mock_invalidate.assert_called_once()
        mock_cache.delete.assert_called_with('get_cached_patients_data')

    @patch('app.services.cache_management_service.cache')
    def test_clear_component_caches_members(self, mock_cache):
        """clear_component_caches for 'members' calls invalidate_member_caches."""
        with patch.object(self.service, 'invalidate_member_caches') as inv:
            self.service.clear_component_caches('members')
            inv.assert_called_once()

    @patch('app.services.cache_management_service.cache')
    def test_clear_component_caches_patients(self, mock_cache):
        """clear_component_caches for 'patients' deletes get_cached_patients_data."""
        self.service.clear_component_caches('patients')
        mock_cache.delete.assert_called_with('get_cached_patients_data')

    @patch.object(CacheManagementService, 'clear_pdf_caches')
    def test_clear_component_caches_generated_pdfs(self, mock_clear_pdf):
        """clear_component_caches for 'generated_pdfs' calls clear_pdf_caches."""
        self.service.clear_component_caches('generated_pdfs')
        mock_clear_pdf.assert_called_once()

    @patch('app.services.cache_management_service.cache')
    def test_clear_component_caches_unknown_clears_all(self, mock_cache):
        """clear_component_caches for unknown component clears all."""
        self.service.clear_component_caches('unknown_component')
        mock_cache.clear.assert_called_once()

    # ---------------------------------------------------------------------------
    # get_cache_stats
    # ---------------------------------------------------------------------------

    def test_get_cache_stats_redis_available(self, app_context):
        """get_cache_stats returns dict with memory/keys when Redis client available."""
        mock_redis = MagicMock()
        mock_redis.info.return_value = {
            'used_memory': 10 * 1024 * 1024,
            'used_memory_peak': 15 * 1024 * 1024,
            'uptime_in_seconds': 3600,
            'db0': {'keys': 100},
        }
        mock_cache = MagicMock()
        mock_cache.cache._write_client = mock_redis
        with patch('app.services.cache_management_service.cache', mock_cache):
            with patch('app.services.cache_management_service.current_app') as mock_app:
                mock_app.config = {'CACHE_KEY_PREFIX': 'test:', 'CACHE_TYPE': 'RedisCache'}
                stats = self.service.get_cache_stats()
        assert stats['memory_used_mb'] == 10.0
        assert stats['memory_peak_mb'] == 15.0
        assert stats.get('keys_count') == 100 or 'keys_count' in str(stats)
        assert stats['cache_prefix'] == 'test:'
        assert stats['cache_type'] == 'RedisCache'

    def test_get_cache_stats_client_unavailable(self, app_context):
        """get_cache_stats returns error when cache client has no _write_client."""
        # Use object without _write_client so hasattr(cache.cache, '_write_client') is False
        class NoRedisClient:
            pass
        mock_cache = MagicMock()
        mock_cache.cache = NoRedisClient()
        with patch('app.services.cache_management_service.cache', mock_cache):
            with patch('app.services.cache_management_service.current_app') as mock_app:
                mock_app.config = {'CACHE_TYPE': 'SimpleCache', 'CACHE_KEY_PREFIX': 'test:'}
                stats = self.service.get_cache_stats()
        assert stats.get('cache_type') == 'SimpleCache'
        assert stats.get('cache_prefix') == 'test:'
        assert 'error' in stats and 'not available' in stats['error'].lower()

    def test_cache_ttl_constants(self):
        """CacheTTL has expected values for CI."""
        assert CacheTTL.STATIC_DATA == 86400
        assert CacheTTL.MEMBERS == 180
