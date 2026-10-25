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
        assert send.call_args.args == (sample_patient.email, first.code)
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
    assert send.call_args.args == (sample_patient.email, current.code)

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
    with patch('app.blueprints.shared_results.routes.FormResult') as model:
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
