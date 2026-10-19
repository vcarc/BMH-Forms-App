"""Validation contracts for current token and session-based form completion."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from app.blueprints.forms.validation import FormValidator
from app.blueprints.forms.session_service import FormSessionService


@pytest.mark.parametrize(
    "professional,user,expected",
    [(1, 1, True), (1, "1", True), (1, 2, False), (1, None, False)],
)
def test_professional_self_answer(professional, user, expected):
    assert FormValidator.check_professional_self_answer(professional, user) is expected


@pytest.mark.parametrize(
    "answers,expected", [({"1": 2, "2": 3}, True), ({"1": 2}, False), ({}, False)]
)
def test_completion_validates_draft_answers(app, answers, expected):
    with app.test_request_context():
        assert FormSessionService.create_session(
            "token", 1, "form1", 2, "patient@example.test"
        )
        for question, answer in answers.items():
            assert FormSessionService.store_answer("form1", int(question), answer)
        valid, message = FormValidator.validate_completion_ready(
            "patient@example.test",
            "form1",
            1,
            "token",
            SimpleNamespace(QUESTIONS=[{}, {}]),
        )
        assert valid is expected
        if not expected:
            assert message


@pytest.mark.parametrize("token,professional", [(None, 1), ("token", None)])
def test_missing_access_credentials_are_rejected(token, professional):
    valid, message, context = FormValidator.validate_token_and_get_context(
        token, professional, "form1"
    )
    assert not valid and message and context is None


def test_rejected_token_preserves_access_denial(app):
    with app.app_context(), patch(
        "app.services.form_status_service.FormStatusService.validate_form_instance_access",
        return_value=(False, "Link expirado ou inválido", None),
    ):
        valid, message, context = FormValidator.validate_token_and_get_context(
            "cancelled", 1, "form1"
        )
        assert not valid and message and context is None


@pytest.mark.parametrize("professional,form", [(2, "form1"), (1, "form2")])
def test_wrong_professional_or_form_cannot_reuse_token(app, professional, form):
    data = {
        "professional_id": "1",
        "form_name": "form1",
        "patient_id": None,
        "user_identifier": "person@example.test",
    }
    with app.app_context(), patch(
        "app.services.form_status_service.FormStatusService.validate_form_instance_access",
        return_value=(True, "", data),
    ):
        valid, message, context = FormValidator.validate_token_and_get_context(
            "token", professional, form
        )
        assert not valid and message and context is None
