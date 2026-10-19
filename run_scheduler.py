#!/usr/bin/env python3
"""Dedicated, signal-aware APScheduler process for production Compose."""
from pathlib import Path
import signal
import sys
from threading import Event

READY_FILE = Path('/tmp/bmh-scheduler-ready')


def main() -> None:
    stop = Event()
    # PID 1 needs explicit signal handlers. Finish running jobs before exiting.
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    READY_FILE.unlink(missing_ok=True)

    from app import create_app
    from app.extensions import scheduler

    app = create_app()
    with app.app_context():
        if not scheduler.running:
            print('Scheduler did not start (check SCHEDULER_ENABLED and logs).', file=sys.stderr)
            sys.exit(1)

    try:
        READY_FILE.touch(mode=0o600)
        print('Scheduler process running (scheduler started successfully).', flush=True)
        stop.wait()
    finally:
        READY_FILE.unlink(missing_ok=True)
        scheduler.shutdown(wait=True)


if __name__ == '__main__':
    main()
