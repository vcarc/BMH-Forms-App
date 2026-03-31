"""Scheduled tasks for the application."""

from app.extensions import scheduler, db
from app.models import FormResult, EmailVerificationToken, PasswordResetToken, SecurityAttempt
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore  # Add this import
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR, EVENT_JOB_MISSED
# SimpleFormStateManager removed - using FormStatusService instead
from datetime import timedelta  # for scheduler config; TimeService used for session expiry
import glob
import logging
import os
import tempfile
import time
import fcntl

logger = logging.getLogger(__name__)

# Age in seconds after which import temp files are considered orphaned (24 hours)
IMPORT_TEMP_FILE_MAX_AGE_SECONDS = 24 * 3600


def _get_task_app():
    """Return a Flask app instance usable for task execution.

    In the scheduler container APScheduler sets scheduler.app during init_app;
    use that when available. In the web container (SCHEDULER_ENABLED=false),
    scheduler.app is None but tasks can still be invoked manually inside a
    request context, so fall back to flask.current_app.
    """
    app = getattr(scheduler, "app", None)
    if app is not None:
        return app
    try:
        from flask import current_app
        return current_app._get_current_object()
    except RuntimeError:
        return None


SCHEDULER_PROCESS_LOCK_PATH = "/tmp/bmh_scheduler.lock"
_scheduler_lock_fd = None


def _is_werkzeug_reloader_parent():
    """
    Return True when running in Flask debug reloader parent process.

    In debug mode, Werkzeug spawns a parent (watcher) and a child (serving app).
    Starting scheduler in the parent causes duplicate/misleading runs.
    """
    if os.getenv("FLASK_DEBUG", "0") != "1":
        return False
    return os.getenv("WERKZEUG_RUN_MAIN") != "true"


def _acquire_scheduler_process_lock():
    """
    Acquire a per-container process lock so only one process starts scheduler.

    This prevents multiple Gunicorn workers in the same container from each
    starting APScheduler and executing duplicate jobs.
    """
    global _scheduler_lock_fd
    if _scheduler_lock_fd is not None:
        return True
    try:
        fd = os.open(SCHEDULER_PROCESS_LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _scheduler_lock_fd = fd
        return True
    except OSError:
        return False


def _clear_apscheduler_jobs(app=None):
    """
    Clear only stale persisted APScheduler jobs that no longer resolve.
    """
    try:
        from sqlalchemy import text
        with db.engine.connect() as conn:
            conn.execute(
                text("DELETE FROM apscheduler_jobs WHERE id = :job_id"),
                {"job_id": "_scheduler_heartbeat"},
            )
            conn.commit()
    except Exception as e:
        logger.warning("Could not clear apscheduler_jobs: %s", str(e))

def job_execution_listener(event):
    """Event listener to update last_run_time when jobs complete execution."""
    try:
        if event.code == EVENT_JOB_EXECUTED:
            from app.services.scheduler_service import record_scheduler_job_success
            app = getattr(scheduler, "app", None)
            if app is not None:
                with app.app_context():
                    from app.services.time_service import TimeService
                    from sqlalchemy import text
                    with db.engine.connect() as conn:
                        conn.execute(
                            text("UPDATE apscheduler_jobs SET last_run_time = :last_run_time WHERE id = :job_id"),
                            {
                                "last_run_time": TimeService.to_naive_utc(TimeService.get_current_utc()),
                                "job_id": event.job_id,
                            },
                        )
                        conn.commit()
            else:
                # Fallback path used in tests or non-standard contexts.
                from app.services.scheduler_service import record_scheduler_job_run
                record_scheduler_job_run(event.job_id)
            record_scheduler_job_success(event.job_id, source="scheduler")
            logger.debug(f"Updated last_run_time for job: {event.job_id}")
            
        elif event.code == EVENT_JOB_ERROR:
            from app.services.scheduler_service import record_scheduler_job_failure
            record_scheduler_job_failure(event.job_id, exception=event.exception)
            logger.error(f"Job {event.job_id} failed with exception: {event.exception}")

        elif event.code == EVENT_JOB_MISSED:
            from app.services.scheduler_service import record_scheduler_job_missed
            record_scheduler_job_missed(event.job_id)
            logger.warning(f"Job {event.job_id} missed its scheduled run time")
            
    except Exception as e:
        logger.error(f"Error in job execution listener: {str(e)}")

def init_scheduler(app):
    """Initialize the scheduler with all tasks."""
    
    # Skip scheduler initialization in test environment
    if app.config.get('TESTING', False):
        logger.info("Skipping scheduler initialization in test environment")
        return

    # Skip in Flask debug reloader parent process (start only in child).
    if _is_werkzeug_reloader_parent():
        logger.info("Skipping scheduler initialization in Werkzeug reloader parent process")
        return

    # Allow explicit opt-out if needed.
    scheduler_enabled = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"
    if not scheduler_enabled:
        logger.info("Scheduler disabled by SCHEDULER_ENABLED=false")
        return

    # Ensure only one process in this container starts scheduler (e.g., Gunicorn workers).
    if not _acquire_scheduler_process_lock():
        logger.info("Another process already owns scheduler lock; skipping initialization")
        return
    
    # Check if scheduler is already running
    if scheduler.running:
        logger.info("Scheduler is already running, skipping initialization")
        return
    
    # Configure scheduler with persistent job store BEFORE initializing
    app.config['SCHEDULER_JOBSTORES'] = {
        'default': SQLAlchemyJobStore(url=app.config['SQLALCHEMY_DATABASE_URI'])
    }
    
    # Configure scheduler
    try:
        scheduler.init_app(app)
    except Exception as e:
        if "Scheduler is already running" in str(e):
            logger.info("Scheduler already initialized, skipping")
            return
        else:
            logger.error(f"Failed to initialize scheduler: {str(e)}")
            return
    
    # Add event listener to track job execution
    scheduler.add_listener(job_execution_listener, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED)
    
    # Configure scheduler settings for Docker environment
    app.config['SCHEDULER_API_ENABLED'] = os.getenv('SCHEDULER_API_ENABLED', 'true').lower() == 'true'
    app.config['SCHEDULER_TIMEZONE'] = os.getenv('SCHEDULER_TIMEZONE', 'UTC')

    # Remove stale persisted jobs that reference removed callables.
    try:
        with app.app_context():
            _clear_apscheduler_jobs(app)
    except Exception as e:
        logger.warning("Could not clear stale scheduler jobs during init: %s", str(e))
    
    # Add jobs
    scheduler.add_job(
        id='expire_forms',
        func=expire_forms_task,
        trigger='interval',
        hours=1,  # Run every hour
        replace_existing=True,
        max_instances=1,  # Prevent multiple instances running simultaneously
        misfire_grace_time=None
    )
    
    scheduler.add_job(
        id='cleanup_tokens',
        func=cleanup_tokens_task,
        trigger='cron',
        hour=2,  # Run at 2 AM daily
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=None
    )
    
    scheduler.add_job(
        id='cleanup_security_attempts',
        func=cleanup_security_attempts_task,
        trigger='interval',
        minutes=15,  # Run every 15 minutes to clean up expired attempts (1 hour old)
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=None
    )
    
    # Removed cleanup_expired_forms job: now we cancel directly at 24h

    scheduler.add_job(
        id='delete_old_cancelled_forms',
        func=delete_old_cancelled_forms_task,
        trigger='cron',
        hour=5,  # Run at 5 AM daily
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=None
    )
    
    # Clean up expired Flask-Session rows (only deletes sessions already past their expiry)
    scheduler.add_job(
        id='cleanup_expired_sessions',
        func=cleanup_expired_sessions_task,
        trigger='cron',
        hour=3,  # Run at 3 AM daily
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=None
    )
    
    # Clean up orphaned admin import temp files (validate-but-never-confirm leaves files on disk)
    scheduler.add_job(
        id='cleanup_orphaned_import_temp_files',
        func=cleanup_orphaned_import_temp_files_task,
        trigger='cron',
        hour=4,  # Run at 4 AM daily
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=None
    )
    
    # Start the scheduler
    try:
        scheduler.start()
        logger.info(
            "Scheduler started successfully with tasks: expire_forms, cleanup_tokens, "
            "cleanup_security_attempts, delete_old_cancelled_forms, cleanup_expired_sessions, "
            "cleanup_orphaned_import_temp_files"
        )
    except Exception as e:
        logger.error(f"Failed to start scheduler: {str(e)}")
        # Don't raise the exception - allow the app to start even if scheduler fails

def expire_forms_task():
    """Expire forms older than configured expiration time (default: 7 days)."""
    try:
        app = _get_task_app()
        with app.app_context():
            from app.services.form_status_service import FormStatusService
            service = FormStatusService()
            success, expired_count, error = service.expire_old_forms()

            if success and expired_count > 0:
                logger.info(f"Form expiration task: Expired {expired_count} forms")
            elif success:
                logger.debug("Form expiration task: No forms to expire")
            else:
                logger.error(f"Form expiration task error: {error}")
    except Exception as e:
        logger.error(f"Error in expire_forms_task: {str(e)}")

def cleanup_tokens_task():
    """Clean up expired email verification and password reset tokens."""
    try:
        app = _get_task_app()
        with app.app_context():
            email_tokens_cleaned = EmailVerificationToken.cleanup_expired_tokens()
            password_tokens_cleaned = PasswordResetToken.cleanup_expired_tokens()

            if email_tokens_cleaned > 0 or password_tokens_cleaned > 0:
                logger.info(f"Token cleanup task: Cleaned {email_tokens_cleaned} email tokens, {password_tokens_cleaned} password tokens")
            else:
                logger.debug("Token cleanup task: No tokens to clean")
    except Exception as e:
        logger.error(f"Error in cleanup_tokens_task: {str(e)}")

def cleanup_security_attempts_task():
    """Clean up expired security attempt records (older than 1 hour)."""
    try:
        app = _get_task_app()
        with app.app_context():
            cleaned_count = SecurityAttempt.cleanup_old_attempts(hours_to_keep=1)
            if cleaned_count > 0:
                logger.info(f"Security attempts cleanup task: Cleaned {cleaned_count} expired records (older than 1 hour)")
            else:
                logger.debug("Security attempts cleanup task: No expired records to clean")
    except Exception as e:
        logger.error(f"Error in cleanup_security_attempts_task: {str(e)}")

# Removed cleanup_expired_forms_task: no longer needed

def delete_old_cancelled_forms_task():
    """Delete cancelled forms older than 48 hours."""
    try:
        app = _get_task_app()
        with app.app_context():
            from app.services.form_status_service import FormStatusService
            service = FormStatusService()
            success, deleted_count, error = service.delete_old_cancelled_forms(hours=48)

            if success and deleted_count > 0:
                logger.info(f"Old cancelled forms deletion: Deleted {deleted_count} forms")
            elif success:
                logger.debug("Old cancelled forms deletion: No forms to delete")
            else:
                logger.error(f"Old cancelled forms deletion error: {error}")
    except Exception as e:
        logger.error(f"Error in delete_old_cancelled_forms_task: {str(e)}")


def cleanup_expired_sessions_task():
    """
    Delete expired rows from the Flask-Session table (flask_sessions).

    Only removes sessions whose expiry time is already in the past. Flask-Session
    sets expiry = now + PERMANENT_SESSION_LIFETIME when saving (e.g. 8h in prod,
    24h in dev), so we never delete a session that could still be valid.
    Uses TimeService for consistent UTC handling; DB columns are naive UTC, so we
    compare with naive UTC (TimeService.to_naive_utc).
    Safe to run in both development and production.
    """
    try:
        app = _get_task_app()
        with app.app_context():
            from flask import current_app
            from app.services.time_service import TimeService
            si = current_app.session_interface
            if not hasattr(si, 'sql_session_model') or si.sql_session_model is None:
                logger.warning("cleanup_expired_sessions: session interface has no sql_session_model, skipping")
                return
            model = si.sql_session_model
            # Only delete rows that have already expired (expiry <= now).
            # Sessions with expiry is NULL (legacy/non-permanent) are also removed.
            # Use TimeService and naive UTC so comparison matches DB (MySQL naive DATETIME).
            now_utc = TimeService.to_naive_utc(TimeService.get_current_utc())
            if now_utc is None:
                return
            deleted = model.query.filter(
                (model.expiry.is_(None)) | (model.expiry <= now_utc)
            ).delete(synchronize_session=False)
            db.session.commit()
            if deleted > 0:
                logger.info(f"Flask session cleanup: Deleted {deleted} expired session row(s)")
            else:
                logger.debug("Flask session cleanup: No expired sessions to delete")
    except Exception as e:
        logger.error(f"Error in cleanup_expired_sessions_task: {str(e)}", exc_info=True)
        try:
            db.session.rollback()
        except Exception:
            pass


def cleanup_orphaned_import_temp_files_task():
    """
    Delete orphaned admin import temp files from the system temp directory.
    
    When an admin validates a professionals or results import but never confirms
    (closes tab, session expires), the temp file is left on disk. This task
    removes files matching professionals_import_* and results_import_* that
    are older than IMPORT_TEMP_FILE_MAX_AGE_SECONDS (24 hours).
    """
    try:
        temp_dir = tempfile.gettempdir()
        now = time.time()
        cutoff = now - IMPORT_TEMP_FILE_MAX_AGE_SECONDS
        deleted_count = 0
        patterns = [
            os.path.join(temp_dir, 'professionals_import_*'),
            os.path.join(temp_dir, 'results_import_*'),
        ]
        for pattern in patterns:
            for path in glob.glob(pattern):
                try:
                    if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                        os.remove(path)
                        deleted_count += 1
                        logger.debug("Removed orphaned import temp file: %s", path)
                except OSError as e:
                    logger.warning("Could not remove orphaned import temp file %s: %s", path, e)
        if deleted_count > 0:
            logger.info("Orphaned import temp files cleanup: removed %d file(s)", deleted_count)
    except Exception as e:
        logger.error("Error in cleanup_orphaned_import_temp_files_task: %s", str(e), exc_info=True)
