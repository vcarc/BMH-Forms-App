"""
Scheduler service contracts for the separate web and scheduler containers.

In production, the scheduler runs in a *dedicated container* with SCHEDULER_ENABLED=true,
while the web container serves the admin UI with SCHEDULER_ENABLED=false.

That means the web process has no live APScheduler jobs loaded:
    scheduler.get_jobs() -> []
    scheduler.get_job(id) -> None

These tests ensure the monitor and manual-run routes still work in that scenario.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest


def _mock_db_rows(*rows):
    """
    Build a fake db.engine.connect() context manager that yields rows like SQLAlchemy would.
    Each row is a tuple: (id, last_run_time, next_run_time).
    """
    mock_conn = MagicMock()
    mock_conn.execute.return_value = list(rows)
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_conn
    mock_cm.__exit__.return_value = False
    return mock_cm


class TestSchedulerMonitorInWebContainer:
    def test_monitor_falls_back_to_registry_when_no_live_jobs(self, app_context):
        # Import inside the test so patches apply cleanly.
        from app.services import scheduler_service as ss

        # Web container behaviour: no jobs loaded in-process.
        with patch.object(ss, "scheduler") as mock_scheduler:
            mock_scheduler.get_jobs.return_value = []

            # DB rows written by scheduler container (timestamps are realistic but arbitrary).
            last_run = datetime(2026, 3, 30, 12, 0, 0, tzinfo=timezone.utc)
            next_run_ts = datetime(2026, 3, 31, 12, 0, 0, tzinfo=timezone.utc).timestamp()

            with patch.object(ss, "db") as mock_db:
                mock_db.engine.connect.return_value = _mock_db_rows(
                    ("expire_forms", last_run.replace(tzinfo=None), next_run_ts),
                    ("cleanup_tokens", None, None),
                )

                jobs, now, summary = ss.get_scheduler_monitor_data()

        # Should list all registry jobs, not empty.
        assert isinstance(jobs, list)
        assert len(jobs) == 6
        job_ids = {j["id"] for j in jobs}
        assert job_ids == {j["id"] for j in ss._JOB_REGISTRY}

        expire = next(j for j in jobs if j["id"] == "expire_forms")
        assert expire["status"] == "active"  # has next_run_time from DB
        assert expire["last_run"] == last_run
        assert expire["next_run"] == datetime.fromtimestamp(next_run_ts, tz=timezone.utc)
        assert "A cada 1 hora" in expire["display_schedule"]

        cleanup_tokens = next(j for j in jobs if j["id"] == "cleanup_tokens")
        assert cleanup_tokens["status"] == "paused"  # no next_run_time from DB
        assert cleanup_tokens["display_schedule"] == "Diariamente às 2 h"

        assert "active_count" in summary
        assert summary["active_count"] == 1


class TestManualRunInWebContainer:
    @pytest.mark.parametrize('fails', [False, True], ids=['success', 'failure'])
    def test_run_scheduler_job_uses_registry_when_scheduler_has_no_job(self, app_context, fails):
        from app.services import scheduler_service as ss

        with patch.object(ss, "scheduler") as mock_scheduler:
            mock_scheduler.get_job.return_value = None  # prod web container behaviour

            # Patch the task function that the registry resolves to.
            with patch("app.tasks.expire_forms_task") as mock_task:
                if fails:
                    mock_task.side_effect = RuntimeError('Synthetic task failure')
                with patch.object(ss, "record_scheduler_job_run") as mock_record_run, \
                     patch.object(ss, "record_scheduler_job_success") as mock_record_success, \
                     patch.object(ss, "record_scheduler_job_failure") as mock_record_failure:
                    ok, msg = ss.run_scheduler_job_and_record("expire_forms")

        mock_task.assert_called_once_with()
        if fails:
            assert ok is False
            assert msg == 'Synthetic task failure'
            mock_record_run.assert_not_called()
            mock_record_success.assert_not_called()
            mock_record_failure.assert_called_once_with(
                job_id='expire_forms', exception=mock_task.side_effect, source='manual')
        else:
            assert ok is True
            assert msg is None
            mock_record_run.assert_called_once_with('expire_forms')
            mock_record_success.assert_called_once_with(job_id='expire_forms', source='manual')
            mock_record_failure.assert_not_called()

    def test_unknown_job_does_not_execute_or_record_success(self, app_context):
        from app.services import scheduler_service as ss

        with patch.object(ss, 'scheduler') as scheduler, \
                patch.object(ss, 'record_scheduler_job_run') as record_run, \
                patch.object(ss, 'record_scheduler_job_success') as record_success:
            scheduler.get_job.return_value = None
            ok, message = ss.run_scheduler_job_and_record('unknown-job')
        assert ok is False
        assert 'unknown-job' in message
        record_run.assert_not_called()
        record_success.assert_not_called()

    @pytest.mark.parametrize('fails', [False, True], ids=['success', 'one-failure'])
    def test_run_all_scheduler_jobs_uses_registry_when_scheduler_has_no_jobs(self, app_context, fails):
        from app.services import scheduler_service as ss

        with patch.object(ss, "scheduler") as mock_scheduler:
            mock_scheduler.get_jobs.return_value = []  # prod web container behaviour
            mock_scheduler.get_job.return_value = None  # no live jobs resolvable
            with patch("app.tasks.expire_forms_task") as t1, \
                 patch("app.tasks.cleanup_tokens_task") as t2, \
                 patch("app.tasks.cleanup_security_attempts_task") as t3, \
                 patch("app.tasks.delete_old_cancelled_forms_task") as t4, \
                 patch("app.tasks.cleanup_expired_sessions_task") as t5, \
                 patch("app.tasks.cleanup_orphaned_import_temp_files_task") as t6:
                if fails:
                    t1.side_effect = RuntimeError('Synthetic task failure')
                with patch.object(ss, "record_scheduler_job_run") as mock_record_run, \
                     patch.object(ss, "record_scheduler_job_success") as mock_record_success, \
                     patch.object(ss, "record_scheduler_job_failure") as mock_record_failure:
                    result = ss.run_all_scheduler_jobs_and_record()

        assert result["ran"] == (5 if fails else 6)
        assert result["failed"] == ([('expire_forms', 'Synthetic task failure')] if fails else [])
        assert result["success"] is not fails

        for t in (t1, t2, t3, t4, t5, t6):
            t.assert_called_once_with()

        # Called once per job.
        assert mock_record_run.call_count == (5 if fails else 6)
        assert mock_record_success.call_count == (5 if fails else 6)
        if fails:
            mock_record_failure.assert_called_once()
            assert mock_record_failure.call_args.kwargs['job_id'] == 'expire_forms'
            assert 'expire_forms' not in [call.args[0] for call in mock_record_run.call_args_list]
            assert 'expire_forms' not in [call.kwargs['job_id'] for call in mock_record_success.call_args_list]
        else:
            mock_record_failure.assert_not_called()
