"""Production server options, preserving the former Docker CMD defaults."""
import os
import signal

from gunicorn.glogging import Logger

from log_redaction import redact_path, redact_referer, redact_target

bind = '0.0.0.0:5000'
workers = int(os.environ.get('GUNICORN_WORKERS') or 2)
threads = int(os.environ.get('GUNICORN_THREADS') or 8)
raw_env = [f'GUNICORN_THREADS={threads}']  # pdf_utils.py keeps half of the threads free for other pages
worker_class = os.environ.get('GUNICORN_WORKER_CLASS') or 'sync'
timeout = int(os.environ.get('GUNICORN_TIMEOUT') or 120)
keepalive = 2
max_requests = 1000
max_requests_jitter = 100
# Gunicorn 25.1+ opens a runtime control socket for the gunicornc tool, in the home directory by default. Nothing here uses it, and the
# application user cannot write there, so it only logged a permission error at start-up.
control_socket_disable = True
accesslog = '-'
errorlog = '-'
loglevel = 'info'


class RedactingLogger(Logger):
    """Gunicorn's own access log names the request line and the Referer, so it hides what the application's logs hide (log_redaction.py)."""

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        path, query = environ.get('PATH_INFO', ''), environ.get('QUERY_STRING', '')
        atoms['U'] = redact_path(path)
        atoms['q'] = '[redacted]' if query else ''
        atoms['r'] = f"{environ['REQUEST_METHOD']} {redact_target(path, query)} {environ['SERVER_PROTOCOL']}"
        atoms['f'] = atoms['{referer}i'] = redact_referer(environ.get('HTTP_REFERER'))
        return atoms


logger_class = RedactingLogger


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
