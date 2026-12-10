"""What an application log may say about a request: its shape, never the credentials in it.

Several links are credentials (a shared result link opens patient results; password reset and email confirmation links change accounts) and query
strings carry form tokens and search terms with patient names. The Nginx access log hides them with the maps in nginx/prod/templates/default.conf.template;
the application and Gunicorn logs apply the same rules here, so no log keeps what another one hides.
"""
import re

# The first segment of each address whose remainder is a credential (a token, or the identifier of a shared result).
CREDENTIAL_ROUTES = ('shared-result', 'reset-password', 'redefinir-senha', 'confirmar-email',
                     'verify-share', 'request-otp', 'view-shared-result')
_CREDENTIAL_PATH = re.compile(r'^/(' + '|'.join(CREDENTIAL_ROUTES) + r')/.*$', re.S)
_ORIGIN = re.compile(r'^(https?://[^/?#]+)')


def redact_path(path):
    """The path with everything after a credential route replaced: /reset-password/<token> becomes /reset-password/[redacted]."""
    return _CREDENTIAL_PATH.sub(r'/\1/[redacted]', path or '')


def redact_target(path, query=''):
    """The path as redact_path gives it, and a query string reduced to a marker that one was sent."""
    return redact_path(path) + ('?[redacted]' if query else '')


def redact_referer(referer):
    """A Referer reduced to its origin: the browser sends the whole previous address, which may be any of the above."""
    match = _ORIGIN.match(referer or '')
    return match.group(1) if match else '-'
