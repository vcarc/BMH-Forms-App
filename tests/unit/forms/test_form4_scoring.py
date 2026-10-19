"""DASS-21 allocation, doubling and the application's severity contracts.

These pin existing application rules; they do not certify clinical validity.
"""

import pytest
from app.blueprints.forms.form4.scoring import (
    calculate_scores,
    process_responses,
    calculate_severity,
)

SUBSCALES = {
    "depression": [3, 5, 10, 13, 16, 17, 21],
    "anxiety": [2, 4, 7, 9, 15, 19, 20],
    "stress": [1, 6, 8, 11, 12, 14, 18],
}
# Explicit expected outcomes for every integer score, including both sides of
# every threshold. A fallback of 'normal' can no longer pass this check.
SEVERITIES = {
    "depression": ["normal"] * 10
    + ["mild"] * 3
    + ["moderate"] * 8
    + ["severe"] * 7
    + ["extremely_severe"] * 15,
    "anxiety": ["normal"] * 7
    + ["mild"] * 3
    + ["moderate"] * 5
    + ["severe"] * 5
    + ["extremely_severe"] * 23,
    "stress": ["normal"] * 11
    + ["mild"] * 8
    + ["moderate"] * 8
    + ["severe"] * 8
    + ["extremely_severe"] * 8,
}


def test_empty_input_is_rejected():
    for data in ({}, None):
        with pytest.raises(ValueError, match="Form data cannot be empty"):
            calculate_scores(data)


@pytest.mark.parametrize("subscale", SUBSCALES)
def test_question_allocation_and_doubling_keep_subscales_independent(subscale):
    answers = {str(q): str(3 if q in SUBSCALES[subscale] else 0) for q in range(1, 22)}
    result = calculate_scores(answers)
    assert result["subscales"] == {
        name: {
            "score": 42 if name == subscale else 0,
            "severity": "extremely_severe" if name == subscale else "normal",
        }
        for name in SUBSCALES
    }
    assert result["total_score"] == 42


@pytest.mark.parametrize("subscale", SUBSCALES)
def test_every_severity_score_has_the_exact_expected_classification(subscale):
    assert len(SEVERITIES[subscale]) == 43
    for score, expected in enumerate(SEVERITIES[subscale]):
        assert calculate_severity(subscale, score) == expected, (subscale, score)


def test_unknown_subscale_preserves_existing_fallback():
    assert calculate_severity("unknown", 100) == "normal"


def test_shared_display_table_has_exact_labels_and_ranges():
    result = calculate_scores({str(q): "0" for q in range(1, 22)})
    assert result["total_score"] == 0
    assert result["subscales"] == {
        name: {"score": 0, "severity": "normal"} for name in SUBSCALES
    }
    assert [(level["range"], level["label"]) for level in result["shared_levels"]] == [
        ([0, 9], "Normal"),
        ([10, 12], "Leve"),
        ([13, 20], "Moderado"),
        ([21, 27], "Severo"),
        ([28, 42], "Extremamente Severo"),
    ]


def test_partial_and_invalid_answers_only_contribute_valid_doubled_scores():
    result = calculate_scores(
        {"3": "3", "2": -1, "1": 4, "5": "bad", "6": None, "bad": "2"}
    )
    assert result["subscales"] == {
        "depression": {"score": 6, "severity": "normal"},
        "anxiety": {"score": 0, "severity": "normal"},
        "stress": {"score": 0, "severity": "normal"},
    }
    assert result["total_score"] == 6


def test_integer_keys_and_values_preserve_the_entire_result():
    assert calculate_scores({q: 1 for q in range(1, 22)}) == calculate_scores(
        {str(q): "1" for q in range(1, 22)}
    )


def test_process_responses_preserves_exact_scores_and_distinct_severities():
    result = process_responses({str(q): "1" for q in range(1, 22)})
    assert set(result) == {"scores"}
    assert result["scores"]["total_score"] == 42
    assert result["scores"]["subscales"] == {
        "depression": {"score": 14, "severity": "moderate"},
        "anxiety": {"score": 14, "severity": "moderate"},
        "stress": {"score": 14, "severity": "mild"},
    }
