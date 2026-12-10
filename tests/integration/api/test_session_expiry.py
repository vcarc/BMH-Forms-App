"""A server-side session past its expiry no longer signs anyone in, and the scheduled clean-up removes only expired sessions."""
from datetime import timedelta

from app import tasks
from app.extensions import db
from app.services.time_service import TimeService


def session_rows(app):
    return app.session_interface.sql_session_model


def test_an_expired_session_is_refused_and_only_expired_rows_are_cleaned_up(app, client, authenticated_client):
    model = session_rows(app)
    assert authenticated_client.get('/dashboard/').status_code == 200
    signed_in = model.query.one()

    other = app.test_client()
    with other.session_transaction() as session:
        session['user_id'] = 999  # a second, still valid session
    assert model.query.count() == 2

    now = TimeService.to_naive_utc(TimeService.get_current_utc())
    signed_in.expiry = now - timedelta(minutes=1)
    db.session.commit()

    response = authenticated_client.get('/dashboard/')
    assert response.status_code == 302 and response.location.startswith('/login')

    tasks.cleanup_expired_sessions_task()
    db.session.expire_all()
    remaining = model.query.all()
    assert [row.session_id for row in remaining if row.expiry and row.expiry <= now] == []
    assert any(row.session_id != signed_in.session_id for row in remaining)
