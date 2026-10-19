"""
Unit tests for CLI commands.
Tests all CLI command functionality including data import, user management, and cleanup operations.
"""

import pytest
import tempfile
import os
import pandas as pd
from unittest.mock import patch, MagicMock, mock_open
from click.testing import CliRunner
from app.commands import (
    import_cvs_members_command,
    list_cvs_members_command,
    make_admin_command,
    list_admins_command,
    cleanup_duplicate_forms_command,
    expire_forms_command,
    cleanup_tokens_command,
    cleanup_security_attempts_command,
    list_scheduler_jobs_command,
    run_scheduler_job_command,
    migrate_patient_ids_command
)
from app.models import CVSMember, User, FormResult, EmailVerificationToken, PasswordResetToken, SecurityAttempt, Patient
from app.extensions import db


class TestCLICommands:
    """Test cases for CLI commands."""

    def setup_method(self):
        """Set up test fixtures."""
        self.runner = CliRunner()

    def test_import_cvs_members_csv_success(self, app_context):
        """Test successful CSV import."""
        # Create temporary CSV file
        csv_content = "CPF,Nome,ID DAV\n123.456.789-01,João Silva,DAV001\n987.654.321-00,Maria Santos,DAV002"

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            temp_file = f.name

        try:
            # Run command
            result = self.runner.invoke(import_cvs_members_command, [temp_file])

            assert result.exit_code == 0
            assert "Added: 2" in result.output
            assert "Updated: 0" in result.output
            assert "Skipped: 0" in result.output

            # Verify data was imported
            members = CVSMember.query.all()
            assert len(members) == 2

            # Check specific members
            joao = CVSMember.query.filter_by(cpf="123.456.789-01").first()
            assert joao is not None
            assert joao.full_name == "João Silva"
            assert joao.id_dav == "DAV001"

            maria = CVSMember.query.filter_by(cpf="987.654.321-00").first()
            assert maria is not None
            assert maria.full_name == "Maria Santos"
            assert maria.id_dav == "DAV002"

        finally:
            os.unlink(temp_file)

    def test_import_cvs_members_excel_success(self, app_context):
        """Test successful Excel import."""
        # Create temporary Excel file
        data = {
            'CPF': ['123.456.789-01', '987.654.321-00'],
            'Nome': ['João Silva', 'Maria Santos'],
            'ID DAV': ['DAV001', 'DAV002']
        }
        df = pd.DataFrame(data)

        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as f:
            df.to_excel(f.name, sheet_name='Usuários Ativos', index=False)
            temp_file = f.name

        try:
            # Run command
            result = self.runner.invoke(import_cvs_members_command, [temp_file])

            assert result.exit_code == 0
            assert "Added: 2" in result.output

            # Verify data was imported
            members = CVSMember.query.all()
            assert len(members) == 2

        finally:
            os.unlink(temp_file)

    def test_import_cvs_members_update_existing(self, app_context):
        """Test updating existing members."""
        # Create existing member
        existing_member = CVSMember(
            cpf="123.456.789-01",
            full_name="João Silva Old",
            id_dav="DAV001"
        )
        db.session.add(existing_member)
        db.session.commit()

        # Create CSV with updated data
        csv_content = "CPF,Nome,ID DAV\n123.456.789-01,João Silva Updated,DAV001"

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            temp_file = f.name

        try:
            # Run command
            result = self.runner.invoke(import_cvs_members_command, [temp_file])

            assert result.exit_code == 0
            assert "Added: 0" in result.output
            assert "Updated: 1" in result.output

            # Verify member was updated
            updated_member = CVSMember.query.filter_by(cpf="123.456.789-01").first()
            assert updated_member.full_name == "João Silva Updated"

        finally:
            os.unlink(temp_file)

    def test_import_cvs_members_invalid_cpf(self, app_context):
        """Test import with invalid CPF."""
        csv_content = "CPF,Nome,ID DAV\n123.456.789,João Silva,DAV001\n987.654.321-00,Maria Santos,DAV002"

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            temp_file = f.name

        try:
            # Run command
            result = self.runner.invoke(import_cvs_members_command, [temp_file])

            assert result.exit_code == 0
            assert "Added: 1" in result.output
            assert "Skipped: 1" in result.output
            assert "CPF inválido" in result.output

        finally:
            os.unlink(temp_file)

    def test_import_cvs_members_missing_columns(self, app_context):
        """Test import with missing required columns."""
        csv_content = "CPF,ID DAV\n123.456.789-01,DAV001"

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            temp_file = f.name

        try:
            # Run command
            result = self.runner.invoke(import_cvs_members_command, [temp_file])

            assert result.exit_code != 0
            assert "Required columns 'CPF' and 'Nome' not found" in result.output

        finally:
            os.unlink(temp_file)

    def test_import_cvs_members_nonexistent_file(self, app_context):
        """Test import with nonexistent file."""
        result = self.runner.invoke(import_cvs_members_command, ["nonexistent.csv"])

        assert result.exit_code != 0

    def test_list_cvs_members_success(self, app_context):
        """Test listing CVS members."""
        # Create test members
        members = [
            CVSMember(cpf="111.111.111-11", full_name="Member One", id_dav="DAV001"),
            CVSMember(cpf="222.222.222-22", full_name="Member Two", id_dav="DAV002"),
            CVSMember(cpf="333.333.333-33", full_name="Member Three", id_dav="DAV003")
        ]

        for member in members:
            db.session.add(member)
        db.session.commit()

        # Run command
        result = self.runner.invoke(list_cvs_members_command, ["--limit", "2"])

        assert result.exit_code == 0
        assert "Showing 2 CVS members:" in result.output
        assert "Member One" in result.output
        assert "Member Two" in result.output
        assert "Member Three" not in result.output

    def test_list_cvs_members_empty(self, app_context):
        """Test listing CVS members when none exist."""
        result = self.runner.invoke(list_cvs_members_command)

        assert result.exit_code == 0
        assert "No CVS members found" in result.output

    def test_make_admin_success(self, app_context, confirmed_user):
        """Test making a user admin."""
        # Run command
        result = self.runner.invoke(make_admin_command, [confirmed_user.email])

        assert result.exit_code == 0
        assert f"User {confirmed_user.email} is now an admin" in result.output

        # Verify user is now admin
        db.session.refresh(confirmed_user)
        assert confirmed_user.is_admin == True

    def test_make_admin_nonexistent_user(self, app_context):
        """Test making nonexistent user admin."""
        result = self.runner.invoke(make_admin_command, ["nonexistent@example.com"])

        assert result.exit_code != 0
        assert "User with email nonexistent@example.com not found" in result.output

    def test_list_admins_success(self, app_context):
        """Test listing admin users."""
        # Create admin users
        admin1 = User(
            email="admin1@example.com",
            cpf="111.111.111-11",
            full_name="Admin One"
        )
        admin1.set_password("AdminPass123!")
        admin1.is_admin = True

        admin2 = User(
            email="admin2@example.com",
            cpf="222.222.222-22",
            full_name="Admin Two"
        )
        admin2.set_password("AdminPass123!")
        admin2.is_admin = True

        # Create regular user
        regular_user = User(
            email="regular@example.com",
            cpf="333.333.333-33",
            full_name="Regular User"
        )
        regular_user.set_password("RegularPass123!")

        db.session.add_all([admin1, admin2, regular_user])
        db.session.commit()

        # Run command
        result = self.runner.invoke(list_admins_command)

        assert result.exit_code == 0
        assert "Admin users:" in result.output
        assert "admin1@example.com (Admin One)" in result.output
        assert "admin2@example.com (Admin Two)" in result.output
        assert "regular@example.com" not in result.output

    def test_list_admins_empty(self, app_context):
        """Test listing admins when none exist."""
        result = self.runner.invoke(list_admins_command)

        assert result.exit_code == 0
        assert "No admin users found" in result.output

    def test_cleanup_duplicate_forms_success(self, app_context, confirmed_user):
        """Test cleanup of duplicate forms."""
        # Create duplicate forms
        form1 = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="completed",
            created_at=db.func.now()
        )

        form2 = FormResult(
            form_name="form1",
            user_identifier="test@example.com",
            professional_id=str(confirmed_user.id),
            submission_status="pending",
            created_at=db.func.now()
        )

        db.session.add_all([form1, form2])
        db.session.commit()

        # Run command
        result = self.runner.invoke(cleanup_duplicate_forms_command)

        assert result.exit_code == 0
        assert "Total duplicates removed: 1" in result.output

        # Verify one form was removed
        remaining_forms = FormResult.query.filter_by(
            user_identifier="test@example.com",
            form_name="form1",
            professional_id=str(confirmed_user.id)
        ).all()
        assert len(remaining_forms) == 1

    def test_cleanup_duplicate_forms_no_duplicates(self, app_context):
        """Test cleanup when no duplicates exist."""
        result = self.runner.invoke(cleanup_duplicate_forms_command)

        assert result.exit_code == 0
        assert "No duplicate forms found" in result.output

    def test_expire_forms_success(self, app_context):
        """Test expiring old forms."""
        with patch('app.services.form_status_service.FormStatusService') as mock_service:
            mock_instance = MagicMock()
            mock_instance.expire_old_forms.return_value = (True, 5, None)
            mock_service.return_value = mock_instance

            result = self.runner.invoke(expire_forms_command)

            assert result.exit_code == 0
            assert "Expired 5 forms using FormStatusService" in result.output
            # expire_old_forms now uses config default (no hours parameter)
            mock_instance.expire_old_forms.assert_called_once_with()

    def test_expire_forms_error(self, app_context):
        """Test expire forms with error."""
        with patch('app.services.form_status_service.FormStatusService') as mock_service:
            mock_instance = MagicMock()
            mock_instance.expire_old_forms.return_value = (False, 0, "Service error")
            mock_service.return_value = mock_instance

            result = self.runner.invoke(expire_forms_command)

            assert result.exit_code != 0
            assert "Error expiring forms: Service error" in result.output

    def test_cleanup_tokens_success(self, app_context):
        """Test cleanup of expired tokens."""
        with patch('app.models.EmailVerificationToken.cleanup_expired_tokens', return_value=3):
            with patch('app.models.PasswordResetToken.cleanup_expired_tokens', return_value=2):
                result = self.runner.invoke(cleanup_tokens_command)

                assert result.exit_code == 0
                assert "Cleaned 3 email verification tokens, 2 password reset tokens" in result.output

    def test_cleanup_tokens_error(self, app_context):
        """Test cleanup tokens with error."""
        with patch('app.models.EmailVerificationToken.cleanup_expired_tokens', side_effect=Exception("Cleanup error")):
            result = self.runner.invoke(cleanup_tokens_command)

            assert result.exit_code != 0
            assert "Error: Cleanup error" in result.output

    def test_cleanup_security_attempts_success(self, app_context):
        """Test cleanup of security attempts."""
        with patch('app.models.SecurityAttempt.cleanup_old_attempts', return_value=10):
            result = self.runner.invoke(cleanup_security_attempts_command)

            assert result.exit_code == 0
            assert "Cleaned 10 expired security attempt records (older than 1 hour)" in result.output

    def test_cleanup_security_attempts_error(self, app_context):
        """Test cleanup security attempts with error."""
        with patch('app.models.SecurityAttempt.cleanup_old_attempts', side_effect=Exception("Cleanup error")):
            result = self.runner.invoke(cleanup_security_attempts_command)

            assert result.exit_code != 0
            assert "Error: Cleanup error" in result.output

    def test_list_scheduler_jobs_success(self, app_context):
        """Test listing scheduler jobs."""
        mock_job1 = MagicMock()
        mock_job1.id = "job1"
        mock_job1.func.__name__ = "test_function"
        mock_job1.next_run_time = "2024-01-01 12:00:00"

        mock_job2 = MagicMock()
        mock_job2.id = "job2"
        mock_job2.func.__name__ = "another_function"
        mock_job2.next_run_time = "2024-01-01 13:00:00"

        with patch('app.extensions.scheduler') as mock_scheduler:
            mock_scheduler.get_jobs.return_value = [mock_job1, mock_job2]

            result = self.runner.invoke(list_scheduler_jobs_command)

            assert result.exit_code == 0
            assert "Scheduled jobs:" in result.output
            assert "job1: test_function" in result.output
            assert "job2: another_function" in result.output

    def test_list_scheduler_jobs_empty(self, app_context):
        """Test listing scheduler jobs when none exist."""
        with patch('app.extensions.scheduler') as mock_scheduler:
            mock_scheduler.get_jobs.return_value = []

            result = self.runner.invoke(list_scheduler_jobs_command)

            assert result.exit_code == 0
            assert "No scheduled jobs found" in result.output

    def test_run_scheduler_job_success(self, app_context):
        """Test running a specific scheduler job."""
        mock_job = MagicMock()
        mock_job.id = "test_job"
        mock_job.func = MagicMock()

        with patch('app.extensions.scheduler') as mock_scheduler:
            mock_scheduler.get_job.return_value = mock_job

            result = self.runner.invoke(run_scheduler_job_command, ["test_job"])

            assert result.exit_code == 0
            assert "Running job: test_job" in result.output
            assert "Job 'test_job' completed successfully" in result.output
            mock_job.func.assert_called_once()

    def test_run_scheduler_job_not_found(self, app_context):
        """Test running nonexistent scheduler job."""
        with patch('app.extensions.scheduler') as mock_scheduler:
            mock_scheduler.get_job.return_value = None

            result = self.runner.invoke(run_scheduler_job_command, ["nonexistent_job"])

            assert result.exit_code != 0
            assert "Job 'nonexistent_job' not found" in result.output

    def test_run_scheduler_job_error(self, app_context):
        """Test running scheduler job with error."""
        mock_job = MagicMock()
        mock_job.id = "test_job"
        mock_job.func = MagicMock(side_effect=Exception("Job error"))

        with patch('app.extensions.scheduler') as mock_scheduler:
            mock_scheduler.get_job.return_value = mock_job

            result = self.runner.invoke(run_scheduler_job_command, ["test_job"])

            assert result.exit_code != 0
            assert "Error running job 'test_job': Job error" in result.output

    def test_migrate_patient_ids_success(self, app_context, confirmed_user):
        """Test migrating patient IDs."""
        # Create patient
        patient = Patient(
            name="Test Patient",
            email="patient@example.com",
            professional_id=confirmed_user.id
        )
        db.session.add(patient)
        db.session.commit()

        # Create form result without patient_id
        form_result = FormResult(
            form_name="form1",
            user_identifier="patient@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=None
        )
        db.session.add(form_result)
        db.session.commit()

        # Run command
        result = self.runner.invoke(migrate_patient_ids_command)

        assert result.exit_code == 0
        assert "Migration complete: 1 migrated, 0 errors" in result.output

        # Verify form result was updated
        db.session.refresh(form_result)
        assert form_result.patient_id == patient.id

    def test_migrate_patient_ids_no_patient_found(self, app_context, confirmed_user):
        """Test migrating patient IDs when no patient found."""
        # Create form result without patient_id
        form_result = FormResult(
            form_name="form1",
            user_identifier="nonexistent@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=None
        )
        db.session.add(form_result)
        db.session.commit()

        # Run command
        result = self.runner.invoke(migrate_patient_ids_command)

        assert result.exit_code != 0
        assert "Migration complete: 0 migrated, 1 errors" in result.output
        assert "No patient found for email nonexistent@example.com" in result.output

    def test_migrate_patient_ids_error(self, app_context, confirmed_user):
        """Test migrating patient IDs with error."""
        # Create form result without patient_id
        form_result = FormResult(
            form_name="form1",
            user_identifier="patient@example.com",
            professional_id=str(confirmed_user.id),
            patient_id=None
        )
        db.session.add(form_result)
        db.session.commit()

        # Mock database error
        with patch('app.models.FormResult.query') as mock_query:
            mock_query.filter_by.side_effect = Exception("Database error")

            result = self.runner.invoke(migrate_patient_ids_command)

            assert result.exit_code == 1  # Should exit with error code when exception occurs
            assert "Database error" in str(result.exception)

    def test_import_cvs_members_database_error(self, app_context):
        """Test import with database error."""
        csv_content = "CPF,Nome,ID DAV\n123.456.789-01,João Silva,DAV001"

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            temp_file = f.name

        try:
            # Mock database error
            with patch('app.models.CVSMember.query') as mock_query:
                mock_query.filter_by.side_effect = Exception("Database error")

                result = self.runner.invoke(import_cvs_members_command, [temp_file])

                assert result.exit_code != 0
                assert "Error during import: Database error" in result.output

        finally:
            os.unlink(temp_file)

    def test_import_cvs_members_column_detection(self, app_context):
        """Test column detection with different column names."""
        csv_content = "cpf,nome,id_dav\n123.456.789-01,João Silva,DAV001"

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            temp_file = f.name

        try:
            result = self.runner.invoke(import_cvs_members_command, [temp_file])

            assert result.exit_code == 0
            assert "Added: 1" in result.output

            # Verify member was imported
            member = CVSMember.query.filter_by(cpf="123.456.789-01").first()
            assert member is not None
            assert member.full_name == "João Silva"
            assert member.id_dav == "DAV001"

        finally:
            os.unlink(temp_file)

    def test_import_cvs_members_empty_cpf(self, app_context):
        """Test import with empty CPF."""
        csv_content = "CPF,Nome,ID DAV\n,João Silva,DAV001\n987.654.321-00,Maria Santos,DAV002"

        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write(csv_content)
            temp_file = f.name

        try:
            result = self.runner.invoke(import_cvs_members_command, [temp_file])

            assert result.exit_code == 0
            assert "Added: 1" in result.output
            assert "Skipped: 1" in result.output
            assert "CPF em branco" in result.output

        finally:
            os.unlink(temp_file)
