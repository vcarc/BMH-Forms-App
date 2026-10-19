"""Roda da Saúde: category allocation, accepted inputs and exact levels."""

import pytest
from app.blueprints.forms.form2.scoring import (
    calculate_scores,
    process_responses,
    CATEGORY_MAPPING,
    CATEGORY_NAMES,
)

CATEGORIES = {
    "ambiente_fisico": [1, 2, 3],
    "nutricao_estilo_vida": [4, 5, 6],
    "bem_estar_mental_emocional": [7, 8, 9],
    "realizacao_proposito": [10, 11, 12],
    "atividade_fisica_fitness": [13, 14, 15],
    "sono_repouso": [16, 17, 18],
}
LEVELS = [
    (18, 32, "Muito Baixo"),
    (33, 47, "Baixo"),
    (48, 62, "Médio"),
    (63, 76, "Bom"),
    (77, 90, "Excelente"),
]


def test_empty_input_is_rejected():
    for data in ({}, None):
        with pytest.raises(ValueError, match="Form data cannot be empty"):
            calculate_scores(data)


def test_mixed_answers_have_exact_category_totals():
    assert CATEGORY_MAPPING == CATEGORIES
    assert set(CATEGORY_NAMES) == set(CATEGORIES)
    result = calculate_scores({str(q): str((q - 1) % 5 + 1) for q in range(1, 19)})
    assert result["category_scores"] == dict(zip(CATEGORIES, (6, 10, 9, 8, 12, 6)))
    assert result["total_score"] == 51
    assert result["current_level"]["name"] == "Médio"
    assert [(level["range"], level["name"]) for level in result["all_levels"]] == [
        ([low, high], name) for low, high, name in LEVELS
    ]


def test_every_complete_form_total_selects_the_expected_level():
    # Exercise the scorer itself for every total, not just its range metadata.
    for total in range(18, 91):
        remaining = total - 18
        answers = {}
        for q in range(1, 19):
            extra = min(remaining, 4)
            answers[str(q)] = str(1 + extra)
            remaining -= extra
        result = calculate_scores(answers)
        expected = next(name for low, high, name in LEVELS if low <= total <= high)
        assert result["total_score"] == total
        assert result["current_level"]["name"] == expected, total
        low, high = result["current_level"]["range"]
        assert low <= total <= high, total


def test_partial_and_invalid_answers_only_contribute_valid_scores():
    result = calculate_scores(
        {
            "1": "5",
            "2": 0,
            "3": 6,
            "4": "bad",
            "5": None,
            "bad": "3",
            "7": 2,
        }
    )
    assert result["category_scores"] == dict(zip(CATEGORIES, (5, 0, 2, 0, 0, 0)))
    assert result["total_score"] == 7
    # Preserve the existing partial-data fallback, not a complete-form result.
    assert result["current_level"]["name"] == "Muito Baixo"


def test_integer_keys_and_values_preserve_the_entire_result():
    assert calculate_scores({q: 3 for q in range(1, 19)}) == calculate_scores(
        {str(q): "3" for q in range(1, 19)}
    )


def test_process_responses_preserves_exact_scores():
    result = process_responses({str(q): "4" for q in range(1, 19)})
    assert set(result) == {"scores"}
    assert result["scores"]["category_scores"] == {name: 12 for name in CATEGORIES}
    assert result["scores"]["total_score"] == 72
    assert result["scores"]["current_level"]["name"] == "Bom"
