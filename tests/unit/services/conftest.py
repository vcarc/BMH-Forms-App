"""Service units use a real local cache boundary without ORM startup."""

import pytest

from app.extensions import cache


@pytest.fixture(autouse=True)
def service_cache(app):
    # Some service presentation helpers use cache even though the service being
    # tested has no cache of its own. Each lightweight app owns its backend.
    cache.init_app(app, config={"CACHE_TYPE": "NullCache"})
