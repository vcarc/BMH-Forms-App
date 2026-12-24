"""Actual cache behavior with an isolated in-process backend; no network."""
import pytest
from flask import Flask
from app.extensions import cache
from app.services.cache_management_service import CacheManagementService


@pytest.fixture
def cached_app():
    app = Flask(__name__)
    app.config.update(CACHE_TYPE='SimpleCache', CACHE_DEFAULT_TIMEOUT=300)
    cache.init_app(app)
    with app.app_context():
        yield app
        cache.clear()


def test_member_invalidation_removes_lists_and_counts_but_keeps_unrelated_keys(cached_app):
    service = CacheManagementService()
    keys = ('members:list:all:all', 'members:list:cvs:all', 'members:list:registered:all', 'members:count')
    for key in keys:
        cache.set(key, 'stale')
    cache.set('unrelated', 'keep')
    service.invalidate_member_caches()
    assert all(cache.get(key) is None for key in keys)
    assert cache.get('unrelated') == 'keep'


def test_clear_all_caches_removes_pdf_and_other_entries(cached_app):
    service = CacheManagementService()
    service.cache_pdf('synthetic', b'%PDF-synthetic')
    cache.set('unrelated', 'old')
    service.clear_all_caches()
    assert service.get_cached_pdf('synthetic') is None
    assert cache.get('unrelated') is None
