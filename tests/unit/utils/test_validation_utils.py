"""Questionnaire validation contracts; session/storage behavior is integration-tested."""

import importlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.blueprints.forms import validation_utils as validation

SCALES = [("form1", 1, 5), ("form2", 1, 5), ("form3", 0, 4), ("form4", 0, 3)]


@pytest.mark.parametrize("form_name,minimum,maximum", SCALES)
def test_each_form_accepts_its_scale_and_rejects_both_boundaries(form_name, minimum, maximum):
    # The forms are independent configurations even when their ranges match.
    assert validation.get_form_validation_range(form_name) == (minimum, maximum)
    for answer in range(minimum, maximum + 1):
        assert validation.validate_answer(form_name, answer) == (True, None), (
            form_name,
            answer,
        )

    for answer in (minimum - 1, maximum + 1):
        valid, message = validation.validate_answer(form_name, answer)
        assert not valid and message, (form_name, answer)


def test_unknown_form_is_rejected_without_a_default_scale():
    assert validation.get_form_validation_range("nonexistent_form") == (None, None)
    assert validation.validate_answer("nonexistent_form", 1) == (
        False,
        "Validation config not found for nonexistent_form",
    )


@pytest.mark.parametrize("missing_constant", ["MIN_ANSWER", "MAX_ANSWER"])
def test_missing_scale_configuration_is_rejected(monkeypatch, missing_constant):
    questions = importlib.import_module("app.blueprints.forms.form4.questions")
    monkeypatch.delattr(questions, missing_constant)
    assert validation.get_form_validation_range("form4") == (None, None)
    # Zero is normally valid for form4; a broken configuration must not allow it.
    assert validation.validate_answer("form4", 0) == (
        False,
        "Validation config not found for form4",
    )


def test_validation_uses_current_question_module_settings(monkeypatch):
    questions = importlib.import_module("app.blueprints.forms.form1.questions")
    monkeypatch.setattr(questions, "MIN_ANSWER", 2)
    monkeypatch.setattr(questions, "MAX_ANSWER", 6)
    assert validation.get_form_validation_range("form1") == (2, 6)
    assert validation.validate_answer("form1", 1) == (
        False,
        "Invalid answer 1 for form1. Expected range: 2-6",
    )
    assert validation.validate_answer("form1", 6) == (True, None)


def test_unexpected_loader_failure_fails_closed(monkeypatch):
    loader = Mock(side_effect=RuntimeError("Synthetic configuration load failure"))
    # Replace this module's dependency reference, not global importlib behavior.
    monkeypatch.setattr(validation, "importlib", SimpleNamespace(import_module=loader))
    assert validation.validate_answer("form3", 0) == (
        False,
        "Validation config not found for form3",
    )
