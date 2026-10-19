"""Deterministic time contracts: conversion, expiry and timezone precedence."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import pytz
from flask import session

from app.services.time_service import TimeService

NOW = datetime(2024, 1, 15, 12, 30, 45, tzinfo=timezone.utc)


def test_current_utc_uses_an_aware_utc_clock():
    with patch("app.services.time_service.datetime") as clock:
        clock.now.return_value = NOW
        assert TimeService.get_current_utc() == NOW
        clock.now.assert_called_once_with(timezone.utc)


def test_naive_database_conversion_preserves_utc_fields_and_none():
    naive = NOW.replace(tzinfo=None)
    assert TimeService.to_naive_utc(None) is None
    assert TimeService.to_naive_utc(NOW) == naive
    assert TimeService.to_naive_utc(naive) == naive


def test_current_local_uses_the_detected_timezone(app):
    for zone in ("America/Sao_Paulo", "Europe/London"):
        with app.test_request_context():
            session["user_timezone"] = zone
            with patch("app.services.time_service.datetime") as clock:
                clock.now.return_value = NOW.astimezone(pytz.timezone(zone))
                assert TimeService.get_current_local().isoformat() == (
                    "2024-01-15T09:30:45-03:00"
                    if zone == "America/Sao_Paulo"
                    else "2024-01-15T12:30:45+00:00"
                )
                clock.now.assert_called_once_with(pytz.timezone(zone))


def test_utc_conversion_preserves_date_and_handles_dst_and_naive_input():
    cases = [
        (
            datetime(2024, 1, 15, 1, tzinfo=timezone.utc),
            "America/Sao_Paulo",
            "2024-01-14T22:00:00-03:00",
        ),
        (
            datetime(2024, 1, 15, 12, tzinfo=timezone.utc),
            "America/New_York",
            "2024-01-15T07:00:00-05:00",
        ),
        (
            datetime(2024, 7, 15, 12, tzinfo=timezone.utc),
            "America/New_York",
            "2024-07-15T08:00:00-04:00",
        ),
    ]
    for value, zone, expected in cases:
        assert TimeService.utc_to_local(value, zone).isoformat() == expected
        assert (
            TimeService.utc_to_local(value.replace(tzinfo=None), zone).isoformat()
            == expected
        )
    assert TimeService.utc_to_local(None) is None


def test_utc_conversion_uses_session_preference_unless_target_is_explicit(app):
    with app.test_request_context():
        session["user_timezone"] = "America/Sao_Paulo"
        assert TimeService.utc_to_local(NOW).isoformat() == "2024-01-15T09:30:45-03:00"
        assert (
            TimeService.utc_to_local(NOW, "Europe/London").isoformat()
            == "2024-01-15T12:30:45+00:00"
        )


def test_all_display_formats_use_actual_timezone_conversion(app):
    expected = {
        "date": "15/01/24",
        "date-full": "15/01/2024",
        "time": "09:30",
        "datetime": "15/01/24 às 09:30",
        "datetime-full": "15/01/2024 09:30",
        "unknown": "15/01/24 às 09:30",
    }
    with app.test_request_context():
        session["user_timezone"] = "America/Sao_Paulo"
        for format_type, text in expected.items():
            assert TimeService.format_datetime(NOW, format_type) == text, format_type
        assert TimeService.format_datetime(NOW) == "15/01/24 às 09:30"
    assert TimeService.format_datetime(None) == "Data indisponível"


@pytest.mark.parametrize(
    "representation", ["aware_utc", "naive_utc", "aware_other_zone"]
)
def test_expiry_boundary_and_countdown_are_exact(representation):
    # Equality preserves the existing expiry contract: expired only AFTER the
    # deadline; the displayed countdown is already zero AT the deadline.
    for hours in (24, 3, 168):
        for delta, expired, remaining in [
            (timedelta(microseconds=-1), False, timedelta(microseconds=1)),
            (timedelta(0), False, timedelta(0)),
            (timedelta(microseconds=1), True, timedelta(0)),
        ]:
            created = NOW - timedelta(hours=hours) - delta
            if representation == "naive_utc":
                created = created.replace(tzinfo=None)
            elif representation == "aware_other_zone":
                created = created.astimezone(pytz.timezone("America/New_York"))
            with patch.object(TimeService, "get_current_utc", return_value=NOW):
                assert TimeService.is_form_expired(created, hours=hours) is expired, (
                    hours,
                    delta,
                )
                assert (
                    TimeService.get_time_until_expiry(created, hours=hours) == remaining
                ), (hours, delta)
                if hours == 24:
                    assert TimeService.is_form_expired(created) is expired
                    assert TimeService.get_time_until_expiry(created) == remaining


def test_missing_creation_time_is_unusable_and_has_no_countdown():
    assert TimeService.is_form_expired(None) is True
    assert TimeService.get_time_until_expiry(None) is None


def test_countdown_retains_exact_positive_duration():
    with patch.object(TimeService, "get_current_utc", return_value=NOW):
        assert TimeService.get_time_until_expiry(
            NOW - timedelta(hours=12)
        ) == timedelta(hours=12)


def test_timezone_sources_follow_priority_with_conflicting_values(app):
    cases = [
        (
            {"user_timezone": "Europe/London", "user_timezone_offset": -480},
            {"X-Timezone": "America/New_York", "X-Timezone-Offset": "-180"},
            "Europe/London",
        ),
        (
            {"user_timezone_offset": -480},
            {"X-Timezone": "Europe/London", "X-Timezone-Offset": "-180"},
            "Europe/London",
        ),
        (
            {"user_timezone_offset": -480},
            {"X-Timezone-Offset": "-180"},
            "America/Los_Angeles",
        ),
        ({}, {"X-Timezone-Offset": "-180"}, "America/Sao_Paulo"),
    ]
    for stored, headers, expected in cases:
        with app.test_request_context(headers=headers):
            session.update(stored)
            assert TimeService._get_user_timezone() == expected


def test_supported_offset_mappings_work_from_session_and_headers(app):
    expected = {
        0: "UTC",
        180: "Europe/Moscow",
        120: "Europe/Berlin",
        -180: "America/Sao_Paulo",
        -300: "America/New_York",
        -480: "America/Los_Angeles",
    }
    for offset, zone in expected.items():
        with app.test_request_context():
            session["user_timezone_offset"] = offset
            assert TimeService._get_user_timezone() == zone
        with app.test_request_context(headers={"X-Timezone-Offset": str(offset)}):
            assert TimeService._get_user_timezone() == zone


def test_timezone_fallback_handles_invalid_headers_offsets_and_no_request(app):
    for stored, headers in [
        ({}, {}),
        ({"user_timezone_offset": 999}, {}),
        ({}, {"X-Timezone": "Invalid/Zone", "X-Timezone-Offset": "bad"}),
        ({}, {"X-Timezone-Offset": "999"}),
    ]:
        with app.test_request_context(headers=headers):
            session.update(stored)
            assert TimeService._get_user_timezone() == "America/Sao_Paulo"
    # Real request-context absence, rather than an unconfigured MagicMock.
    assert TimeService._get_user_timezone() == "America/Sao_Paulo"


def test_timezone_detection_can_use_valid_header_when_session_fails(app):
    with app.test_request_context(headers={"X-Timezone": "Europe/London"}):
        with patch("app.services.time_service.session") as stored:
            stored.__contains__.side_effect = RuntimeError("Session error")
            assert TimeService._get_user_timezone() == "Europe/London"


def test_set_timezone_accepts_valid_value_and_rejects_invalid_without_overwrite(app):
    with app.test_request_context():
        assert TimeService.set_user_timezone("Europe/London") is True
        assert session["user_timezone"] == "Europe/London"
        assert TimeService.set_user_timezone("Invalid/Timezone") is False
        assert session["user_timezone"] == "Europe/London"


def test_set_timezone_reports_failed_session_write():
    stored = MagicMock()
    stored.__setitem__.side_effect = RuntimeError("Session error")
    with patch("app.services.time_service.session", stored):
        assert TimeService.set_user_timezone("Europe/London") is False


def test_relative_dates_use_local_calendar_days_across_midnight(app):
    # UTC January 16 is still January 15 in São Paulo.
    now = datetime(2024, 1, 16, 1, tzinfo=timezone.utc)
    with app.test_request_context():
        session["user_timezone"] = "America/Sao_Paulo"
        with patch.object(
            TimeService, "get_current_local", return_value=TimeService.utc_to_local(now)
        ):
            for value, expected in [
                (datetime(2024, 1, 15, 23, tzinfo=timezone.utc), "Hoje"),
                (datetime(2024, 1, 15, 1, tzinfo=timezone.utc), "Ontem"),
                (datetime(2024, 1, 16, 12, tzinfo=timezone.utc), "Amanhã"),
                (datetime(2024, 1, 18, 12, tzinfo=timezone.utc), "Em 3 dias"),
                (datetime(2024, 1, 10, 12, tzinfo=timezone.utc), "5 dias atrás"),
            ]:
                assert TimeService.get_relative_time(value) == expected
    assert TimeService.get_relative_time(None) == "Data indisponível"
