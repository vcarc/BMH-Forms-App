"""Actual queries and history presentation; pure filtering is tested in unit/services."""

from datetime import datetime
from unittest.mock import patch

import pytest

from app.extensions import db
from app.services.dashboard_filters import DashboardFilters
from app.services.dashboard_service import DashboardService


def test_dashboard_selects_owned_patient_results_and_form_type(service_records):
    data = service_records
    older = data.create(created_at=datetime(2024, 1, 31, 12))
    latest = data.create(created_at=datetime(2024, 2, 1, 12))
    wrong_type = data.create(form_name="form2")
    data.create(person=None)
    foreign = data.create(person=data.other_patient, professional=data.other)
    service = DashboardService()

    snapshot = service.get_dashboard_data(
        data.owner.id, DashboardFilters(form_name="form1")
    )
    assert [p["name"] for p in snapshot["grouped_patients"]] == [data.patient.name]
    group = snapshot["grouped_patients"][0]
    assert group["id"] == data.patient.id
    assert {row["id"] for row in group["tests"]} == {latest.id, older.id}
    assert group["sorted_dates"] == ["01/02/2024", "31/01/2024"]
    assert snapshot["patients"] == [
        {"id": str(data.patient.id), "name": data.patient.name},
        {"id": str(data.second_patient.id), "name": data.second_patient.name},
    ]
    selected = service._fetch_form_results(data.owner.id, "form1")
    assert [row["id"] for row in selected] == [latest.id, older.id]
    assert all("form_token" not in row for row in selected)
    assert all(row["patient_id"] == data.patient.id for row in selected)
    assert {row["id"] for row in service._fetch_form_results(data.owner.id)} == {
        older.id,
        latest.id,
        wrong_type.id,
    }
    assert foreign.id not in {row["id"] for row in selected}


@pytest.mark.parametrize("name", ["Named professional", ""])
def test_personal_history_preserves_valid_statuses_tokens_and_owner_name(
    service_records, name
):
    data = service_records
    data.owner.full_name = name
    db.session.commit()
    records = [
        data.create(
            person=None, status="completed", created_at=datetime(2024, 1, 31, 12)
        ),
        data.create(
            person=None,
            form_name="form2",
            status="pending",
            answers=False,
            created_at=datetime(2024, 2, 1, 12),
        ),
        data.create(
            person=None,
            form_name="form3",
            status="cancelled",
            answers=False,
            created_at=datetime(2024, 2, 1, 13),
        ),
    ]
    data.create(person=None, status="expired")
    data.create()
    data.create(person=None, professional=data.other)
    service = DashboardService()
    history = service.get_personal_results(data.owner.id)
    assert history["name"] == (name or "Você")
    assert [row["id"] for row in history["tests"]] == [
        records[2].id,
        records[1].id,
        records[0].id,
    ]
    assert history["sorted_dates"] == ["01/02/2024", "31/01/2024"]
    assert [row["status"] for row in history["tests"]] == [
        "cancelled",
        "pending",
        "completed",
    ]
    assert {row["form_token"] for row in history["tests"]} == {
        row.form_token for row in records
    }
    assert all(row["patient_name"] == (name or "Você") for row in history["tests"])
    assert history["tests"][-1]["score_data"]["readiness_score"] == 6
    assert service.get_personal_results(data.other.id + 1000) is None
    assert service._group_personal_results_by_date([], data.owner.id) is None
    assert [db.session.get(type(row), row.id).submission_status for row in records] == [
        "completed",
        "pending",
        "cancelled",
    ]


def test_database_errors_return_safe_results_and_are_logged(service_records, caplog):
    data = service_records
    service = DashboardService()
    with patch.object(
        db.session, "query", side_effect=RuntimeError("Synthetic unavailable database")
    ):
        assert service._fetch_form_results(data.owner.id) == []
    with patch(
        "app.services.dashboard_service.FormStatusService.query_self_evaluation_forms",
        side_effect=RuntimeError("Synthetic unavailable database"),
    ):
        assert service.get_personal_results(data.owner.id) is None
    assert "Error fetching form results: Synthetic unavailable database" in caplog.text
    assert (
        "Error fetching personal results: Synthetic unavailable database" in caplog.text
    )
