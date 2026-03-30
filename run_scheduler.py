#!/usr/bin/env python3
"""
Dedicated process entrypoint for the APScheduler in production.
Loads the Flask app (which starts the scheduler when SCHEDULER_ENABLED=true)
and blocks the main thread so the process stays alive.
Run this in a separate container from Gunicorn so the scheduler is not
competing with request handling.
"""
import signal
import sys


def main() -> None:
    from app import create_app

    app = create_app()
    with app.app_context():
        from app.extensions import scheduler
        if not scheduler.running:
            print("Scheduler did not start (check SCHEDULER_ENABLED and logs).", file=sys.stderr)
            sys.exit(1)
        print("Scheduler process running (scheduler started successfully).")

    # Keep process alive; scheduler runs in background threads.
    try:
        signal.pause()
    except AttributeError:
        # Windows has no signal.pause()
        import time
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
