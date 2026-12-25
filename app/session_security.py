"""A login ends when it should: at logout, when the account's password changes and when the account is deleted."""
import hashlib
import hmac
from datetime import datetime

from flask import current_app, session
from flask_session.base import retry_query
from flask_session.sqlalchemy import SqlAlchemySessionInterface

from app.extensions import db

ACCOUNT_STAMP = 'account_stamp'
# What a browser keeps without a login: answers in progress, results opened by email code, its CSRF token and time zone.
ANONYMOUS_KEYS = frozenset({'_permanent', '_flashes', 'csrf_token', 'form_sessions', 'verified_shares',
                            'user_timezone', 'user_timezone_offset'})


class StoredSessionInterface(SqlAlchemySessionInterface):
    """Flask-Session inserts a session whose row is gone, so a request still running at logout brought the login back.
    A session that came from the database is only ever updated."""

    def open_session(self, app, request):
        opened = super().open_session(app, request)
        # The cookie starts with the identifier of the session it opened; a session that was not found gets a new one.
        cookie = request.cookies.get(app.config['SESSION_COOKIE_NAME'], '')
        opened.stored_sid = opened.sid if cookie.startswith(opened.sid) else None
        return opened

    def _upsert_session(self, session_lifetime, session, store_id):
        if getattr(session, 'stored_sid', None) == session.sid:
            self._update_stored_session(session_lifetime, session, store_id)
        else:  # new, or given a new identifier at login
            super()._upsert_session(session_lifetime, session, store_id)

    @retry_query()
    def _update_stored_session(self, session_lifetime, session, store_id):
        model = self.sql_session_model
        try:
            # One statement: a logout cannot come between a check and the write.
            model.query.filter_by(session_id=store_id).update(
                {model.data: self.serializer.encode(session), model.expiry: datetime.utcnow() + session_lifetime},
                synchronize_session=False)
            self.client.session.commit()
        except Exception:
            self.client.session.rollback()
            raise


def account_stamp(user):
    """Changes with the account's password. Only this value is kept in the session, never the password hash."""
    key = current_app.secret_key
    return hmac.new(key.encode() if isinstance(key, str) else key, (user.password_hash or '').encode(), hashlib.sha256).hexdigest()


def end_login_of_changed_account():
    """Before each request: a login whose account was deleted or got another password is no longer a login."""
    user_id = session.get('user_id')
    if user_id is None:
        return
    from app.models import User
    user = db.session.get(User, user_id)
    if user and ACCOUNT_STAMP not in session:
        session[ACCOUNT_STAMP] = account_stamp(user)  # a login from before this check existed goes on
    elif not user or not hmac.compare_digest(session[ACCOUNT_STAMP], account_stamp(user)):
        for key in set(session) - ANONYMOUS_KEYS:
            del session[key]
