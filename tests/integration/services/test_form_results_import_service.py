"""
Integration tests for form-result import behavior.
Tests dry-run validation with minimal CSV (no DB writes), duplicate detection, and confirm skips.
"""

import pytest
from io import StringIO
from datetime import datetime
from unittest.mock import patch

from app import db
from app.models import FormResult, Patient, UserResponse
from app.services.form_results_import_service import (
    run_import,
    _normalize_name,
    _parse_brazil_timestamp,
    _validate_form_answers,
    to_validation_session,
    to_last_import_session,
)


def _minimal_csv_row(professional_email: str, patient_email: str, timestamp: str = "01/01/2025 12:00:00", name: str = "Test Patient"):
    """Build one CSV row: 4 meta + 32 form1 + 18 form2 + 66 form3 + 21 form4 = 141 cols (semicolon)."""
    meta = [timestamp, professional_email, name, patient_email]
    form1 = ["1"] * 32   # 1-5 valid
    form2 = ["1"] * 18
    form3 = ["0"] * 66   # 0-4 valid
    form4 = ["0"] * 21   # 0-3 valid
    return ";".join(meta + form1 + form2 + form3 + form4)


def _csv_with_header(*rows):
    """Build CSV with a simple header row and given data rows (semicolon)."""
    header = "Data;Chave;Nome;Email;" + ";".join([f"F1_{i}" for i in range(32)]) + ";" + ";".join([f"F2_{i}" for i in range(18)]) + ";" + ";".join([f"F3_{i}" for i in range(66)]) + ";" + ";".join([f"F4_{i}" for i in range(21)])
    return header + "\n" + "\n".join(rows)


class TestFormResultsImportService:
    """Test run_import with dry_run=True."""

    def test_run_import_empty_file_returns_no_errors(self, app_context):
        """Empty or header-only CSV should return no exception and zero counts."""
        content = "Col0;Col1;Col2;Col3\n"  # header only
        stream = StringIO(content)
        result = run_import(stream, dry_run=True)
        assert result["errors"] == []
        assert result["rows_processed"] == 0
        assert result["forms_imported"] == 0
        assert not stream.closed
        stream.seek(0)
        assert run_import(stream, dry_run=True) == result

    def test_run_import_valid_row_with_existing_professional_no_errors(self, app_context, confirmed_user):
        row = _minimal_csv_row(confirmed_user.email, "patient@example.test")
        result = run_import(StringIO(_csv_with_header(row)), dry_run=True)
        assert result["errors"] == []
        assert result["rows_processed"] == 1
        assert result["rows_skipped"] == 0
        assert result["forms_imported"] == 4
        assert Patient.query.count() == 0
        assert FormResult.query.count() == 0
        assert UserResponse.query.count() == 0

    def test_run_import_short_row_padded_no_index_error(self, app_context, confirmed_user):
        """Row with fewer than 141 columns is padded; should not raise IndexError."""
        header = "Data;Chave;Nome;Email\n"
        # Only 4 columns + a few form1 values
        short_row = f"01/01/2025 12:00:00;{confirmed_user.email};Patient;patient@example.test;1;2;3;4;5"
        content = header + short_row + "\n"
        stream = StringIO(content)
        result = run_import(stream, dry_run=True)
        # Incomplete answers must not create a form result.
        assert result["errors"] == [], f"Expected no errors but got: {result['errors']!r}"
        assert result["rows_skipped"] == 1
        assert result["rows_processed"] == 0
        assert result["forms_imported"] == 0
        assert FormResult.query.count() == 0

    def test_dry_run_shows_already_imported_when_result_exists_same_day(self, app_context, confirmed_user):
        """When a FormResult already exists for same professional/patient/form/date, dry run logs 'já importados' and forms_imported excludes them."""
        from app import db
        # Use a date the CSV will parse to the same calendar day (15/06/2025 -> 2025-06-15)
        same_day = datetime(2025, 6, 15, 12, 0, 0)
        for form_name in ("form1", "form2", "form3", "form4"):
            existing = FormResult(
                form_name=form_name,
                user_identifier="patient@example.com",
                professional_id=str(confirmed_user.id),
                patient_id=None,
                submission_status="completed",
                result_data="{}",
                created_at=same_day,
                form_token=f"dummy-{form_name}",
            )
            db.session.add(existing)
        db.session.commit()
        row = _minimal_csv_row(
            confirmed_user.email,
            "patient@example.com",
            timestamp="15/06/2025 10:00:00",
            name="Test Patient",
        )
        content = _csv_with_header(row)
        result = run_import(StringIO(content), dry_run=True)
        log_text = "\n".join(result.get("log_lines", []))
        assert "já importados" in log_text or "seriam ignorados" in log_text
        assert result["forms_imported"] == 0
        assert result["errors"] == []

    def test_confirm_skips_duplicate_same_person_professional_form_day(self, app_context, confirmed_user):
        """Running import twice (confirm): second run imports 0 forms for the same row (duplicate skipped)."""
        row = _minimal_csv_row(
            confirmed_user.email,
            confirmed_user.email,
            timestamp="20/06/2025 14:00:00",
            name=confirmed_user.full_name,
        )
        content = _csv_with_header(row)
        # First run: should import 4 forms (self-eval)
        r1 = run_import(StringIO(content), dry_run=False)
        assert r1["forms_imported"] == 4, r1.get("log_lines", [])
        # Second run: same data, should skip all as duplicate
        r2 = run_import(StringIO(content), dry_run=False)
        log_text = "\n".join(r2.get("log_lines", []))
        assert r2["forms_imported"] == 0
        assert "já importado" in log_text or "ignorado" in log_text


class TestFormResultsImportPatientMatching:
    """Patient resolution: by email first, then by name; never create duplicate when same name exists."""

    def test_patient_found_by_email_does_not_create_duplicate(self, app_context, confirmed_user):
        """When CSV has same professional + same patient email as existing patient, use that patient; do not create another."""
        existing = Patient(
            name="Existing Test Patient",
            email="existing@test.example.com",
            professional_id=confirmed_user.id,
        )
        db.session.add(existing)
        db.session.commit()
        count_before = Patient.query.filter_by(professional_id=confirmed_user.id).count()

        row = _minimal_csv_row(
            confirmed_user.email,
            "existing@test.example.com",
            timestamp="01/07/2025 12:00:00",
            name="Existing Test Patient",
        )
        content = _csv_with_header(row)
        result = run_import(StringIO(content), dry_run=False)

        count_after = Patient.query.filter_by(professional_id=confirmed_user.id).count()
        assert count_after == count_before, "Should not create a new patient when matching by email"
        assert result["errors"] == []
        assert result["forms_imported"] == 4

    def test_patient_found_by_name_different_email_uses_existing_no_duplicate(self, app_context, confirmed_user):
        """When patient exists with same normalized name but CSV has different email, use existing patient and log it; do not create duplicate."""
        existing = Patient(
            name="Test Patient A",
            email="patient_a@test.example.com",
            professional_id=confirmed_user.id,
        )
        db.session.add(existing)
        db.session.commit()
        patient_id_before = existing.id
        count_before = Patient.query.filter_by(professional_id=confirmed_user.id).count()

        # CSV: same professional, same name, but different email (respondent used another address in file)
        row = _minimal_csv_row(
            confirmed_user.email,
            "patient_a_other@test.example.com",
            timestamp="02/07/2025 10:00:00",
            name="TEST   Patient A",
        )
        content = _csv_with_header(row)
        result = run_import(StringIO(content), dry_run=False)

        log_text = "\n".join(result.get("log_lines", []))
        assert "já cadastrado com outro e-mail" in log_text or "usando registro existente" in log_text
        count_after = Patient.query.filter_by(professional_id=confirmed_user.id).count()
        assert count_after == count_before, "Should not create a new patient when matching by name (different email)"
        assert result["errors"] == []
        assert result["forms_imported"] == 4
        # FormResults should be linked to the existing patient
        fr = FormResult.query.filter_by(professional_id=str(confirmed_user.id)).order_by(FormResult.id.desc()).first()
        assert fr is not None
        assert fr.patient_id == patient_id_before

    def test_patient_matching_is_scoped_to_professional(self, app_context, confirmed_user, sample_user):
        foreign = Patient(name="New Test Patient", email="newpatient@test.example.com",
                          professional_id=sample_user.id)
        db.session.add(foreign)
        db.session.commit()
        foreign_id = foreign.id
        count_before = Patient.query.filter_by(professional_id=confirmed_user.id).count()

        row = _minimal_csv_row(
            confirmed_user.email,
            "newpatient@test.example.com",
            timestamp="04/07/2025 11:00:00",
            name="New Test Patient",
        )
        content = _csv_with_header(row)
        result = run_import(StringIO(content), dry_run=False)

        count_after = Patient.query.filter_by(professional_id=confirmed_user.id).count()
        assert count_after == count_before + 1
        new_patient = Patient.query.filter_by(
            professional_id=confirmed_user.id,
            email="newpatient@test.example.com",
        ).first()
        assert new_patient is not None
        assert new_patient.name == "New Test Patient"
        assert new_patient.id != foreign_id
        assert db.session.get(Patient, foreign_id).professional_id == sample_user.id
        assert {form.patient_id for form in FormResult.query.all()} == {new_patient.id}
        assert result["forms_imported"] == 4

    def test_same_patient_different_email_same_date_not_imported_twice(self, app_context, confirmed_user):
        """Same patient (matched by name), different email in CSV, same date/time: forms must not be imported again (duplicate by patient_id)."""
        existing = Patient(
            name="Same Person",
            email="first@test.example.com",
            professional_id=confirmed_user.id,
        )
        db.session.add(existing)
        db.session.commit()
        ts = "05/07/2025 12:00:00"

        # First import: with registered email
        row1 = _minimal_csv_row(confirmed_user.email, "first@test.example.com", timestamp=ts, name="Same Person")
        content1 = _csv_with_header(row1)
        r1 = run_import(StringIO(content1), dry_run=False)
        assert r1["forms_imported"] == 4, r1.get("log_lines", [])

        # Second import: same name (matches same patient), different email, same date/time → must skip all
        row2 = _minimal_csv_row(confirmed_user.email, "second@test.example.com", timestamp=ts, name="Same Person")
        content2 = _csv_with_header(row2)
        r2 = run_import(StringIO(content2), dry_run=False)
        log_text = "\n".join(r2.get("log_lines", []))
        assert r2["forms_imported"] == 0, f"Expected 0 forms (duplicate); got {r2['forms_imported']}. Logs: {log_text}"
        assert "já importado" in log_text or "ignorado" in log_text
        # Still only 1 FormResult per form (from first import), no extra from second
        count_form1 = FormResult.query.filter_by(professional_id=str(confirmed_user.id), form_name="form1").count()
        assert count_form1 == 1, "Should have exactly one form1 result (first import); second import must not add duplicate"


class TestFormResultsImportServiceHelpers:
    """Unit tests for pure helper functions."""

    def test_normalize_name(self):
        for original, expected in [
            (None, ''), ('', ''), ('   ', ''),
            ('SYNTHETIC PATIENT', 'Synthetic Patient'),
            ('  PACIENTE   DE TESTE ', 'Paciente de Teste'),
        ]:
            assert _normalize_name(original) == expected

    def test_parse_brazil_timestamp_returns_naive_utc(self):
        for original, expected in [
            ('15/06/2025 14:30:00', datetime(2025, 6, 15, 17, 30)),
            ('01/01/2025', datetime(2025, 1, 1, 3)),
            ('15/06/2025 23:30:00', datetime(2025, 6, 16, 2, 30)),
            ('15/12/2018 14:30:00', datetime(2018, 12, 15, 16, 30)),
            ('', None), ('not-a-date', None), ('   ', None),
        ]:
            assert _parse_brazil_timestamp(original) == expected

    def test_answer_columns_and_ranges_for_each_form(self):
        for form, start, count, minimum, maximum in [
            ('form1', 4, 32, 1, 5), ('form2', 36, 18, 1, 5),
            ('form3', 54, 66, 0, 4), ('form4', 120, 21, 0, 3),
        ]:
            row = [''] * 141
            row[start:start + count] = [str(minimum if q % 2 else maximum) for q in range(count)]
            valid, answers = _validate_form_answers(row, form)
            assert valid is True, form
            assert answers == {str(q + 1): row[start + q] for q in range(count)}, form
            for invalid in (str(minimum - 1), str(maximum + 1), '', 'invalid'):
                row[start] = invalid
                valid, answers = _validate_form_answers(row, form)
                assert valid is False, (form, invalid)
                assert '1' not in answers, (form, invalid)

    def test_to_validation_session(self):
        result = {
            "rows_processed": 10,
            "rows_skipped": 2,
            "forms_imported": 8,
            "log_lines": ["a", "b"],
            "errors": [],
        }
        out = to_validation_session(result)
        assert out["rows_processed"] == 10
        assert out["rows_skipped"] == 2
        assert out["forms_imported"] == 8
        assert out["log_lines"] == ["a", "b"]
        assert out["errors"] == []

    def test_to_last_import_session(self):
        result = {"rows_processed": 5, "rows_skipped": 0, "forms_imported": 5, "log_lines": [], "errors": []}
        out = to_last_import_session(result, "2025-01-01T12:00:00")
        assert out["timestamp"] == "2025-01-01T12:00:00"
        assert out["rows_processed"] == 5
        assert out["forms_imported"] == 5


def test_failed_commit_rolls_back_patient_forms_and_answers(app_context, confirmed_user):
    row = _minimal_csv_row(confirmed_user.email, 'rollback@example.test')
    with patch.object(db.session, 'commit', side_effect=RuntimeError('Synthetic commit failure')) as commit:
        result = run_import(StringIO(_csv_with_header(row)), dry_run=False)
    commit.assert_called_once()
    assert result['errors'] == ['Não foi possível concluir a importação. Tente novamente.']
    assert Patient.query.count() == 0
    assert FormResult.query.count() == 0
    assert UserResponse.query.count() == 0
