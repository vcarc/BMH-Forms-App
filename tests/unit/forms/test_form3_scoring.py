"""Metabolic questionnaire: segment scores, distribution and symptom grouping."""

import pytest
from app.blueprints.forms.form3.questions import QUESTIONS
from app.blueprints.forms.form3.scoring import calculate_scores, process_responses

# Independent allocation of all 66 questions to the report's segments.
SEGMENTS = {
    "cabeça": range(1, 5),
    "olhos": range(5, 9),
    "ouvidos": range(9, 13),
    "nariz": range(13, 18),
    "boca_garganta": range(18, 23),
    "pele": range(23, 28),
    "coração": range(28, 31),
    "pulmões": range(31, 35),
    "trato_digestivo": range(35, 42),
    "articulações_músculos": range(42, 47),
    "energia_atividade": range(47, 51),
    "mente": range(51, 59),
    "emoções": range(59, 63),
    "outros": range(63, 67),
}
LEVELS = [
    (0, 19, "Muito Baixo"),
    (20, 30, "Baixo"),
    (31, 100, "Alto"),
    (101, 264, "Muito Alto"),
]


def test_empty_input_is_rejected():
    for data in ({}, None):
        with pytest.raises(ValueError, match="Form data cannot be empty"):
            calculate_scores(data)


def test_every_question_contributes_to_its_expected_segment():
    # One nonzero answer at a time detects misplaced questions that uniform
    # inputs would hide, and distinguishes distribution from percent of maximum.
    for segment, questions in SEGMENTS.items():
        for q in questions:
            result = calculate_scores(
                {str(i): str(3 if i == q else 0) for i in range(1, 67)}
            )
            assert result["total_score"] == 3, q
            assert result["max_possible"] == 264
            assert result["segment_scores"] == {
                name: {
                    "raw_score": 3 if name == segment else 0,
                    "max_possible": len(indices) * 4,
                    "percentage": 100 if name == segment else 0,
                    "distribuicao": 100 if name == segment else 0,
                }
                for name, indices in SEGMENTS.items()
            }, q


def test_symptoms_retain_question_identity_text_category_and_answer():
    answers = {str(q): str((q - 1) % 5) for q in range(1, 67)}
    result = calculate_scores(answers)
    assert result["total_score"] == 130
    assert result["high_scoring_symptoms"] == {
        score: [
            {
                "question_id": q,
                "text": QUESTIONS[q - 1]["text"],
                "category": QUESTIONS[q - 1]["category"],
                "score": score,
            }
            for q in range(1, 67)
            if (q - 1) % 5 == score
        ]
        for score in range(5)
    }
    # Mixed, nonzero segments must divide by the grand total, then round.
    for name, questions in SEGMENTS.items():
        raw = sum((q - 1) % 5 for q in questions)
        assert result["segment_scores"][name] == {
            "raw_score": raw,
            "max_possible": len(questions) * 4,
            "percentage": round(raw / 130 * 100, 2),
            "distribuicao": round(raw / 130 * 100, 2),
        }


def test_every_reachable_total_selects_the_expected_level():
    for total in range(265):
        remaining = total
        answers = {}
        for q in range(1, 67):
            value = min(remaining, 4)
            answers[str(q)] = str(value)
            remaining -= value
        result = calculate_scores(answers)
        expected = next(name for low, high, name in LEVELS if low <= total <= high)
        assert result["total_score"] == total
        assert result["current_level"]["name"] == expected, total
        assert [
            (tuple(level["range"]), level["name"]) for level in result["all_levels"]
        ] == [((low, high), name) for low, high, name in LEVELS]


def test_zero_scores_have_no_division_error_and_keep_all_symptoms():
    result = calculate_scores({str(q): "0" for q in range(1, 67)})
    assert result["total_score"] == 0
    assert result["current_level"]["name"] == "Muito Baixo"
    assert set(result["high_scoring_symptoms"]) == {0}
    assert len(result["high_scoring_symptoms"][0]) == 66
    for segment in result["segment_scores"].values():
        assert (
            segment["raw_score"]
            == segment["percentage"]
            == segment["distribuicao"]
            == 0
        )


def test_partial_and_invalid_inputs_do_not_add_scores():
    result = calculate_scores(
        {"1": "4", "2": -1, "3": 5, "4": "bad", "5": None, "bad": "2"}
    )
    assert result["total_score"] == 4
    assert result["max_possible"] == 4
    assert result["segment_scores"]["cabeça"]["raw_score"] == 4
    assert sum(s["raw_score"] for s in result["segment_scores"].values()) == 4
    assert [s["question_id"] for s in result["high_scoring_symptoms"][4]] == [1]
    assert len(result["high_scoring_symptoms"][0]) == 65


def test_integer_keys_and_values_preserve_the_entire_result():
    assert calculate_scores({q: 2 for q in range(1, 67)}) == calculate_scores(
        {str(q): "2" for q in range(1, 67)}
    )


def test_process_responses_preserves_exact_scores():
    result = process_responses({str(q): "1" for q in range(1, 67)})
    assert set(result) == {"scores"}
    assert result["scores"]["total_score"] == 66
    assert result["scores"]["max_possible"] == 264
    assert result["scores"]["current_level"]["name"] == "Alto"
    assert [
        s["question_id"] for s in result["scores"]["high_scoring_symptoms"][1]
    ] == list(range(1, 67))
