"""
Unit tests for Form1 scoring algorithm.
Checks subscale calculations, input handling, readiness and stage regressions.
"""

import pytest
from app.blueprints.forms.form1.scoring import (
    calculate_scores,
    process_responses,
    QUESTION_MAPPING,
    OMIT_QUESTIONS,
)

# Independent display contract, shared by metadata and classification checks.
EXPECTED_STAGES = [
    {
        "name": "Pré-Contemplação",
        "range": (float("-inf"), 7.99),
        "color": "rgb(239, 68, 68)",
        "badge_class": "stage-precontemplation",
        "text_color": "text-red-500",
    },
    {
        "name": "Contemplação",
        "range": (8, 10.99),
        "color": "rgb(249, 115, 22)",
        "badge_class": "stage-contemplation",
        "text_color": "text-orange-500",
    },
    {
        "name": "Preparação",
        "range": (11, 13.99),
        "color": "rgb(59, 130, 246)",
        "badge_class": "stage-preparation",
        "text_color": "text-blue-500",
    },
    {
        "name": "Ação",
        "range": (14, 14),
        "color": "rgb(34, 197, 94)",
        "badge_class": "stage-action",
        "text_color": "text-green-500",
    },
]


class TestForm1Scoring:
    """Test cases for Form1 scoring algorithm."""

    def test_question_mapping_structure(self):
        """Pin question allocation, not just the number of questions."""
        assert QUESTION_MAPPING == {
            "precontemplation": [1, 5, 11, 13, 23, 26, 29, 31],
            "contemplation": [2, 4, 8, 12, 15, 19, 21, 24],
            "action": [3, 7, 10, 14, 17, 20, 25, 30],
            "maintenance": [6, 9, 16, 18, 22, 27, 28, 32],
        }
        assert set(OMIT_QUESTIONS) == {4, 9, 20, 31}

    def test_calculate_scores_empty_data(self):
        """Test scoring with empty form data."""
        with pytest.raises(ValueError, match="Form data cannot be empty"):
            calculate_scores({})

        with pytest.raises(ValueError, match="Form data cannot be empty"):
            calculate_scores(None)

    def test_calculate_scores_with_omit_questions(self):
        """Changing omitted answers must not alter any result."""
        answers = {str(q): "3" for q in range(1, 33) if q not in (4, 9, 20, 31)}
        expected = calculate_scores(answers)
        assert expected["subscale_scores"] == {
            name: [3] * 7
            for name in ("precontemplation", "contemplation", "action", "maintenance")
        }
        assert expected["subscale_means"] == {
            "precontemplation": 3,
            "contemplation": 3,
            "action": 3,
            "maintenance": 3,
        }
        assert expected["readiness_score"] == 6
        for value in ("1", "5"):
            assert (
                calculate_scores({**answers, **{str(q): value for q in (4, 9, 20, 31)}})
                == expected
            )

    def test_calculate_scores_invalid_answers(self):
        """Invalid keys/answers are skipped; valid answers are retained."""
        result = calculate_scores(
            {
                "1": "3",
                "2": "6",
                "3": "0",
                "5": "",
                "6": "2",
                "7": None,
                "8": "bad",
                "bad": "4",
            }
        )
        assert result["subscale_scores"] == {
            "precontemplation": [3],
            "contemplation": [],
            "action": [],
            "maintenance": [2],
        }
        assert result["subscale_means"] == {
            "precontemplation": 3 / 7,
            "contemplation": 0,
            "action": 0,
            "maintenance": 2 / 7,
        }
        assert result["readiness_score"] == 0

    def test_readiness_score_floor_value(self):
        """Test that readiness score has floor value of 0."""
        # Create data where readiness score would be negative
        form_data = {}

        # Set all precontemplation questions to 5 (high)
        for q in QUESTION_MAPPING["precontemplation"]:
            if q not in OMIT_QUESTIONS:
                form_data[str(q)] = "5"

        # Set all contemplation, action, and maintenance questions to 1 (low)
        for subscale in ["contemplation", "action", "maintenance"]:
            for q in QUESTION_MAPPING[subscale]:
                if q not in OMIT_QUESTIONS:
                    form_data[str(q)] = "1"

        result = calculate_scores(form_data)

        # Readiness score should be floored at 0
        assert result["readiness_score"] == 0

    def test_all_stages_defined(self):
        """Pin all labels, boundaries and styling used to display results."""
        assert calculate_scores({"1": "3"})["all_stages"] == EXPECTED_STAGES

    def test_process_responses_function(self):
        """The public wrapper preserves calculated values and its envelope."""
        result = process_responses({str(q): "3" for q in range(1, 33)})
        assert set(result) == {"scores"}
        assert result["scores"]["subscale_means"] == {
            "precontemplation": 3,
            "contemplation": 3,
            "action": 3,
            "maintenance": 3,
        }
        assert result["scores"]["readiness_score"] == 6
        assert result["scores"]["stage"]["name"] == "Pré-Contemplação"

    def test_data_type_handling(self):
        """Integer and string keys/values preserve all subscale results."""
        answers = _build_form_data(
            {
                "precontemplation": 7,
                "contemplation": 21,
                "action": 28,
                "maintenance": 35,
            }
        )
        strings = calculate_scores(answers)
        integers = calculate_scores(
            {int(q): int(value) for q, value in answers.items()}
        )
        assert strings == integers
        assert strings["subscale_means"] == {
            "precontemplation": 1,
            "contemplation": 3,
            "action": 4,
            "maintenance": 5,
        }
        assert strings["readiness_score"] == 11

    def test_missing_questions_handling(self):
        """Partial data retains the fixed denominator of seven per scale."""
        result = calculate_scores({"1": "5", "2": "4", "3": "3", "6": "2"})
        assert result["subscale_scores"] == {
            "precontemplation": [5],
            "contemplation": [4],
            "action": [3],
            "maintenance": [2],
        }
        assert result["subscale_means"] == {
            "precontemplation": 5 / 7,
            "contemplation": 4 / 7,
            "action": 3 / 7,
            "maintenance": 2 / 7,
        }
        assert result["readiness_score"] == 0.57


def _build_form_data(subscale_sums):
    """Build complete-form answers (values 1-5) so each subscale's 7 scored
    questions add up to the requested total.

    Args:
        subscale_sums: dict mapping subscale name -> target sum (7..35).

    Returns:
        dict of {question_id_str: answer_str} suitable for calculate_scores.
    """
    form_data = {}
    for subscale, total in subscale_sums.items():
        questions = [q for q in QUESTION_MAPPING[subscale] if q not in OMIT_QUESTIONS]
        assert len(questions) == 7
        assert 7 <= total <= 35, f"Sum {total} out of range for 7 answers"
        values = [1] * 7
        remaining = total - 7
        i = 0
        while remaining > 0:
            add = min(4, remaining)
            values[i] += add
            remaining -= add
            i += 1
        for q, v in zip(questions, values):
            form_data[str(q)] = str(v)
    return form_data


def _expected_stage_name(score):
    """Expected stage using the application's existing boundary contract."""
    if score < 8:
        return "Pré-Contemplação"
    if score < 11:
        return "Contemplação"
    if score < 14:
        return "Preparação"
    return "Ação"


class TestForm1ScoreDisplay:
    """Tests that each readiness score maps to and displays the correct stage.

    These guard the floating-point regression where a true integer score (e.g.
    11.0) surfaced as 11.000000000000002, fell into a gap between stage ranges,
    and silently defaulted to Pré-Contemplação.
    """

    def test_score_11_displays_preparacao_not_precontemplation(self):
        """Regression: score 11 must display Preparação, never Pré-Contemplação.

        Reproduces the float artifact case that previously fell into a range
        gap and silently defaulted to Pré-Contemplação.
        """
        artifact_cases = [
            # (PC, C, A, M) sums -> true readiness 11.0
            {
                "precontemplation": 10,
                "contemplation": 32,
                "action": 29,
                "maintenance": 26,
            },
            {
                "precontemplation": 7,
                "contemplation": 29,
                "action": 31,
                "maintenance": 24,
            },
        ]
        for sums in artifact_cases:
            result = calculate_scores(_build_form_data(sums))
            assert result["readiness_score"] == 11.0
            assert (
                result["stage"]["name"] == "Preparação"
            ), f"Score 11 mislabeled as {result['stage']['name']} for sums {sums}"
            assert result["stage"]["badge_class"] == "stage-preparation"

    def test_no_computed_score_falls_into_range_gap(self):
        """Exercise all 99 distinct reachable nonnegative readiness scores.

        Each mean has denominator seven. Construct one complete form for every
        nonnegative numerator; negative values are covered by the floor test.
        The two float-artifact input combinations remain separate regressions.
        """
        for numerator in range(99):
            pc = 21 - numerator if numerator < 14 else 7
            positive_total = numerator + pc
            contemplation = min(35, positive_total - 14)
            action = min(35, positive_total - contemplation - 7)
            maintenance = positive_total - contemplation - action
            result = calculate_scores(
                _build_form_data(
                    {
                        "precontemplation": pc,
                        "contemplation": contemplation,
                        "action": action,
                        "maintenance": maintenance,
                    }
                )
            )
            score = round(numerator / 7, 2)
            assert result["readiness_score"] == score, numerator
            expected_stage = next(
                stage
                for stage in EXPECTED_STAGES
                if stage["name"] == _expected_stage_name(score)
            )
            assert result["stage"] == expected_stage, numerator
            low, high = result["stage"]["range"]
            assert low <= score <= high, numerator
