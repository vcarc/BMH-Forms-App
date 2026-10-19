"""Comparison trends and chart contracts; real query/ownership tests are integration tests."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.comparison_service import ComparisonService

EMPTY = {"overall_trend": "stable", "improvements": [], "declines": [], "stable": []}


@pytest.fixture
def service():
    return ComparisonService()


def test_insufficient_unknown_and_missing_score_data_return_empty_insights(service):
    cases = [
        ([], "form1"),
        ([{"score_data": {"total_score": 10}}], "form2"),
        (
            [{"score_data": {"total_score": 5}}, {"score_data": {"total_score": 10}}],
            "unknown",
        ),
        ([{}, {"score_data": {"total_score": 20}}], "form2"),
        ([{"score_data": None}, {"score_data": {"total_score": 20}}], "form2"),
        (
            [
                {"score_data": {}},
                {"score_data": {"subscales": {"depression": {"score": 5}}}},
            ],
            "form4",
        ),
    ]
    for forms, name in cases:
        assert service.calculate_insights(forms, name) == EMPTY, name


@pytest.mark.parametrize(
    "name,key,threshold,epsilon,higher_is_better",
    [
        ("form1", "readiness_score", 0.5, 0.01, True),
        ("form2", "total_score", 2, 1, True),
        ("form3", "total_score", 4, 1, False),
    ],
)
def test_total_trends_use_first_and_last_scores_and_exact_thresholds(
    service, name, key, threshold, epsilon, higher_is_better
):
    rising = "improving" if higher_is_better else "declining"
    falling = "declining" if higher_is_better else "improving"
    for change, expected in [
        (-threshold - epsilon, falling),
        (-threshold, falling),
        (-threshold + epsilon, "stable"),
        (0, "stable"),
        (threshold - epsilon, "stable"),
        (threshold, rising),
        (threshold + epsilon, rising),
    ]:
        forms = [
            {"score_data": {key: 10}},
            {"score_data": {key: 999}},  # Intermediate values do not set the trend.
            {"score_data": {key: 10 + change}},
        ]
        assert service.calculate_insights(forms, name) == {
            **EMPTY,
            "overall_trend": expected,
        }, (name, change)


def test_dass_trend_counts_subscale_changes_instead_of_total_magnitude(service):
    for latest, expected in [
        ((8, 10, 10), "improving"),
        ((12, 10, 10), "declining"),
        ((9, 11, 10), "stable"),
        ((8, 12, 10), "stable"),
        ((0, 12, 12), "declining"),
        ((20, 8, 8), "improving"),
    ]:
        forms = [
            {
                "score_data": {
                    "total_score": total,
                    "subscales": {
                        key: {"score": value}
                        for key, value in zip(
                            ("depression", "anxiety", "stress"), values
                        )
                    },
                }
            }
            for total, values in [(100, (10, 10, 10)), (0, latest)]
        ]
        assert service.calculate_insights(forms, "form4") == {
            **EMPTY,
            "overall_trend": expected,
        }, latest


@pytest.mark.parametrize(
    "name,count,answer,key,expected",
    [
        ("form1", 32, 3, "readiness_score", 6),
        ("form2", 18, 3, "total_score", 54),
        ("form3", 66, 2, "total_score", 132),
        ("form4", 21, 3, "total_score", 126),
    ],
)
def test_scoring_dispatch_loads_the_right_form_module(
    service, name, count, answer, key, expected
):
    assert (
        service._process_form_scores(
            name, {str(q): answer for q in range(1, count + 1)}
        )[key]
        == expected
    )


def test_invalid_scoring_input_is_logged_and_returns_none(service, caplog):
    assert service._process_form_scores("unknown", {"1": 3}) is None
    assert service._process_form_scores("form1", {}) is None
    assert "Unknown form type: unknown" in caplog.text
    assert "Error processing scores for form1" in caplog.text


def test_readiness_chart_rounds_total_but_preserves_fractional_subscales(service):
    forms = [
        {
            "display_date": "01/01/24",
            "score_data": {
                "readiness_score": 8.6,
                "subscale_means": {
                    "precontemplation": 1.5,
                    "contemplation": 2.5,
                    "action": 3.5,
                    "maintenance": 4.5,
                },
            },
        },
        {
            "display_date": "02/01/24",
            "score_data": {
                "readiness_score": 11.2,
                "subscale_means": {
                    "precontemplation": 2.0,
                    "contemplation": 3.0,
                    "action": 4.0,
                    "maintenance": 5.0,
                },
            },
        },
        {"display_date": "03/01/24", "score_data": None},
    ]
    assert service.get_comparison_chart_data("form1", forms) == {
        "total": {
            "label": "Prontidão",
            "y_max": 14,
            "dates": ["01/01/24", "02/01/24", "03/01/24"],
            "values": [9, 11, 0],
            "integer_scale": True,
        },
        "detailed": {
            "label": "Sub-escalas",
            "y_max": 5,
            "dates": ["01/01/24", "02/01/24", "03/01/24"],
            "integer_scale": False,
            "series": [
                {"key": "precontemplation", "values": [1.5, 2.0, 0]},
                {"key": "contemplation", "values": [2.5, 3.0, 0]},
                {"key": "action", "values": [3.5, 4.0, 0]},
                {"key": "maintenance", "values": [4.5, 5.0, 0]},
            ],
        },
    }


def test_health_wheel_chart_preserves_category_order_and_fills_missing_values(service):
    keys = [
        "ambiente_fisico",
        "nutricao_estilo_vida",
        "bem_estar_mental_emocional",
        "realizacao_proposito",
        "atividade_fisica_fitness",
        "sono_repouso",
    ]
    forms = [
        {
            "display_date": "01/01/24",
            "score_data": {
                "total_score": 54,
                "category_scores": dict(zip(keys, range(1, 7))),
            },
        },
        {
            "display_date": "02/01/24",
            "score_data": {
                "total_score": 72,
                "category_scores": dict(zip(keys, range(6, 0, -1))),
            },
        },
        {"display_date": "03/01/24", "score_data": None},
    ]
    assert service.get_comparison_chart_data("form2", forms) == {
        "total": {
            "label": "Pontuação total",
            "y_max": 90,
            "dates": ["01/01/24", "02/01/24", "03/01/24"],
            "values": [54, 72, 0],
            "integer_scale": True,
        },
        "detailed": {
            "label": "Componentes Centrais",
            "y_max": 15,
            "dates": ["01/01/24", "02/01/24", "03/01/24"],
            "integer_scale": True,
            "series": [
                {"key": key, "values": [value, 7 - value, 0]}
                for key, value in zip(keys, range(1, 7))
            ],
        },
    }


def test_metabolic_chart_uses_raw_segment_scores_and_correct_scales(service):
    keys = [
        "cabeça",
        "olhos",
        "ouvidos",
        "nariz",
        "boca_garganta",
        "pele",
        "coração",
        "pulmões",
        "trato_digestivo",
        "articulações_músculos",
        "energia_atividade",
        "mente",
        "emoções",
        "outros",
    ]
    forms = [
        {
            "display_date": "01/01/24",
            "score_data": {
                "total_score": 132,
                "segment_scores": {
                    key: {"raw_score": value, "percentage": 99}
                    for key, value in zip(keys, range(1, 15))
                },
            },
        },
        {
            "display_date": "02/01/24",
            "score_data": {
                "total_score": 66,
                "segment_scores": {
                    key: {"raw_score": value, "percentage": 88}
                    for key, value in zip(keys, range(14, 0, -1))
                },
            },
        },
        {"display_date": "03/01/24", "score_data": None},
    ]
    assert service.get_comparison_chart_data("form3", forms) == {
        "total": {
            "label": "Pontuação total",
            "y_max": 264,
            "dates": ["01/01/24", "02/01/24", "03/01/24"],
            "values": [132, 66, 0],
            "integer_scale": True,
        },
        "detailed": {
            "label": "Segmentos",
            "y_max": 28,
            "dates": ["01/01/24", "02/01/24", "03/01/24"],
            "integer_scale": True,
            "series": [
                {"key": key, "values": [value, 15 - value, 0]}
                for key, value in zip(keys, range(1, 15))
            ],
        },
    }


def test_dass_chart_keeps_each_subscale_and_label_separate(service):
    forms = [
        {
            "display_date": "01/01/24",
            "score_data": {
                "subscales": {
                    "depression": {"score": 2},
                    "anxiety": {"score": 4},
                    "stress": {"score": 6},
                }
            },
        },
        {
            "display_date": "02/01/24",
            "score_data": {
                "subscales": {
                    "depression": {"score": 12},
                    "anxiety": {"score": 14},
                    "stress": {"score": 16},
                }
            },
        },
        {"display_date": "03/01/24", "score_data": {}},
    ]
    assert service.get_comparison_chart_data("form4", forms) == {
        "charts": [
            {
                "key": key,
                "label": label,
                "y_max": 42,
                "dates": ["01/01/24", "02/01/24", "03/01/24"],
                "values": [value, value + 10, 0],
                "integer_scale": True,
            }
            for key, label, value in [
                ("depression", "Depressão", 2),
                ("anxiety", "Ansiedade", 4),
                ("stress", "Estresse", 6),
            ]
        ]
    }


def test_invalid_chart_inputs_return_none_without_crashing(service, caplog):
    assert service.get_comparison_chart_data("form1", []) is None
    assert service.get_comparison_chart_data("unknown", [{}, {}]) is None
    assert (
        service.get_comparison_chart_data(
            "form1", [{"score_data": {"readiness_score": "bad"}}, {}]
        )
        is None
    )
    assert "Comparison chart data for form1" in caplog.text


@pytest.mark.parametrize("failed_boundary", ["summary", "date", "name"])
def test_comparable_entry_preserves_identity_when_one_display_boundary_fails(
    service, failed_boundary, caplog
):
    record = SimpleNamespace(
        id=7,
        short_id="entry007",
        form_name="form1",
        created_at=datetime(2024, 1, 5, 12),
        get_form_answers=lambda: {str(q): 3 for q in range(1, 33)},
    )
    target, method = {
        "summary": (service, "_get_score_summary"),
        "date": (service.time_service, "format_datetime"),
        "name": (service.result_template_service, "get_form_display_name"),
    }[failed_boundary]
    with patch.object(
        target, method, side_effect=RuntimeError("Synthetic display failure")
    ):
        result = service._build_comparable_forms_list([record], "form1")
    assert len(result) == 1
    assert result[0]["id"] == 7
    assert result[0]["short_id"] == "entry007"
    assert result[0]["score_summary"] == (
        "N/A" if failed_boundary == "summary" else "Prontidão: 6.0"
    )
    assert result[0]["display_date"] == (
        "2024-01-05" if failed_boundary == "date" else "05/01/24"
    )
    assert result[0]["form_display_name"] == (
        "form1" if failed_boundary == "name" else "Escala de Estágios de Mudança"
    )
    assert "Synthetic display failure" in caplog.text


def test_unavailable_historical_answers_have_no_score_summary(service, caplog):
    record = SimpleNamespace(get_form_answers=lambda: {})
    assert service._get_score_summary(record, "form1") == "N/A"
    record.get_form_answers = lambda: {"1": 3}
    assert service._get_score_summary(record, "unknown") == "N/A"
    with patch.object(
        record, "get_form_answers", side_effect=RuntimeError("Synthetic answer failure")
    ):
        assert service._get_score_summary(record, "form1") == "N/A"
    assert "Error getting score summary: Synthetic answer failure" in caplog.text
