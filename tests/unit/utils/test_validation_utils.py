"""Questionnaire validation contracts; session/storage behavior is integration-tested."""

import importlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.blueprints.forms import validation_utils as validation

SCALES = [("form1", 1, 5), ("form2", 1, 5), ("form3", 0, 4), ("form4", 0, 3)]


@pytest.mark.parametrize("form_name,minimum,maximum", SCALES)
def test_declared_scale_and_every_valid_integer_answer(form_name, minimum, maximum):
    # The forms are independent configurations even when their ranges match.
    assert validation.get_form_validation_range(form_name) == (minimum, maximum)
    assert validation.get_form_scale_description(form_name) == f"{minimum}-{maximum}"
    for answer in range(minimum, maximum + 1):
        assert validation.validate_answer(form_name, answer) == (True, None), (
            form_name,
            answer,
        )


@pytest.mark.parametrize("form_name,minimum,maximum", SCALES)
def test_answers_outside_either_boundary_have_exact_errors(form_name, minimum, maximum):
    for answer in (minimum - 1, maximum + 1):
        assert validation.validate_answer(form_name, answer) == (
            False,
            f"Invalid answer {answer} for {form_name}. Expected range: {minimum}-{maximum}",
        )


def test_unknown_form_is_rejected_without_a_default_scale(caplog):
    assert validation.get_form_validation_range("nonexistent_form") == (None, None)
    assert validation.validate_answer("nonexistent_form", 1) == (
        False,
        "Validation config not found for nonexistent_form",
    )
    assert validation.get_form_scale_description("nonexistent_form") == "Unknown scale"
    assert "Could not import questions module for nonexistent_form" in caplog.text


@pytest.mark.parametrize("missing_constant", ["MIN_ANSWER", "MAX_ANSWER"])
def test_missing_scale_configuration_is_logged_and_rejected(
    monkeypatch, caplog, missing_constant
):
    questions = importlib.import_module("app.blueprints.forms.form4.questions")
    monkeypatch.delattr(questions, missing_constant)
    assert validation.get_form_validation_range("form4") == (None, None)
    # Zero is normally valid for form4; a broken configuration must not allow it.
    assert validation.validate_answer("form4", 0) == (
        False,
        "Validation config not found for form4",
    )
    assert validation.get_form_scale_description("form4") == "Unknown scale"
    assert "Missing MIN_ANSWER or MAX_ANSWER in form4/questions.py" in caplog.text


def test_validation_uses_current_question_module_settings(monkeypatch):
    questions = importlib.import_module("app.blueprints.forms.form1.questions")
    monkeypatch.setattr(questions, "MIN_ANSWER", 2)
    monkeypatch.setattr(questions, "MAX_ANSWER", 6)
    assert validation.get_form_validation_range("form1") == (2, 6)
    assert validation.get_form_scale_description("form1") == "2-6"
    assert validation.validate_answer("form1", 1) == (
        False,
        "Invalid answer 1 for form1. Expected range: 2-6",
    )
    assert validation.validate_answer("form1", 6) == (True, None)


def test_unexpected_loader_failure_is_logged_and_fails_closed(monkeypatch, caplog):
    loader = Mock(side_effect=RuntimeError("Synthetic configuration load failure"))
    # Replace this module's dependency reference, not global importlib behavior.
    monkeypatch.setattr(validation, "importlib", SimpleNamespace(import_module=loader))
    assert validation.validate_answer("form3", 0) == (
        False,
        "Validation config not found for form3",
    )
    loader.assert_called_once_with("app.blueprints.forms.form3.questions")
    assert (
        "Unexpected error loading validation config for form3: Synthetic configuration load failure"
        in caplog.text
    )


@pytest.mark.parametrize("valid", [True, False])
def test_boolean_helper_preserves_the_main_validator_decision(monkeypatch, valid):
    check = Mock(return_value=(valid, None if valid else "Rejected"))
    monkeypatch.setattr(validation, "validate_answer", check)
    assert validation.is_valid_answer("form4", 2) is valid
    check.assert_called_once_with("form4", 2)
