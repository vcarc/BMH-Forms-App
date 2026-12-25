"""PDF requests never take every thread of a worker: Chromium loads the result page from the same server."""
import threading

import pytest

from app.blueprints.results import pdf_utils


def test_a_request_beyond_the_limit_is_refused_at_once_and_the_next_one_works(monkeypatch):
    monkeypatch.setattr(pdf_utils, '_pdf_requests', threading.BoundedSemaphore(1))
    with pdf_utils._render_turn():
        with pytest.raises(RuntimeError, match='Too many'), pdf_utils._render_turn():
            pass
    with pytest.raises(ValueError), pdf_utils._render_turn():
        raise ValueError('a failed render gives its turn back')
    with pdf_utils._render_turn():
        pass


def test_a_request_waits_for_the_running_one_but_not_forever(monkeypatch):
    monkeypatch.setattr(pdf_utils, 'RENDER_WAIT_SECONDS', 0.01)
    with pdf_utils._render_turn():
        with pytest.raises(RuntimeError, match='took too long'), pdf_utils._render_turn():
            pass
    with pdf_utils._render_turn():
        pass
