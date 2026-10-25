"""Database-backed comparison selection, isolation and preparation contracts."""

from datetime import datetime
from unittest.mock import patch

import pytest

from app.extensions import db
from app.services.comparison_service import ComparisonService


@pytest.mark.parametrize("self_evaluation", [True, False])
def test_comparable_queries_only_return_completed_owned_records(
    service_records, self_evaluation
):
    data = service_records
    person = None if self_evaluation else data.patient
    older = data.create(person=person, created_at=datetime(2024, 1, 31, 12))
    newer = data.create(person=person, created_at=datetime(2024, 2, 1, 12))
    second_type = data.create(person=person, form_name="form2")
    data.create(person=person, status="pending")
    data.create(person=person, status="cancelled")
    data.create(person=data.second_patient)
    data.create(person=data.other_patient, professional=data.other)
    data.create(person=data.patient if self_evaluation else None)
    service = ComparisonService()
    kwargs = dict(
        user_id=data.owner.id,
        is_self_evaluation=self_evaluation,
        patient_id=None if self_evaluation else data.patient.id,
    )
    selected = service.get_comparable_forms(form_name="form1", **kwargs)
    assert [row["id"] for row in selected] == [newer.id, older.id]
    assert [row["score_summary"] for row in selected] == ["Prontidão: 6.0"] * 2
    assert [row["display_date"] for row in selected] == ["01/02/24", "31/01/24"]
    grouped = service.get_all_comparable_forms(**kwargs)
    assert {key: [row["id"] for row in rows] for key, rows in grouped.items()} == {
        "form1": [newer.id, older.id],
        "form2": [second_type.id],
        "form3": [],
        "form4": [],
    }
    assert grouped["form2"][0]["score_summary"] == "Total: 54"
    assert service.get_comparable_forms(form_name="form4", **kwargs) == []


def test_patient_selection_requires_a_resolved_patient_id(service_records):
    data = service_records
    data.create()
    service = ComparisonService()
    assert (
        service.get_comparable_forms(data.owner.id, "form1", is_self_evaluation=False)
        == []
    )
    assert service.get_all_comparable_forms(
        data.owner.id, is_self_evaluation=False
    ) == {
        "form1": [],
        "form2": [],
        "form3": [],
        "form4": [],
    }


@pytest.mark.parametrize(
    "invalid_kind",
    [
        "missing",
        "other_professional",
        "other_patient",
        "self_evaluation",
        "pending",
        "mixed_type",
    ],
)
def test_invalid_selection_is_excluded_without_blocking_valid_patient_comparison(
    service_records, invalid_kind
):
    data = service_records
    older = data.create(created_at=datetime(2024, 1, 31, 12), answer=1)
    newer = data.create(created_at=datetime(2024, 2, 1, 12), answer=3)
    options = {
        "other_professional": dict(person=data.other_patient, professional=data.other),
        "other_patient": dict(person=data.second_patient),
        "self_evaluation": dict(person=None),
        "pending": dict(status="pending", form_name="form2"),
        "mixed_type": dict(form_name="form2"),
    }
    invalid_id = (
        newer.id + 1000
        if invalid_kind == "missing"
        else data.create(**options[invalid_kind]).id
    )
    service = ComparisonService()
    # Deliberately unsorted IDs: the returned data must be chronological.
    selection = ([invalid_id, newer.id, older.id] if invalid_kind == 'pending'
                 else [newer.id, invalid_id, older.id])
    comparison = service.prepare_comparison_data(
        selection,
        data.owner.id,
        patient_id=data.patient.id,
        is_self_evaluation=False,
    )
    assert comparison is not None
    assert [row["id"] for row in comparison["forms"]] == [older.id, newer.id]
    assert all(row["patient_name"] == data.patient.name for row in comparison["forms"])
    assert all(row["patient_id"] == data.patient.id for row in comparison["forms"])
    assert all(row["is_self_evaluation"] is False for row in comparison["forms"])
    assert comparison["form_name"] == "form1"
    assert comparison["insights"]["overall_trend"] == "improving"
    assert comparison["comparison_chart"]["total"]["values"] == [2, 6]
    assert (
        service.prepare_comparison_data(
            [older.id, invalid_id],
            data.owner.id,
            patient_id=data.patient.id,
            is_self_evaluation=False,
        )
        is None
    )
    assert db.session.get(type(older), older.id).submission_status == "completed"
    assert db.session.get(type(newer), newer.id).submission_status == "completed"


def test_self_evaluation_comparison_rejects_patient_records_and_respects_limit(
    service_records,
):
    data = service_records
    records = [
        data.create(person=None, created_at=datetime(2024, 2, day, 12))
        for day in range(1, 6)
    ]
    service = ComparisonService()
    assert service.prepare_comparison_data([records[0].id], data.owner.id) is None
    assert service.prepare_comparison_data([records[0].id, records[0].id], data.owner.id) is None
    # Keep the first four requested IDs, then order those four chronologically.
    comparison = service.prepare_comparison_data(
        [r.id for r in reversed(records)], data.owner.id
    )
    assert [row["id"] for row in comparison["forms"]] == [r.id for r in records[1:]]
    assert all(row["is_self_evaluation"] is True for row in comparison["forms"])
    assert all(
        row["patient_name"] == data.owner.full_name for row in comparison["forms"]
    )
    patient_record = data.create()
    assert (
        service.prepare_comparison_data(
            [records[0].id, patient_record.id], data.owner.id
        )
        is None
    )
    assert (
        service.prepare_comparison_data(
            [records[0].id, records[1].id], data.owner.id, is_self_evaluation=False
        )
        is None
    )


def test_query_and_preparation_errors_are_logged_without_partial_comparisons(
    service_records, caplog
):
    data = service_records
    first, second = data.create(), data.create()
    service = ComparisonService()
    with patch.object(
        service.form_status_service,
        "query_self_evaluation_forms",
        side_effect=RuntimeError("Synthetic query failure"),
    ):
        assert service.get_comparable_forms(data.owner.id, "form1") == []
        assert service.get_all_comparable_forms(data.owner.id) == {
            "form1": [],
            "form2": [],
            "form3": [],
            "form4": [],
        }
    with patch.object(
        service.result_template_service,
        "prepare_template_vars",
        side_effect=RuntimeError("Synthetic formatting failure"),
    ):
        assert (
            service.prepare_comparison_data(
                [first.id, second.id],
                data.owner.id,
                patient_id=data.patient.id,
                is_self_evaluation=False,
            )
            is None
        )
    assert "Synthetic query failure" in caplog.text
    assert (
        "Error preparing comparison data: Synthetic formatting failure" in caplog.text
    )
    assert db.session.get(type(first), first.id) is not None
    assert db.session.get(type(second), second.id) is not None
