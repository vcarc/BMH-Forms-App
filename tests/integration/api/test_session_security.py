"""A login ends at logout, when the password changes and when the account is deleted; nothing else is lost.

The logout with a request still running is tested on MySQL (test_mysql_transactions.py)."""
import pytest

from app.extensions import db
from app.models import User
from app.session_security import ACCOUNT_STAMP

PASSWORD = 'ConfirmedPass123!'


@pytest.fixture
def logged_in(client, confirmed_user):
    assert client.post('/login', data={'email': confirmed_user.email, 'password': PASSWORD}).location == '/home/'
    return client


def signed_in(client):
    return client.get('/dashboard/').status_code == 200


def change_password(user):
    user.set_password('AnotherPass456!')
    db.session.commit()


def test_a_password_change_ends_every_login_of_that_account_only(app, client, logged_in, confirmed_user, admin_user):
    other_device, administrator = app.test_client(), app.test_client()
    other_device.post('/login', data={'email': confirmed_user.email, 'password': PASSWORD})
    administrator.post('/login', data={'email': admin_user.email, 'password': 'AdminPass123!'})
    assert signed_in(logged_in) and signed_in(other_device)
    change_password(confirmed_user)
    assert not signed_in(logged_in) and not signed_in(other_device)
    assert signed_in(administrator)
    logged_in.post('/login', data={'email': confirmed_user.email, 'password': 'AnotherPass456!'})
    assert signed_in(logged_in)


def test_deleting_the_account_ends_its_login(logged_in, confirmed_user):
    db.session.delete(confirmed_user)
    db.session.commit()
    assert not signed_in(logged_in)
    with logged_in.session_transaction() as session:
        assert 'user_id' not in session and 'user_email' not in session


def test_answers_in_progress_and_opened_results_survive_the_end_of_the_login(logged_in, confirmed_user):
    kept = {'form_sessions': {'form1': {'answers': {'1': 3}}}, 'verified_shares': {'share': '2026-01-01T00:00:00'},
            'csrf_token': 'token', 'user_timezone': 'America/Sao_Paulo'}
    with logged_in.session_transaction() as session:
        session.update(kept, pending_forms={'patient_name': 'Someone'})
    change_password(confirmed_user)
    logged_in.get('/login')
    with logged_in.session_transaction() as session:
        assert {key: session.get(key) for key in kept} == kept
        assert not {'user_id', 'user_email', 'is_admin', 'full_name', ACCOUNT_STAMP, 'pending_forms'} & set(session)


def test_a_login_from_before_the_check_goes_on_and_then_ends_with_a_password_change(authenticated_client, confirmed_user):
    assert signed_in(authenticated_client)
    change_password(confirmed_user)
    assert not signed_in(authenticated_client)


def test_the_session_does_not_hold_the_password_hash(logged_in, confirmed_user):
    with logged_in.session_transaction() as session:
        assert confirmed_user.password_hash not in str(dict(session))


def test_an_old_email_given_to_an_administrator_does_not_make_the_previous_owner_one(client, authenticated_client, confirmed_user, admin_user):
    freed = confirmed_user.email
    confirmed_user.email = 'moved@example.test'
    db.session.flush()
    admin_user.email = freed
    db.session.commit()
    assert authenticated_client.get('/admin/database-manager').location == '/home/'


def test_an_administrator_whose_email_changes_keeps_the_access(admin_client, admin_user):
    db.session.get(User, admin_user.id).email = 'new-admin@example.test'
    db.session.commit()
    assert admin_client.get('/admin/database-manager').status_code == 200
