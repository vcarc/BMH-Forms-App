"""Dashboard filtering and output contracts; database journeys live in integration."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import call, patch

import pytest
from flask import session
from werkzeug.datastructures import MultiDict

from app.services.dashboard_filters import DashboardFilters
from app.services.dashboard_service import DashboardService

NOW = datetime(2024, 1, 16, 1, tzinfo=timezone.utc)


@pytest.fixture
def service():
    return DashboardService()


def test_dashboard_always_fetches_fresh_data_for_the_requested_professional(service):
    filters = DashboardFilters(patient_id="2")
    first = {"grouped_patients": []}
    second = {"grouped_patients": [{"name": "Updated"}]}
    with patch.object(
        service, "_fetch_dashboard_data", side_effect=[first, second]
    ) as fetch:
        assert service.get_dashboard_data(7, filters) == first
        assert service.get_dashboard_data(7, filters) == second
        assert fetch.call_args_list == [call(7, filters), call(7, filters)]


def test_empty_dashboard_keeps_filter_selections_and_form_choices(service):
    filters = DashboardFilters(
        patient_id="2", form_name="form3", date_range="week", status="pending"
    )
    with patch.object(service, "_fetch_patients", return_value=[]) as fetch:
        with patch.object(service.time_service, "get_current_local", return_value=NOW):
            result = service.get_dashboard_data(7, filters)
    fetch.assert_called_once_with(7)
    assert result["grouped_patients"] == result["patients"] == []
    assert result["selected_patient_id"] == "2"
    assert result["selected_form_name"] == "form3"
    assert result["date_range"] == "week"
    assert result["status"] == "pending"
    assert result["now"] == NOW.replace(tzinfo=None)
    assert [form["name"] for form in result["form_types"]] == [
        "form1",
        "form2",
        "form3",
        "form4",
    ]
    assert result["js_files"] == ["components/Search", "components/TabToggle"]


def test_patient_fetch_failure_is_logged_and_returns_empty(service, caplog):
    with patch("app.services.dashboard_service.Patient") as model:
        model.query.filter_by.side_effect = RuntimeError("Synthetic database error")
        assert service._fetch_patients(7) == []
    assert (
        "Error fetching patients for professional 7: Synthetic database error"
        in caplog.text
    )


def test_dashboard_failure_keeps_filters_and_reports_an_error(service, caplog):
    filters = DashboardFilters(patient_id="2", form_name="form4", status="completed")
    with patch.object(
        service, "_fetch_dashboard_data", side_effect=RuntimeError("Synthetic failure")
    ):
        result = service.get_dashboard_data(7, filters)
    assert result["grouped_patients"] == result["patients"] == []
    assert result["selected_patient_id"] == "2"
    assert result["selected_form_name"] == "form4"
    assert result["status"] == "completed"
    assert result["error"] == "Erro ao carregar dados do dashboard. Tente novamente."
    assert (
        "Error getting dashboard data for professional 7: Synthetic failure"
        in caplog.text
    )


@pytest.mark.parametrize("date_range,days", [("week", 7), ("month", 30)])
def test_rolling_date_filters_include_the_cutoff_and_exclude_older_database_dates(
    service, date_range, days
):
    cutoff = NOW - timedelta(days=days)
    with patch.object(service.time_service, "get_current_utc", return_value=NOW):
        for delta, expected in [
            (timedelta(microseconds=-1), False),
            (timedelta(0), True),
            (timedelta(microseconds=1), True),
        ]:
            for naive in (False, True):
                created = cutoff + delta
                if naive:
                    created = created.replace(tzinfo=None)
                row = {"created_at": created}
                assert service._include_by_date_filter(row, date_range) is expected, (
                    date_range,
                    delta,
                    naive,
                )
                assert (
                    row["created_at"] == created
                )  # Filtering does not rewrite stored fields.


def test_today_filter_uses_local_calendar_date_across_utc_midnight(service, app):
    with app.test_request_context():
        session["user_timezone"] = "America/Sao_Paulo"
        local_now = service.time_service.utc_to_local(NOW)
        with patch.object(service.time_service, "get_current_utc", return_value=NOW):
            with patch.object(
                service.time_service, "get_current_local", return_value=local_now
            ):
                for created, expected in [
                    (datetime(2024, 1, 15, 23), True),
                    (datetime(2024, 1, 15, 1), False),
                    (datetime(2024, 1, 16, 4), False),
                ]:
                    assert (
                        service._include_by_date_filter(
                            {"created_at": created}, "today"
                        )
                        is expected
                    )


def test_status_and_patient_filters_include_matches_and_reject_nonmatches(service):
    patients = {
        "one@example.test": SimpleNamespace(id=1),
        "two@example.test": SimpleNamespace(id=2),
    }
    for status in ("pending", "completed", "cancelled", "expired"):
        assert (
            service._include_by_status_filter({"submission_status": status}, status)
            is True
        )
        assert (
            service._include_by_status_filter({"submission_status": status}, "other")
            is False
        )
        assert (
            service._include_by_status_filter({"submission_status": status}, None)
            is True
        )
    assert service._include_by_status_filter({}, "pending") is True
    assert service._include_by_patient_filter(
        {"user_identifier": "one@example.test"}, "1", patients
    )
    assert not service._include_by_patient_filter(
        {"user_identifier": "one@example.test"}, "2", patients
    )
    assert not service._include_by_patient_filter(
        {"user_identifier": "unknown@example.test"}, "1", patients
    )
    assert service._include_by_patient_filter({}, None, patients) is True


def test_combined_filters_require_every_condition_without_mutating_input(service):
    patients = [
        SimpleNamespace(id=1, email="one@example.test"),
        SimpleNamespace(id=2, email="two@example.test"),
    ]
    common = {
        "created_at": NOW.replace(tzinfo=None),
        "submission_status": "completed",
        "user_identifier": "one@example.test",
    }
    rows = [
        dict(common),
        {**common, "submission_status": "pending"},
        {**common, "user_identifier": "two@example.test"},
        {**common, "created_at": (NOW - timedelta(days=8)).replace(tzinfo=None)},
    ]
    snapshot = [dict(row) for row in rows]
    with patch.object(service.time_service, "get_current_utc", return_value=NOW):
        filters = DashboardFilters(
            patient_id="1", form_name="form3", status="completed", date_range="week"
        )
        # Exercise the real filtering through the public pipeline. Only data
        # access and the later formatting/template boundaries are replaced.
        processed = [{"rendered": "selected result"}]
        expected = {"grouped_patients": processed}
        with (
            patch.object(
                service, "_fetch_patients", return_value=patients
            ) as fetch_patients,
            patch.object(
                service, "_fetch_form_results", return_value=rows
            ) as fetch_results,
            patch.object(
                service, "_process_results", return_value=processed
            ) as process,
            patch.object(
                service, "_prepare_template_data", return_value=expected
            ) as prepare,
        ):
            assert service.get_dashboard_data(7, filters) == expected
        fetch_patients.assert_called_once_with(7)
        fetch_results.assert_called_once_with(7, "form3")
        process.assert_called_once_with([rows[0]], patients)
        prepare.assert_called_once_with(processed, patients, filters)
        assert service._apply_filters(rows, DashboardFilters(), patients) == rows
    assert rows == snapshot


def test_status_normalization_preserves_current_and_legacy_records(service):
    for status, data, expected in [
        ("completed", None, "completed"),
        ("pending", "answers", "pending"),
        ("cancelled", "answers", "cancelled"),
        ("expired", None, "expired"),
        (None, "answers", "completed"),
        (None, None, "pending"),
        ("invalid", "answers", "pending"),
    ]:
        assert (
            service._determine_status({"submission_status": status, "form_data": data})
            == expected
        )
    for status, text in [
        ("completed", "Concluído"),
        ("pending", "Pendente"),
        ("cancelled", "Cancelado"),
        ("expired", "Expirado"),
        ("unknown", "Pendente"),
    ]:
        assert service._get_status_display_text(status) == text


def test_filter_request_round_trip_and_defaults():
    assert DashboardFilters.from_request_args(MultiDict()).to_dict() == {
        "patient_id": None,
        "form_name": None,
        "date_range": "all",
        "status": None,
    }
    values = {
        "patient_id": "2",
        "form_name": "form4",
        "date_range": "today",
        "status": "completed",
    }
    filters = DashboardFilters.from_request_args(MultiDict(values))
    assert filters.to_dict() == values
    assert filters.has_filters() is True
    assert DashboardFilters().has_filters() is False


def test_invalid_filter_values_are_normalized_and_single_valid_filters_are_detected():
    filters = DashboardFilters(
        date_range="invalid", status="invalid", form_name="invalid"
    )
    assert filters.to_dict() == {
        "patient_id": None,
        "form_name": None,
        "date_range": "all",
        "status": None,
    }
    assert filters.has_filters() is False
    for values in [
        {"patient_id": "2"},
        {"form_name": "form4"},
        {"date_range": "month"},
        {"status": "expired"},
    ]:
        assert DashboardFilters(**values).has_filters() is True


@pytest.mark.parametrize("serialized", [True, False])
def test_dashboard_scores_accept_persisted_json_and_parsed_answers(service, serialized):
    answers = {str(q): 3 for q in range(1, 33)}
    scores = service._calculate_form1_scores(
        json.dumps(answers) if serialized else answers
    )
    assert scores["subscale_means"] == {
        "precontemplation": 3,
        "contemplation": 3,
        "action": 3,
        "maintenance": 3,
    }
    assert scores["readiness_score"] == 6
    assert scores["stage"]["name"] == "Pré-Contemplação"


def test_patient_groups_keep_identity_local_dates_and_newest_first(service):
    # Deliberately interleave patients and cross a month boundary; sorting date
    # strings alphabetically would put January 31 ahead of February 1.
    def row(number, email, created, patient_id=None):
        return {
            "id": number,
            "user_identifier": email,
            "patient_id": patient_id,
            "patient_name": email.split("@")[0],
            "created_at": created,
        }

    older = row(1, "owned@example.test", datetime(2024, 1, 31, 12), 7)
    other = row(2, "legacy@example.test", datetime(2024, 2, 2, 12))
    newest = row(3, "owned@example.test", datetime(2024, 2, 1, 12), 7)
    same_day = row(4, "owned@example.test", datetime(2024, 2, 1, 10), 7)
    source = [older, other, newest, same_day]
    groups = service._group_results_by_patient(source)
    assert [group["id"] for group in groups] == ["legacy@example.test", 7]
    assert [test["id"] for test in groups[1]["tests"]] == [3, 4, 1]
    assert groups[1]["sorted_dates"] == ["01/02/2024", "31/01/2024"]
    assert [test["id"] for test in groups[1]["tests_by_date"]["01/02/2024"]] == [3, 4]
    assert groups[1]["last_activity"] == newest["created_at"]
    assert [test["id"] for test in source] == [1, 2, 3, 4]
    assert service._group_results_by_patient([]) == []


def test_processed_patient_results_keep_source_data_and_handle_missing_patient(service):
    patients = [SimpleNamespace(id=1, email="owned@example.test", name="Owned patient")]
    rows = [
        {
            "form_name": "form1",
            "form_data": json.dumps({str(q): 3 for q in range(1, 33)}),
            "user_identifier": "owned@example.test",
            "submission_status": "completed",
        },
        {
            "form_name": "form2",
            "form_data": None,
            "user_identifier": "legacy@example.test",
            "submission_status": "pending",
        },
    ]
    snapshot = [dict(row) for row in rows]
    result = service._process_results(rows, patients)
    assert [row["patient_name"] for row in result] == [
        "Owned patient",
        "legacy@example.test",
    ]
    assert [row["status_display"] for row in result] == ["Concluído", "Pendente"]
    assert result[0]["score_data"]["readiness_score"] == 6
    assert result[1]["score_data"] is None
    assert rows == snapshot
    assert all(output is not original for output, original in zip(result, rows))


def test_malformed_history_and_failed_presentation_are_logged_without_rewriting_data(
    service, caplog
):
    rows = [
        {
            "user_identifier": "legacy@example.test",
            "patient_name": "Legacy",
            "created_at": None,
        }
    ]
    assert service._group_results_by_patient(rows) == []
    assert "Error grouping results by patient" in caplog.text
    assert rows[0]["created_at"] is None
    with patch.object(
        service.result_template_service,
        "get_form_display_name",
        side_effect=RuntimeError("Synthetic display failure"),
    ):
        assert service._process_results([{"form_name": "form1"}], []) == [
            {"form_name": "form1"}
        ]
    assert "Error processing results: Synthetic display failure" in caplog.text
    assert service._calculate_form1_scores("{broken-json") is None
    assert "Error calculating form1 scores" in caplog.text
