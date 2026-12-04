"""Production server options, preserving the former Docker CMD defaults."""
import os
import signal

bind = '0.0.0.0:5000'
workers = int(os.environ.get('GUNICORN_WORKERS') or 2)
threads = int(os.environ.get('GUNICORN_THREADS') or 2)
worker_class = os.environ.get('GUNICORN_WORKER_CLASS') or 'sync'
timeout = int(os.environ.get('GUNICORN_TIMEOUT') or 120)
keepalive = 2
max_requests = 1000
max_requests_jitter = 100
accesslog = '-'
errorlog = '-'
loglevel = 'info'


def post_fork(server, worker):
    """Let a worker that is still starting be stopped at once.

    A new worker keeps the master's signal handlers, which only queue a signal in the master's own bookkeeping, until Gunicorn installs its own
    (after it has set up the process). A SIGTERM that reaches the worker in between is lost: the worker keeps running until the master gives up on it
    after graceful_timeout (30 s) and kills it, so stopping a container soon after it starts could take that long (benoitc/gunicorn#1910, closed
    without a fix; the structure is the same in 27.0). The default action ends a worker that has nothing to finish yet. This runs as early as
    Gunicorn allows, and a worker that Gunicorn has initialised replaces these with its graceful handlers.
    """
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT):
        signal.signal(number, signal.SIG_DFL)
