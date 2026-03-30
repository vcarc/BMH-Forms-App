"""Scheduler service helpers for monitor, health and run recording."""

import logging
import threading
from datetime import datetime, timezone
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

from app.extensions import db, scheduler
from app.services.time_service import TimeService

logger = logging.getLogger(__name__)
RECENT_FAILURE_WINDOW_SECONDS = 24 * 3600
RECENT_FAILURE_BUFFER_SIZE = 200
OVERDUE_FAILURE_GRACE_SECONDS = 120
_recent_failures = deque(maxlen=RECENT_FAILURE_BUFFER_SIZE)
_recent_failures_lock = threading.Lock()
RECENT_JOB_EVENTS_BUFFER_SIZE = 500
_recent_job_events = deque(maxlen=RECENT_JOB_EVENTS_BUFFER_SIZE)
_recent_job_events_lock = threading.Lock()
_overdue_jobs_reported = set()
_overdue_jobs_lock = threading.Lock()


def _job_next_run_as_utc_datetime(job: Any) -> Optional[datetime]:
    """Return job.next_run_time as timezone-aware UTC datetime, or None."""
    try:
        raw = getattr(job, "next_run_time", None)
    except Exception:
        return None
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except (ValueError, OSError):
            return None
    if hasattr(raw, "replace") and hasattr(raw, "tzinfo"):
        try:
            if raw.tzinfo is None:
                return raw.replace(tzinfo=timezone.utc)
            return raw
        except Exception:
            return None
    return None


def _format_schedule_display(trigger: Any) -> str:
    """Return human-friendly schedule text."""
    if trigger is None:
        return "Não agendado"
    # Prefer trigger object attributes when available over string parsing.
    interval = getattr(trigger, "interval", None)
    if interval is not None:
        total_seconds = int(interval.total_seconds())
        if total_seconds <= 0:
            return "A cada período"
        if total_seconds < 60:
            return f"A cada {total_seconds} segundo{'s' if total_seconds != 1 else ''}"
        if total_seconds < 3600:
            minutes = total_seconds // 60
            return f"A cada {minutes} minuto{'s' if minutes != 1 else ''}"
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        if minutes:
            return f"A cada {hours} h {minutes} min"
        return f"A cada {hours} hora{'s' if hours != 1 else ''}"

    trigger_str = str(trigger).lower()
    if "cron" in trigger_str:
        # Keep simple and explicit for currently configured jobs.
        if "hour='2'" in trigger_str or "hour=2" in trigger_str:
            return "Diariamente às 2 h"
        if "hour='3'" in trigger_str or "hour=3" in trigger_str:
            return "Diariamente às 3 h"
        if "hour='4'" in trigger_str or "hour=4" in trigger_str:
            return "Diariamente às 4 h"
        if "hour='5'" in trigger_str or "hour=5" in trigger_str:
            return "Diariamente às 5 h"
        return "Diariamente"
    return str(trigger)


def _format_elapsed_display(seconds: float, prefix: str) -> str:
    """Format elapsed/remaining seconds in Portuguese."""
    if seconds < 60:
        return f"{prefix} {int(round(seconds))} segundo{'s' if int(round(seconds)) != 1 else ''}"
    if seconds < 3600:
        minutes = int(round(seconds / 60))
        return f"{prefix} {minutes} minuto{'s' if minutes != 1 else ''}"
    if seconds < 86400:
        hours = int(round(seconds / 3600))
        minutes = int(round((seconds % 3600) / 60))
        if minutes > 0:
            return f"{prefix} {hours} h {minutes} min"
        return f"{prefix} {hours} hora{'s' if hours != 1 else ''}"
    days = int(round(seconds / 86400))
    hours = int(round((seconds % 86400) / 3600))
    if hours > 0:
        return f"{prefix} {days} d {hours} h"
    return f"{prefix} {days} dia{'s' if days != 1 else ''}"


def _format_last_run_display_compact(now: datetime, last_run: Optional[datetime]) -> str:
    if not last_run:
        return "Nunca executado"
    delta = max(0.0, (now - last_run).total_seconds())
    if delta < 60:
        return f"{int(delta)} s"
    if delta < 3600:
        return f"{int(delta // 60)} min"
    if delta < 86400:
        return f"{int(delta // 3600)} h"
    return f"{int(delta // 86400)} d"


def _format_last_run_display_verbose(now: datetime, last_run: Optional[datetime]) -> str:
    if not last_run:
        return "Nunca executado"
    delta = max(0.0, (now - last_run).total_seconds())
    return _format_elapsed_display(delta, "Há")


def _format_next_run_display(now: datetime, next_run: Optional[datetime]) -> Tuple[str, bool]:
    if not next_run:
        return "Não agendado", False
    delta = (next_run - now).total_seconds()
    if delta < 0:
        return "Atrasado", True
    return _format_elapsed_display(delta, "Em"), False


def _build_summary(job_details: List[dict], now: datetime) -> Dict[str, Any]:
    """Aggregate top-level monitor metrics."""
    active_count = len([j for j in job_details if j.get("status") == "active"])
    last_runs = [j.get("last_run") for j in job_details if j.get("last_run") is not None]
    last_execution = max(last_runs) if last_runs else None
    recent_failures_count = get_recent_failure_count(now=now)
    return {
        "active_count": active_count,
        "last_execution": last_execution,
        "last_execution_text": _format_last_run_display_compact(now, last_execution) if last_execution else "--",
        "recent_failures": recent_failures_count,
    }


def _track_overdue_job_state(
    job_id: str,
    now: datetime,
    next_run: Optional[datetime],
    last_run: Optional[datetime] = None,
) -> None:
    """Record overdue failure once while overdue state persists.
    Do not record overdue if the job ran very recently (last_run within grace);
    that avoids false positives when next_run hasn't been updated yet after a run.
    """
    if next_run is None:
        with _overdue_jobs_lock:
            _overdue_jobs_reported.discard(job_id)
        return

    delay_seconds = (now - next_run).total_seconds()
    if delay_seconds <= OVERDUE_FAILURE_GRACE_SECONDS:
        with _overdue_jobs_lock:
            _overdue_jobs_reported.discard(job_id)
        return

    # If job ran very recently, assume it just ran and next_run is stale; don't record overdue.
    if last_run is not None:
        since_last = (now - last_run).total_seconds()
        if since_last >= 0 and since_last <= OVERDUE_FAILURE_GRACE_SECONDS:
            with _overdue_jobs_lock:
                _overdue_jobs_reported.discard(job_id)
            return

    should_record = False
    with _overdue_jobs_lock:
        if job_id not in _overdue_jobs_reported:
            _overdue_jobs_reported.add(job_id)
            should_record = True

    if should_record:
        record_scheduler_job_overdue(job_id=job_id, delay_seconds=delay_seconds, when=now)


def record_scheduler_job_run(job_id: str, when: Optional[Any] = None) -> None:
    """Update `apscheduler_jobs.last_run_time` for a job id."""
    if when is None:
        run_time = TimeService.to_naive_utc(TimeService.get_current_utc())
    else:
        run_time = when
    if run_time is None:
        return
    with db.engine.connect() as conn:
        conn.execute(
            text("UPDATE apscheduler_jobs SET last_run_time = :last_run_time WHERE id = :job_id"),
            {"last_run_time": run_time, "job_id": job_id},
        )
        conn.commit()


def get_scheduler_monitor_data() -> Tuple[List[dict], Any, Dict[str, Any]]:
    """Build scheduler monitor payload: jobs, now and summary."""
    now = TimeService.get_current_utc()
    try:
        jobs = scheduler.get_jobs()
    except Exception as e:
        logger.exception("get_scheduler_monitor_data: scheduler.get_jobs failed: %s", e)
        return [], now, _build_summary([], now)

    job_last_runs = {}
    job_next_run_from_db = {}
    try:
        with db.engine.connect() as conn:
            result = conn.execute(text("SELECT id, last_run_time, next_run_time FROM apscheduler_jobs"))
            for row in result:
                if row[1]:
                    last_run = row[1].replace(tzinfo=timezone.utc) if getattr(row[1], "tzinfo", None) is None else row[1]
                else:
                    last_run = None
                job_last_runs[row[0]] = last_run
                row_next_run = row[2] if len(row) > 2 else None
                if row_next_run is not None:
                    try:
                        job_next_run_from_db[row[0]] = datetime.fromtimestamp(float(row_next_run), tz=timezone.utc)
                    except (ValueError, OSError):
                        pass
    except Exception as e:
        logger.exception("get_scheduler_monitor_data: DB read failed: %s", e)
        return [], now, _build_summary([], now)

    job_details = []
    for job in jobs:
        try:
            job_id = getattr(job, "id", None) or (job.get("id") if isinstance(job, dict) else None)
            if job_id is None or job_id == "_scheduler_heartbeat":
                continue
            next_run = _job_next_run_as_utc_datetime(job)
            if next_run is None and job_id in job_next_run_from_db:
                next_run = job_next_run_from_db[job_id]
            raw_next = getattr(job, "next_run_time", None)
            if raw_next is None and job_id in job_next_run_from_db:
                raw_next = job_next_run_from_db[job_id]
            trigger = getattr(job, "trigger", None)
            display_schedule = _format_schedule_display(trigger)
            display_last_run = _format_last_run_display_verbose(now, job_last_runs.get(job_id))
            display_next_run, next_run_overdue = _format_next_run_display(now, next_run)
            last_run = job_last_runs.get(job_id)
            _track_overdue_job_state(job_id=job_id, now=now, next_run=next_run, last_run=last_run)
            job_details.append({
                "id": job_id,
                "name": job_id,
                "trigger": str(trigger) if trigger is not None else "",
                "next_run": next_run,
                "last_run": job_last_runs.get(job_id),
                "status": "active" if (next_run is not None or raw_next is not None) else "paused",
                "display_schedule": display_schedule,
                "display_last_run": display_last_run,
                "display_next_run": display_next_run,
                "next_run_overdue": next_run_overdue,
            })
        except Exception as e:
            logger.warning("Skipping malformed job in monitor data: %s", e, exc_info=True)

    return job_details, now, _build_summary(job_details, now)


def run_scheduler_job_and_record(job_id: str) -> Tuple[bool, Optional[str]]:
    """Run one scheduler job immediately and persist run timestamp."""
    job = scheduler.get_job(job_id)
    if not job:
        return False, f'Tarefa "{job_id}" não encontrada.'
    try:
        job.func()
        record_scheduler_job_run(job_id)
        record_scheduler_job_success(job_id=job_id, source="manual")
        return True, None
    except Exception as e:
        record_scheduler_job_failure(job_id=job_id, exception=e, source="manual")
        return False, str(e)


def record_scheduler_job_failure(
    job_id: str,
    exception: Optional[Any] = None,
    when: Optional[datetime] = None,
    source: str = "scheduler",
) -> None:
    """Track scheduler job failure in memory for monitor/health usage."""
    if when is None:
        when = TimeService.get_current_utc()
    if getattr(when, "tzinfo", None) is None:
        when = when.replace(tzinfo=timezone.utc)
    entry = {
        "job_id": job_id,
        "exception": str(exception) if exception else None,
        "failed_at": when,
        "failure_type": "failed",
        "source": source,
    }
    with _recent_failures_lock:
        _recent_failures.append(entry)
    _record_job_event(
        job_id=job_id,
        status="failed",
        when=when,
        exception=exception,
        source=source,
    )


def record_scheduler_job_missed(job_id: str, when: Optional[datetime] = None, source: str = "scheduler") -> None:
    """Track scheduler missed run event in monitor/health usage."""
    if when is None:
        when = TimeService.get_current_utc()
    if getattr(when, "tzinfo", None) is None:
        when = when.replace(tzinfo=timezone.utc)
    entry = {
        "job_id": job_id,
        "exception": "Execução perdida (misfire).",
        "failed_at": when,
        "failure_type": "missed",
        "source": source,
    }
    with _recent_failures_lock:
        _recent_failures.append(entry)
    _record_job_event(
        job_id=job_id,
        status="missed",
        when=when,
        exception=entry["exception"],
        source=source,
    )


def record_scheduler_job_overdue(
    job_id: str,
    delay_seconds: float,
    when: Optional[datetime] = None,
    source: str = "monitor",
) -> None:
    """Track scheduler overdue execution in monitor/health usage."""
    if when is None:
        when = TimeService.get_current_utc()
    if getattr(when, "tzinfo", None) is None:
        when = when.replace(tzinfo=timezone.utc)
    minutes = int(delay_seconds // 60)
    reason = f"Execução atrasada em {minutes} min." if minutes > 0 else "Execução atrasada."
    entry = {
        "job_id": job_id,
        "exception": reason,
        "failed_at": when,
        "failure_type": "overdue",
        "source": source,
    }
    with _recent_failures_lock:
        _recent_failures.append(entry)
    _record_job_event(
        job_id=job_id,
        status="overdue",
        when=when,
        exception=reason,
        source=source,
    )


def _record_job_event(
    job_id: str,
    status: str,
    when: Optional[datetime] = None,
    exception: Optional[Any] = None,
    source: str = "scheduler",
) -> None:
    """Append a recent job event for lightweight UI diagnostics."""
    if when is None:
        when = TimeService.get_current_utc()
    if getattr(when, "tzinfo", None) is None:
        when = when.replace(tzinfo=timezone.utc)
    with _recent_job_events_lock:
        _recent_job_events.append({
            "job_id": job_id,
            "status": status,
            "exception": str(exception) if exception else None,
            "ran_at": when,
            "source": source,
        })


def record_scheduler_job_success(job_id: str, when: Optional[datetime] = None, source: str = "scheduler") -> None:
    """Track successful scheduler/manual runs in memory for diagnostics."""
    _record_job_event(job_id=job_id, status="success", when=when, source=source)


def _prune_old_failures(now: Optional[datetime] = None) -> None:
    """Prune stale failure records outside retention window."""
    if now is None:
        now = TimeService.get_current_utc()
    if getattr(now, "tzinfo", None) is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now.timestamp() - RECENT_FAILURE_WINDOW_SECONDS
    with _recent_failures_lock:
        while _recent_failures and _recent_failures[0]["failed_at"].timestamp() < cutoff:
            _recent_failures.popleft()


def get_recent_failure_count(now: Optional[datetime] = None) -> int:
    """Count failures in retention window."""
    _prune_old_failures(now=now)
    with _recent_failures_lock:
        return len(_recent_failures)


def get_recent_failures(limit: int = 10, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Return most recent failures (newest first)."""
    _prune_old_failures(now=now)
    with _recent_failures_lock:
        entries = list(_recent_failures)[-max(0, limit):]
    entries.reverse()
    return [
        {
            "job_id": e["job_id"],
            "exception": e["exception"],
            "failed_at": e["failed_at"].isoformat() if e["failed_at"] else None,
            "failure_type": e.get("failure_type", "failed"),
            "source": e.get("source", "scheduler"),
        }
        for e in entries
    ]


def get_recent_job_events(limit: int = 10) -> List[Dict[str, Any]]:
    """Return recent scheduler/manual execution events (newest first)."""
    with _recent_job_events_lock:
        entries = list(_recent_job_events)[-max(0, limit):]
    entries.reverse()
    return [
        {
            "job_id": e["job_id"],
            "status": e["status"],
            "exception": e["exception"],
            "ran_at": e["ran_at"].isoformat() if e["ran_at"] else None,
            "source": e["source"],
        }
        for e in entries
    ]


def run_all_scheduler_jobs_and_record() -> Dict[str, Any]:
    """Run all jobs once and persist run timestamps."""
    jobs = [j for j in scheduler.get_jobs() if getattr(j, "id", None) != "_scheduler_heartbeat"]
    if not jobs:
        return {"success": True, "ran": 0, "failed": []}

    now_utc = TimeService.get_current_utc()
    ran = 0
    failed = []
    for job in jobs:
        try:
            job.func()
            record_scheduler_job_run(job.id, when=now_utc)
            record_scheduler_job_success(job_id=job.id, when=now_utc, source="manual")
            ran += 1
        except Exception as e:
            record_scheduler_job_failure(job_id=job.id, exception=e, when=now_utc, source="manual")
            failed.append((job.id, str(e)))
    return {"success": len(failed) == 0, "ran": ran, "failed": failed}


def get_scheduler_health_data() -> Dict[str, Any]:
    """Return lightweight scheduler diagnostics for admins."""
    now = TimeService.get_current_utc()
    jobs, _, summary = get_scheduler_monitor_data()
    return {
        "success": True,
        "scheduler_running": bool(getattr(scheduler, "running", False)),
        "timestamp_utc": now.isoformat(),
        "summary": summary,
        "recent_failures": get_recent_failures(now=now),
        "recent_job_events": get_recent_job_events(limit=5),
        "jobs": [
            {
                "id": j["id"],
                "status": j["status"],
                "last_run": j["last_run"].isoformat() if j["last_run"] else None,
                "next_run": j["next_run"].isoformat() if j["next_run"] else None,
                "display_next_run": j["display_next_run"],
            }
            for j in jobs
        ],
    }
