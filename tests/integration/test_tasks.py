"""
Unit tests for scheduled tasks (app.tasks).

Tests the scheduler task logic and job execution listener in isolation:
- Task functions call the correct services and handle errors
- cleanup_expired_sessions_task behaviour (with mocked session interface)
- cleanup_orphaned_import_temp_files_task deletes only old files
- job_execution_listener updates last_run_time on success
- _clear_apscheduler_jobs clears apscheduler_jobs table for fresh schedule
- init_scheduler clears jobs, adds all 6 with misfire_grace_time=None, starts scheduler

Best practices: one concern per test, mock at boundaries, arrange-act-assert.
"""

import os
import tempfile
import time
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app import tasks
from app.extensions import db
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR, EVENT_JOB_MISSED


# ---------------------------------------------------------------------------
# expire_forms_task
# ---------------------------------------------------------------------------

class TestExpireFormsTask:
    """Tests for expire_forms_task."""

    def test_calls_form_status_service_expire_old_forms(self, app_context, app):
        """Task delegates to FormStatusService.expire_old_forms and does not raise."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.services.form_status_service.FormStatusService') as mock_service_cls:
                mock_service_cls.return_value.expire_old_forms.return_value = (True, 2, "")
                tasks.expire_forms_task()
                mock_service_cls.return_value.expire_old_forms.assert_called_once_with()

    def test_handles_service_error_gracefully(self, app_context, app, caplog):
        """Task logs and swallows exceptions so scheduler continues."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.services.form_status_service.FormStatusService') as mock_service_cls:
                mock_service_cls.return_value.expire_old_forms.side_effect = RuntimeError("DB error")
                tasks.expire_forms_task()
        assert any(record.levelno >= 30 for record in caplog.records)


# ---------------------------------------------------------------------------
# cleanup_tokens_task
# ---------------------------------------------------------------------------

class TestCleanupTokensTask:
    """Tests for cleanup_tokens_task."""

    def test_calls_both_token_cleanups(self, app_context, app):
        """Task calls EmailVerificationToken and PasswordResetToken cleanup."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.tasks.EmailVerificationToken') as evt:
                with patch('app.tasks.PasswordResetToken') as prt:
                    evt.cleanup_expired_tokens.return_value = 1
                    prt.cleanup_expired_tokens.return_value = 2
                    tasks.cleanup_tokens_task()
                    evt.cleanup_expired_tokens.assert_called_once()
                    prt.cleanup_expired_tokens.assert_called_once()

    def test_handles_token_cleanup_error(self, app_context, app, caplog):
        """Task does not raise when token cleanup fails."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.tasks.EmailVerificationToken') as evt:
                evt.cleanup_expired_tokens.side_effect = Exception("Cleanup failed")
                tasks.cleanup_tokens_task()
        assert any(record.levelno >= 30 for record in caplog.records)


# ---------------------------------------------------------------------------
# cleanup_security_attempts_task
# ---------------------------------------------------------------------------

class TestCleanupSecurityAttemptsTask:
    """Tests for cleanup_security_attempts_task."""

    def test_calls_cleanup_old_attempts_with_one_hour(self, app_context, app):
        """Task calls SecurityAttempt.cleanup_old_attempts(hours_to_keep=1)."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.tasks.SecurityAttempt') as mock_sa:
                mock_sa.cleanup_old_attempts.return_value = 5
                tasks.cleanup_security_attempts_task()
                mock_sa.cleanup_old_attempts.assert_called_once_with(hours_to_keep=1)

    def test_handles_cleanup_error(self, app_context, app, caplog):
        """Task does not raise when cleanup fails."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.tasks.SecurityAttempt') as mock_sa:
                mock_sa.cleanup_old_attempts.side_effect = Exception("DB error")
                tasks.cleanup_security_attempts_task()
        assert any(record.levelno >= 30 for record in caplog.records)


# ---------------------------------------------------------------------------
# delete_old_cancelled_forms_task
# ---------------------------------------------------------------------------

class TestDeleteOldCancelledFormsTask:
    """Tests for delete_old_cancelled_forms_task."""

    def test_calls_service_with_48_hours(self, app_context, app):
        """Task delegates to FormStatusService.delete_old_cancelled_forms(hours=48)."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.services.form_status_service.FormStatusService') as mock_service_cls:
                mock_service_cls.return_value.delete_old_cancelled_forms.return_value = (True, 3, "")
                tasks.delete_old_cancelled_forms_task()
                mock_service_cls.return_value.delete_old_cancelled_forms.assert_called_once_with(hours=48)

    def test_handles_service_error(self, app_context, app, caplog):
        """Task does not raise when delete fails."""
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.services.form_status_service.FormStatusService') as mock_service_cls:
                mock_service_cls.return_value.delete_old_cancelled_forms.side_effect = ValueError("error")
                tasks.delete_old_cancelled_forms_task()
        assert any(record.levelno >= 30 for record in caplog.records)


# ---------------------------------------------------------------------------
# cleanup_expired_sessions_task (inline implementation using session_interface + db)
# ---------------------------------------------------------------------------

class TestCleanupExpiredSessionsTask:
    """Tests for cleanup_expired_sessions_task (inline Flask-Session table cleanup)."""

    def test_calls_db_and_logs_result(self, app_context, app):
        """Task uses session_interface model and db; logs when rows are deleted."""
        mock_model = MagicMock()
        mock_model.query.filter.return_value.delete.return_value = 0
        mock_model.expiry.__le__ = MagicMock(return_value=MagicMock())  # model.expiry <= now_utc
        mock_si = MagicMock()
        mock_si.sql_session_model = mock_model

        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.tasks.db') as mock_db:
                with patch.object(app, 'session_interface', mock_si):
                    tasks.cleanup_expired_sessions_task()
                mock_model.query.filter.return_value.delete.assert_called_once()
                mock_db.session.commit.assert_called_once()

    def test_logs_deleted_count_when_positive(self, app_context, app):
        """Task logs count when delete returns > 0."""
        mock_model = MagicMock()
        mock_model.query.filter.return_value.delete.return_value = 2
        mock_model.expiry.__le__ = MagicMock(return_value=MagicMock())
        mock_si = MagicMock()
        mock_si.sql_session_model = mock_model

        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.tasks.db') as mock_db:
                with patch.object(app, 'session_interface', mock_si):
                    with patch.object(tasks.logger, 'info') as mock_info:
                        tasks.cleanup_expired_sessions_task()
                        mock_info.assert_called_once()
                        assert '2' in str(mock_info.call_args)

    def test_handles_error_gracefully(self, app_context, app):
        """Task logs and does not raise when db or interface raises."""
        mock_si = MagicMock()
        mock_si.sql_session_model = None  # triggers warning path and early return

        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch.object(app, 'session_interface', mock_si):
                with patch.object(tasks.logger, 'warning') as mock_warn:
                    tasks.cleanup_expired_sessions_task()
                    mock_warn.assert_called()
        # Also test exception path (commit raises)
        mock_model = MagicMock()
        mock_model.query.filter.return_value.delete.return_value = 1
        mock_si.sql_session_model = mock_model
        with patch.object(tasks, 'scheduler') as mock_sched:
            mock_sched.app = app
            with patch('app.tasks.db') as mock_db:
                mock_db.session.commit.side_effect = Exception("commit failed")
                with patch.object(app, 'session_interface', mock_si):
                    with patch.object(tasks.logger, 'error') as mock_error:
                        tasks.cleanup_expired_sessions_task()
                        mock_error.assert_called()


# ---------------------------------------------------------------------------
# cleanup_orphaned_import_temp_files_task (inline glob + os.remove)
# ---------------------------------------------------------------------------

class TestCleanupOrphanedImportTempFilesTask:
    """Tests for cleanup_orphaned_import_temp_files_task (inline temp file cleanup)."""

    def test_calls_glob_and_removes_old_files(self, app_context, app):
        """Task uses glob and os.remove for old temp files; no error when none found."""
        with patch('app.tasks.glob.glob', return_value=[]) as search, patch('app.tasks.os.remove') as remove:
            tasks.cleanup_orphaned_import_temp_files_task()
            assert search.call_count == 2
            remove.assert_not_called()

    def test_logs_deleted_count_when_positive(self, app_context, app):
        """Task logs count when it removes files (getmtime < cutoff)."""
        # glob is called for each pattern; return one file for first pattern only so count=1
        with patch('app.tasks.glob.glob', side_effect=[['/tmp/professionals_import_abc'], []]):
            with patch('app.tasks.os.path.isfile', return_value=True):
                with patch('app.tasks.os.path.getmtime', return_value=0):  # very old
                    with patch('app.tasks.os.remove'):
                        with patch.object(tasks.logger, 'info') as mock_info:
                            tasks.cleanup_orphaned_import_temp_files_task()
                            mock_info.assert_called_once()
                            assert '1' in str(mock_info.call_args)

    def test_handles_os_error_gracefully(self, app_context, app):
        """Task logs and does not raise when os.remove raises."""
        with patch('app.tasks.glob.glob', return_value=['/tmp/professionals_import_abc']):
            with patch('app.tasks.os.path.isfile', return_value=True):
                with patch('app.tasks.os.path.getmtime', return_value=0):
                    with patch('app.tasks.os.remove', side_effect=OSError(13, "Permission denied")):
                        with patch.object(tasks.logger, 'warning') as mock_warn:
                            tasks.cleanup_orphaned_import_temp_files_task()
                            mock_warn.assert_called()


# ---------------------------------------------------------------------------
# job_execution_listener
# ---------------------------------------------------------------------------

class TestJobExecutionListener:
    """Tests for job_execution_listener."""

    def test_updates_last_run_time_on_job_executed(self, app_context):
        """On EVENT_JOB_EXECUTED, listener calls record_scheduler_job_run for the job."""
        mock_event = MagicMock()
        mock_event.code = EVENT_JOB_EXECUTED
        mock_event.job_id = 'cleanup_tokens'

        with patch('app.services.scheduler_service.record_scheduler_job_run') as mock_record:
            tasks.job_execution_listener(mock_event)
        mock_record.assert_called_once_with('cleanup_tokens')

    def test_logs_on_job_error(self, app_context):
        """On EVENT_JOB_ERROR, listener logs and records scheduler job failure."""
        mock_event = MagicMock()
        mock_event.code = EVENT_JOB_ERROR
        mock_event.job_id = 'expire_forms'
        mock_event.exception = ValueError("task failed")

        with patch('app.services.scheduler_service.record_scheduler_job_run') as mock_record:
            with patch('app.services.scheduler_service.record_scheduler_job_failure') as mock_failure:
                with patch('app.tasks.logger') as mock_logger:
                    tasks.job_execution_listener(mock_event)
                    mock_logger.error.assert_called_once()
                    # Logger message (str or args) should contain job_id
                    call_args = mock_logger.error.call_args[0]
                    assert 'expire_forms' in str(call_args)
                    mock_failure.assert_called_once()
                    mock_record.assert_not_called()

    def test_records_missed_job_event(self, app_context):
        """On EVENT_JOB_MISSED, listener records missed run and logs warning."""
        mock_event = MagicMock()
        mock_event.code = EVENT_JOB_MISSED
        mock_event.job_id = 'cleanup_security_attempts'

        with patch('app.services.scheduler_service.record_scheduler_job_missed') as mock_missed:
            with patch('app.tasks.logger') as mock_logger:
                tasks.job_execution_listener(mock_event)
                mock_missed.assert_called_once_with('cleanup_security_attempts')
                mock_logger.warning.assert_called_once()


# ---------------------------------------------------------------------------
# _clear_apscheduler_jobs
# ---------------------------------------------------------------------------

class TestClearApschedulerJobs:
    """Tests for _clear_apscheduler_jobs helper."""

    def test_clears_table(self, app_context, app):
        """DELETE FROM apscheduler_jobs is executed and committed."""
        with patch('app.tasks.db') as mock_db:
            mock_conn = MagicMock()
            mock_db.engine.connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
            mock_db.engine.connect.return_value.__exit__ = MagicMock(return_value=False)
            tasks._clear_apscheduler_jobs(app)
            mock_conn.execute.assert_called_once()
            mock_conn.commit.assert_called_once()

    def test_handles_db_error_gracefully(self, app, caplog):
        """Logs warning and does not raise when table missing or DB error."""
        with patch('app.tasks.db') as mock_db:
            mock_db.engine.connect.side_effect = Exception("Table doesn't exist")
            tasks._clear_apscheduler_jobs(app)
        assert any(record.levelno >= 30 for record in caplog.records)


# ---------------------------------------------------------------------------
# init_scheduler — clear + add all 6 jobs, misfire_grace_time, start
# ---------------------------------------------------------------------------

class TestInitSchedulerJobAddBehaviour:
    """init_scheduler clears job store, adds all 6 jobs with misfire_grace_time=None, starts scheduler."""

    ALL_JOB_IDS = {
        'expire_forms', 'cleanup_tokens', 'cleanup_security_attempts',
        'delete_old_cancelled_forms', 'cleanup_expired_sessions',
        'cleanup_orphaned_import_temp_files',
    }

    def _run_init(self, app):
        """Run init_scheduler with mocked scheduler and jobstore."""
        mock_sched = MagicMock()
        mock_sched.running = False
        with patch.object(tasks, 'scheduler', mock_sched), \
             patch('app.tasks.SQLAlchemyJobStore'), \
             patch.object(tasks, '_acquire_scheduler_process_lock', return_value=True), \
             patch.dict(os.environ, {'FLASK_DEBUG': '0', 'SCHEDULER_ENABLED': 'true'}):
            app.config['TESTING'] = False
            try:
                tasks.init_scheduler(app)
            finally:
                app.config['TESTING'] = True
        return mock_sched

    def _added_ids(self, mock_sched):
        # add_job(id=..., func=..., trigger=..., ...) — id is keyword
        return {c.kwargs.get('id') for c in mock_sched.add_job.call_args_list if c.kwargs.get('id')}

    def test_clear_called_then_all_six_jobs_added(self, app):
        """_clear_apscheduler_jobs is called, then all 6 jobs are added."""
        with patch.object(tasks, '_clear_apscheduler_jobs') as mock_clear:
            mock_sched = self._run_init(app)
            mock_clear.assert_called_once()
            assert self._added_ids(mock_sched) == self.ALL_JOB_IDS

    def test_each_job_has_misfire_grace_time_none(self, app):
        """All add_job calls pass misfire_grace_time=None so overdue jobs run."""
        mock_sched = self._run_init(app)
        assert self._added_ids(mock_sched) == self.ALL_JOB_IDS
        for call in mock_sched.add_job.call_args_list:
            assert call.kwargs.get('misfire_grace_time') is None

    def test_scheduler_start_called(self, app):
        """scheduler.start() is called."""
        mock_sched = self._run_init(app)
        mock_sched.start.assert_called_once()

    def test_skipped_when_testing_true(self, app):
        """init_scheduler is a no-op when TESTING=True."""
        mock_sched = MagicMock()
        mock_sched.running = False
        with patch.object(tasks, 'scheduler', mock_sched):
            tasks.init_scheduler(app)
        mock_sched.add_job.assert_not_called()
        mock_sched.start.assert_not_called()

    def test_skipped_in_werkzeug_reloader_parent(self, app):
        """When FLASK_DEBUG=1 and WERKZEUG_RUN_MAIN not 'true', scheduler is skipped."""
        mock_sched = MagicMock()
        mock_sched.running = False
        with patch.dict(os.environ, {'FLASK_DEBUG': '1', 'WERKZEUG_RUN_MAIN': ''}, clear=False), \
             patch.object(tasks, 'scheduler', mock_sched):
            app.config['TESTING'] = False
            try:
                tasks.init_scheduler(app)
            finally:
                app.config['TESTING'] = True
        mock_sched.add_job.assert_not_called()
        mock_sched.start.assert_not_called()
