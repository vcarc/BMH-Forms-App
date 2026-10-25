"""Draft session lifecycle using the current FormSessionService API."""

from datetime import datetime, timedelta
from copy import deepcopy
from unittest.mock import patch

import pytest
from flask import session
from app.blueprints.forms.session_service import FormSessionService as Sessions


def create_session():
    assert Sessions.create_session("token-a", 1, "form1", 2, "patient@example.test")


def test_create_and_retrieve_draft(app):
    with app.test_request_context():
        create_session()
        draft = Sessions.get_session("form1")
        assert draft["token"] == "token-a"
        assert draft["professional_id"] == 1
        assert draft["patient_id"] == 2
        assert draft["answers"] == {}
        assert session.modified




def test_token_validation(app):
    with app.test_request_context():
        create_session()
        assert Sessions.validate_session_token("form1", "token-a")
        assert not Sessions.validate_session_token("form1", "token-b")
        assert not Sessions.validate_session_token("form2", "token-a")


def test_answers_are_isolated_and_resume_progress_is_retained(app):
    with app.test_request_context():
        create_session()
        assert Sessions.create_session("token-other", 1, "form2", 2, "patient@example.test")
        assert Sessions.store_answer("form2", 1, 5)
        assert Sessions.store_answer("form1", 1, 2)
        assert Sessions.store_answer("form1", 2, 4)
        assert Sessions.get_answer("form1", 1) == 2
        assert Sessions.get_all_answers("form1") == {"1": 2, "2": 4}
        assert Sessions.get_latest_answered_question("form1") == 2
        assert Sessions.get_all_answers("form2") == {"1": 5}


@pytest.mark.parametrize(
    "form_name,minimum,maximum",
    [
        ("form1", 1, 5),
        ("form2", 1, 5),
        ("form3", 0, 4),
        ("form4", 0, 3),
    ],
)
def test_rejected_answers_preserve_existing_draft_progress(
    app, form_name, minimum, maximum
):
    with app.test_request_context():
        assert Sessions.create_session(
            "selected-token", 1, form_name, 2, "patient@example.test"
        )
        assert Sessions.store_answer(form_name, 1, minimum)
        for answer in (minimum - 1, maximum + 1):
            before = deepcopy(session[Sessions.SESSION_KEY][form_name])
            assert Sessions.store_answer(form_name, 1, answer) is False
            # Check before calling getters: successful reads intentionally
            # refresh last_activity and must retain that behavior.
            assert session[Sessions.SESSION_KEY][form_name] == before
            assert Sessions.get_answer(form_name, 1) == minimum
            assert Sessions.get_all_answers(form_name) == {"1": minimum}
            assert Sessions.get_latest_answered_question(form_name) == 1


def test_clear_session(app):
    with app.test_request_context():
        assert Sessions.get_session("form1") is None
        assert Sessions.clear_session("form1")
        create_session()
        assert Sessions.clear_session("form1")
        assert Sessions.get_session("form1") is None


def test_switching_form_instance_clears_old_answers(app):
    with app.test_request_context():
        create_session()
        assert Sessions.store_answer("form1", 1, 2)
        Sessions.clear_session_by_token("form1", "token-b")
        assert Sessions.get_session("form1") is None
        assert Sessions.create_session("token-b", 1, "form1", 2, "patient@example.test")
        assert Sessions.get_all_answers("form1") == {}


def test_expiration_uses_creation_time_and_configured_lifetime(app, monkeypatch):
    monkeypatch.setitem(app.config, 'FORM_LINK_EXPIRATION_HOURS', 24)
    created = datetime(2026, 1, 15, 12)
    with app.test_request_context(), patch(
        'app.blueprints.forms.session_service.datetime', wraps=datetime
    ) as clock:
        clock.utcnow.return_value = created
        create_session()
        assert Sessions.store_answer('form1', 1, 3)
        expires = created + timedelta(hours=24)
        for now in (expires - timedelta(microseconds=1), expires):
            clock.utcnow.return_value = now
            assert Sessions.get_all_answers('form1') == {'1': 3}
            assert Sessions.get_latest_answered_question('form1') == 1
        clock.utcnow.return_value = expires + timedelta(microseconds=1)
        assert Sessions.get_session('form1') is None
        assert 'form1' not in session[Sessions.SESSION_KEY]
        create_session()
        session[Sessions.SESSION_KEY]['form1']['created_at'] = 'invalid-timestamp'
        assert Sessions.get_session('form1') is None


def test_missing_validation_settings_preserve_an_existing_draft(app, monkeypatch):
    import importlib

    with app.test_request_context():
        create_session()
        assert Sessions.store_answer("form1", 1, 3)
        before = deepcopy(session[Sessions.SESSION_KEY]["form1"])
        questions = importlib.import_module("app.blueprints.forms.form1.questions")
        monkeypatch.delattr(questions, "MAX_ANSWER")
        assert Sessions.store_answer("form1", 2, 4) is False
        assert session[Sessions.SESSION_KEY]["form1"] == before
        assert Sessions.get_all_answers("form1") == {"1": 3}
