"""Production server options, preserving the former Docker CMD defaults."""
import os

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
