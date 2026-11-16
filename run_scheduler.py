#!/usr/bin/env python3
"""Dedicated, signal-aware APScheduler process for production Compose."""
import os
from pathlib import Path
import signal
import sys
from threading import Event

# Holds this process's id, so the container healthcheck can find it without assuming it is PID 1.
READY_FILE = Path('/tmp/bmh-scheduler-ready')


def main() -> None:
    stop = Event()
    # Docker's init forwards the stop signal, but a handler is still needed: finish running jobs first.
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
        # Created with its final mode, so it is never readable by others, even briefly.
        descriptor = os.open(READY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, 'w') as ready:
            ready.write(str(os.getpid()))
        print('Scheduler process running (scheduler started successfully).', flush=True)
        stop.wait()
    finally:
        READY_FILE.unlink(missing_ok=True)
        scheduler.shutdown(wait=True)


if __name__ == '__main__':
    main()
