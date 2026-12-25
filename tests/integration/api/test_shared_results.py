"""Shared-result OTP journeys, identity boundaries and HTTP throttling."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import FormResult, OTPCode
from app.services.time_service import TimeService

AJAX = {'X-Requested-With': 'XMLHttpRequest'}


@pytest.fixture
def shared_result(sample_patient, confirmed_user, monkeypatch):
    now = datetime(2026, 1, 15, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(TimeService, 'get_current_utc', staticmethod(lambda: now))
    row = FormResult(patient_id=sample_patient.id, user_identifier=sample_patient.email,
                     professional_id=str(confirmed_user.id), form_name='form1',
                     submission_status='completed', share_id=uuid4().hex,
                     recipient_email=sample_patient.email,
                     form_data=json.dumps({str(q): '3' for q in range(1, 33)}),
                     created_at=now - timedelta(days=30))
    db.session.add(row)
    db.session.commit()
    return row


def test_old_shared_result_shows_verification_not_patient_data(client, shared_result, sample_patient):
    response = client.get(f'/verify-share/{shared_result.share_id}')
    assert response.status_code == 200
    assert b'id="otpForm"' in response.data
    assert sample_patient.name not in response.get_data(as_text=True)
    with client.session_transaction() as session:
        assert not session.get('verified_shares')


def test_request_verify_view_and_single_use_journey(client, app_context, shared_result, sample_patient):
    share = shared_result.share_id
    url = f'/request-otp/{share}'
    with patch('app.blueprints.shared_results.routes.send_otp_email', return_value=True) as send:
        response = client.post(url, data={'email': sample_patient.email}, headers=AJAX)
        assert response.status_code == 200
        assert response.json == {'success': True}
        first = OTPCode.query.filter_by(share_id=share).one()
        first_id = first.id
        assert send.call_args.args == (sample_patient.email, first.code, sample_patient.id)
        assert len(first.code) == 6 and first.code.isdigit()
        response = client.post(url, data={'email': sample_patient.email})
        assert response.status_code == 302
        assert response.location == f'/verify-share/{share}'
        assert send.call_count == 2
    db.session.refresh(first)
    assert first.is_used is True
    current = OTPCode.query.filter_by(share_id=share, is_used=False).one()
    assert current.id != first_id
    assert current.expires_at == (TimeService.get_current_utc() + timedelta(minutes=10)).replace(tzinfo=None)
    assert send.call_args.args == (sample_patient.email, current.code, sample_patient.id)

    response = client.post(f'/verify-share/{share}', data={'email': sample_patient.email, 'otp': current.code})
    assert response.status_code == 302
    assert response.location == f'/view-shared-result/{share}'
    db.session.refresh(current)
    assert current.is_used is True
    with client.session_transaction() as session:
        assert session['verified_shares'] == {
            share: (TimeService.get_current_utc() + timedelta(minutes=30)).replace(tzinfo=None).isoformat()}
    response = client.get(response.location)
    assert response.status_code == 200
    assert sample_patient.name in response.get_data(as_text=True)
    assert client.get(f'/verify-share/{share}').location == f'/view-shared-result/{share}'

    # A different browser cannot reuse a consumed code to gain access.
    with app_context.test_client() as other_client:
        response = other_client.post(f'/verify-share/{share}',
            data={'email': sample_patient.email, 'otp': current.code}, headers=AJAX)
        assert response.status_code == 400
        assert response.json['success'] is False
        with other_client.session_transaction() as session:
            assert not session.get('verified_shares')


@pytest.mark.parametrize('failure', ['wrong-code', 'expired', 'wrong-recipient', 'missing-fields'])
def test_invalid_verification_never_grants_access_or_consumes_code(client, shared_result, failure):
    row = OTPCode(share_id=shared_result.share_id, email=shared_result.recipient_email,
                  code='123456', expires_at=TimeService.get_current_utc() + timedelta(minutes=10))
    if failure == 'expired':
        row.expires_at = TimeService.get_current_utc() - timedelta(seconds=1)
    db.session.add(row)
    db.session.commit()
    data = {'email': row.email, 'otp': row.code}
    if failure == 'wrong-code':
        data['otp'] = '654321'
    elif failure == 'wrong-recipient':
        data['email'] = 'unrelated@example.test'
    elif failure == 'missing-fields':
        data.pop('otp')
    response = client.post(f'/verify-share/{shared_result.share_id}', data=data, headers=AJAX)
    assert response.status_code == (403 if failure == 'wrong-recipient' else 400)
    assert response.json['success'] is False
    db.session.refresh(row)
    assert row.is_used is False
    with client.session_transaction() as session:
        assert not session.get('verified_shares')
    response = client.get(f'/view-shared-result/{shared_result.share_id}')
    assert response.status_code == 302
    assert response.location == f'/verify-share/{shared_result.share_id}'


def test_view_requires_matching_unexpired_verification(client, shared_result):
    share = shared_result.share_id
    now = TimeService.get_current_utc()
    for verified in ({}, {'other-share': (now + timedelta(minutes=10)).isoformat()},
                     {share: (now - timedelta(seconds=1)).isoformat()},
                     {share: now.isoformat()}):
        with client.session_transaction() as session:
            session['verified_shares'] = verified
        response = client.get(f'/view-shared-result/{share}')
        assert response.status_code == 302
        assert response.location == f'/verify-share/{share}'
        with client.session_transaction() as session:
            assert share not in session.get('verified_shares', {})


@pytest.mark.parametrize('email', ['', 'unrelated@example.test'], ids=['missing', 'wrong-recipient'])
def test_otp_request_rejects_missing_or_unauthorized_recipient(client, shared_result, email):
    with patch('app.blueprints.shared_results.routes.send_otp_email') as send:
        response = client.post(f'/request-otp/{shared_result.share_id}', data={'email': email}, headers=AJAX)
    assert response.status_code == (403 if email else 400)
    assert response.json['success'] is False
    assert OTPCode.query.count() == 0
    send.assert_not_called()


def test_unknown_share_cannot_create_otp_or_view_results(client, app_context):
    with patch('app.blueprints.shared_results.routes.send_otp_email') as send:
        response = client.post('/request-otp/unknown', data={'email': 'recipient@example.test'}, headers=AJAX)
    assert response.status_code == 404
    assert response.json['success'] is False
    assert client.get('/verify-share/unknown').location == '/login'
    assert client.get('/view-shared-result/unknown').location == '/verify-share/unknown'
    assert OTPCode.query.count() == 0
    send.assert_not_called()


@pytest.mark.parametrize('endpoint,limit', [('verify-share', 10), ('request-otp', 5)])
def test_rate_limit_blocks_next_attempt_before_processing(client, shared_result, endpoint, limit):
    data = {'email': shared_result.recipient_email, 'otp': '000000'}
    with patch('app.blueprints.shared_results.routes.send_otp_email', return_value=True) as send:
        for _ in range(limit):
            response = client.post(f'/{endpoint}/{shared_result.share_id}', data=data, headers=AJAX)
            assert response.status_code == (400 if endpoint == 'verify-share' else 200)
        before = OTPCode.query.count()
        response = client.post(f'/{endpoint}/{shared_result.share_id}', data=data, headers=AJAX)
        assert response.status_code == 429
        assert OTPCode.query.count() == before
        assert send.call_count == (limit if endpoint == 'request-otp' else 0)
    with client.session_transaction() as session:
        assert not session.get('verified_shares')


def test_database_failure_returns_unavailable_without_internal_details(client, app, monkeypatch):
    monkeypatch.setitem(app.config, 'PROPAGATE_EXCEPTIONS', False)
    with patch('app.blueprints.shared_results.utils.FormResult') as model:
        model.query.filter_by.side_effect = RuntimeError('synthetic database failure')
        response = client.get('/verify-share/unknown')
    assert response.status_code == 503
    assert b'synthetic database failure' not in response.data


def test_otp_email_failure_is_reported_without_verifying_session(client, shared_result):
    with patch('app.blueprints.shared_results.routes.send_otp_email', return_value=False) as send:
        response = client.post(f'/request-otp/{shared_result.share_id}',
            data={'email': shared_result.recipient_email}, headers=AJAX)
    assert response.status_code == 500
    assert response.json['success'] is False
    send.assert_called_once()
    with client.session_transaction() as session:
        assert not session.get('verified_shares')


# --- Code generation, atomic single use and bounded guessing ------------------------------------

def make_code(share, email, code='123456', minutes=10, used=False):
    row = OTPCode(share_id=share, email=email, code=code, is_used=used,
                  expires_at=TimeService.get_current_utc() + timedelta(minutes=minutes))
    db.session.add(row)
    db.session.commit()
    return row


def verify(client, share, email, code, ip='203.0.113.10'):
    return client.post(f'/verify-share/{share}', data={'email': email, 'otp': code}, headers=AJAX,
                       environ_base={'REMOTE_ADDR': ip})


def test_generated_codes_are_six_digits_from_the_secure_generator_and_keep_leading_zeros():
    from app.blueprints.shared_results import utils
    codes = {utils.generate_otp_code() for _ in range(300)}
    assert all(len(c) == 6 and c.isdigit() for c in codes)
    assert len(codes) > 250
    with patch.object(utils.secrets, 'randbelow', return_value=7) as secure:
        assert utils.generate_otp_code() == '000007'
    secure.assert_called_once_with(10 ** 6)
    # The predictable generator is not involved at all.
    with patch('random.choices', side_effect=AssertionError('predictable generator used')):
        assert len(utils.generate_otp_code()) == 6


def test_a_record_in_the_previous_release_format_is_accepted_and_new_codes_stay_compatible(client, shared_result):
    from app.blueprints.shared_results.utils import generate_otp_code, create_otp_record
    share, email = shared_result.share_id, shared_result.recipient_email
    legacy = make_code(share, email, code='004321')           # plain six characters, as the previous release wrote them
    assert verify(client, share, email, '004321').status_code == 302
    db.session.refresh(legacy)
    assert legacy.is_used is True

    # A code issued by this release is stored exactly as before, so the previous release's own check accepts it.
    issued = create_otp_record(share, email, generate_otp_code())
    assert len(issued.code) == 6 and issued.code.isdigit() and issued.is_used is False
    previous_release_lookup = OTPCode.query.filter_by(share_id=share, email=email, code=issued.code, is_used=False).first()
    assert previous_release_lookup is not None
    assert previous_release_lookup.expires_at > TimeService.get_current_utc().replace(tzinfo=None)
    # A consumed code never becomes usable again, for either release.
    with client.session_transaction() as session:
        session.pop('verified_shares', None)
    assert verify(client, share, email, issued.code).status_code == 302
    db.session.refresh(issued)
    assert issued.is_used is True
    assert OTPCode.query.filter_by(share_id=share, email=email, code=issued.code, is_used=False).first() is None


def test_a_code_consumed_between_the_check_and_the_claim_cannot_grant_access(client, shared_result):
    """The check and the marking used are one atomic claim: a concurrent winner leaves the loser with nothing."""
    from app.blueprints.shared_results import routes
    share, email = shared_result.share_id, shared_result.recipient_email
    row = make_code(share, email)
    real = routes.validate_otp

    def validate_then_lose_the_race(*args):
        outcome = real(*args)
        OTPCode.query.filter_by(id=row.id).update({'is_used': True})   # another request consumed it meanwhile
        db.session.commit()
        return outcome

    with patch.object(routes, 'validate_otp', side_effect=validate_then_lose_the_race):
        response = verify(client, share, email, '123456')
    assert response.status_code == 400 and response.json['success'] is False
    with client.session_transaction() as session:
        assert not session.get('verified_shares')





def test_a_code_is_valid_up_to_and_including_its_expiry_instant_and_not_after(client, shared_result, monkeypatch):
    share, email = shared_result.share_id, shared_result.recipient_email
    now = TimeService.get_current_utc()
    at_the_limit = make_code(share, email, code='555551')
    at_the_limit.expires_at = now.replace(tzinfo=None)                       # exactly now
    just_expired = make_code(share, email, code='555552')
    just_expired.expires_at = (now - timedelta(seconds=1)).replace(tzinfo=None)
    db.session.commit()
    assert verify(client, share, email, '555552').status_code == 400
    db.session.refresh(just_expired)
    assert just_expired.is_used is False
    assert verify(client, share, email, '555551').status_code == 302


def test_a_code_that_expires_between_the_check_and_the_claim_is_not_consumed_and_grants_nothing(client, shared_result, monkeypatch):
    from app.blueprints.shared_results import routes
    share, email = shared_result.share_id, shared_result.recipient_email
    row = make_code(share, email, code='666661')
    now = TimeService.get_current_utc()
    clock = {'now': now}
    monkeypatch.setattr(TimeService, 'get_current_utc', staticmethod(lambda: clock['now']))
    real = routes.validate_otp

    def validate_then_let_the_code_expire(*args):
        outcome = real(*args)
        assert outcome[0] is True                       # it was valid when looked up
        clock['now'] = now + timedelta(minutes=11)      # ...and is past its 10 minutes when claimed
        return outcome

    with patch.object(routes, 'validate_otp', side_effect=validate_then_let_the_code_expire):
        response = verify(client, share, email, '666661')
    assert response.status_code == 400 and response.json['success'] is False
    db.session.refresh(row)
    assert row.is_used is False
    with client.session_transaction() as session:
        assert not session.get('verified_shares')


def test_the_expiry_policy_is_unchanged_ten_minutes_from_issuance(client, shared_result):
    from app.blueprints.shared_results.utils import create_otp_record
    row = create_otp_record(shared_result.share_id, shared_result.recipient_email, '123456')
    assert row.expires_at == (TimeService.get_current_utc() + timedelta(minutes=10)).replace(tzinfo=None)


@pytest.mark.parametrize('email,sent', [(None, True), ('unrelated@example.test', False)], ids=['sent', 'refused'])
def test_a_code_request_from_the_page_leaves_no_message_for_other_tabs(client, shared_result, email, sent):
    """The page shows the JSON answer itself; a flashed copy would wait in the shared session and appear on whatever page any tab opens next."""
    with patch('app.blueprints.shared_results.routes.send_otp_email', return_value=True):
        response = client.post(f'/request-otp/{shared_result.share_id}', data={'email': email or shared_result.recipient_email}, headers=AJAX)
    assert response.json['success'] is sent
    with client.session_transaction() as session:
        assert not session.get('_flashes')


def test_a_code_request_without_the_page_script_still_reports_by_flash(client, shared_result):
    with patch('app.blueprints.shared_results.routes.send_otp_email', return_value=True):
        response = client.post(f'/request-otp/{shared_result.share_id}', data={'email': shared_result.recipient_email})
    assert response.status_code == 302
    with client.session_transaction() as session:
        assert [tuple(item) for item in session.get('_flashes', [])] == [('success', 'Código enviado com sucesso!')]


def test_viewing_a_result_creates_no_link(authenticated_client, shared_result):
    shared_result.share_id = shared_result.recipient_email = None
    db.session.commit()
    page = authenticated_client.get(f'/resultados/{shared_result.short_id}')
    assert page.status_code == 200 and b'id="send-patient-link"' in page.data  # it still offers to send the result
    db.session.refresh(shared_result)
    assert shared_result.share_id is None


def test_a_link_opens_nothing_until_the_professional_sends_the_result(client, authenticated_client, shared_result, sample_patient):
    shared_result.recipient_email = None  # viewing a result used to create its link
    db.session.commit()
    share = shared_result.share_id
    db.session.add(OTPCode(share_id=share, email=sample_patient.email, code='123456',
                           expires_at=TimeService.get_current_utc() + timedelta(minutes=10)))
    db.session.commit()
    with authenticated_client.session_transaction() as session:
        professional = dict(session)
        session.clear()
        session['verified_shares'] = {share: '2999-01-01T00:00:00'}
    assert client.get(f'/view-shared-result/{share}').location == '/login'
    with client.session_transaction() as session:
        session.clear()
    with patch('app.blueprints.shared_results.routes.send_otp_email', return_value=True) as code:
        assert client.get(f'/verify-share/{share}').location == '/login'
        assert client.post(f'/request-otp/{share}', data={'email': sample_patient.email}, headers=AJAX).status_code == 404
        assert client.post(f'/verify-share/{share}', data={'email': sample_patient.email, 'otp': '123456'}).location == '/login'
        code.assert_not_called()
        with client.session_transaction() as session:
            assert not session.get('verified_shares')
            session.update(professional)
        with patch('app.blueprints.results.utils.send_email', return_value=True) as sent:
            response = client.post(f'/resultados/{shared_result.short_id}/enviar-email', json={'email': sample_patient.email})
        assert response.json['success'] is True and f'/verify-share/{share}' in sent.call_args.kwargs['html_body']
        with client.session_transaction() as session:
            session.clear()
        assert client.post(f'/request-otp/{share}', data={'email': sample_patient.email}, headers=AJAX).status_code == 200
    otp = OTPCode.query.filter_by(share_id=share, is_used=False).one().code
    opened = client.post(f'/verify-share/{share}', data={'email': sample_patient.email, 'otp': otp}, follow_redirects=True)
    assert opened.status_code == 200 and sample_patient.name in opened.get_data(as_text=True)


def test_the_code_goes_to_the_stored_address_not_to_the_typed_one(client, shared_result):
    shared_result.recipient_email = 'kate@example.test'
    db.session.commit()
    with patch('app.blueprints.shared_results.routes.send_otp_email', return_value=True) as send:
        # The Kelvin sign becomes a plain "k" in lower case, but it is another mailbox.
        client.post(f'/request-otp/{shared_result.share_id}', data={'email': '\u212aate@example.test'}, headers=AJAX)
    assert send.call_args.args[0] == 'kate@example.test'
