"""/api/timezone accepts what the browser really sends (an IANA name and a UTC offset in minutes) and nothing else."""
import pytest

from app.services.time_service import TimeService


def post(client, payload):
    return client.post('/api/timezone', json=payload)


def stored(client):
    with client.session_transaction() as session:
        return session.get('user_timezone'), session.get('user_timezone_offset')


@pytest.mark.parametrize('name', ['America/Sao_Paulo', 'UTC', 'Europe/Lisbon', 'Asia/Kolkata', 'Asia/Calcutta', 'Etc/GMT+3'])
def test_valid_iana_names_are_stored_and_used(app, client, name):
    response = post(client, {'timezone': name, 'offset': -180})
    assert response.status_code == 200 and response.json == {'success': True}
    assert stored(client) == (name, -180)
    with app.test_request_context():
        from flask import session
        session['user_timezone'] = name
        assert TimeService._get_user_timezone() == name


@pytest.mark.parametrize('offset', [0, -180, 180, 330, -210, 345, -720, 840])
def test_legitimate_numeric_offsets_including_half_hour_zones_are_stored(client, offset):
    assert post(client, {'offset': offset}).json == {'success': True}
    assert stored(client) == (None, offset)


@pytest.mark.parametrize('payload', [
    {'timezone': 'Mars/Phobos'}, {'timezone': 'america/sao_paulo'}, {'timezone': ' UTC'}, {'timezone': ''},
    {'timezone': 'A' * 5000}, {'timezone': 'UTC\x00'}, {'timezone': '../../etc/passwd'}, {'timezone': ['UTC']},
    {'timezone': {'$ne': 1}}, {'timezone': 5}, {'timezone': True},
    {'offset': 99999}, {'offset': -721}, {'offset': 841}, {'offset': 'abc'}, {'offset': '180'}, {'offset': 180.5},
    {'offset': True}, {'offset': [0]},
    {'timezone': 'UTC', 'offset': 'x'}, {'timezone': 'Nowhere/City'},
], ids=lambda p: repr(p)[:40])
def test_invalid_values_are_rejected_with_a_safe_error_and_nothing_is_stored(client, payload):
    before = stored(client)
    response = post(client, payload)
    assert response.status_code == 400
    assert response.json == {'success': False, 'error': 'Fuso horário inválido.'}
    assert stored(client) == before


@pytest.mark.parametrize('kwargs', [{'data': 'not json', 'content_type': 'application/json'},
                                    {'data': '[1, 2]', 'content_type': 'application/json'},
                                    {'data': 'timezone=UTC', 'content_type': 'application/x-www-form-urlencoded'}])
def test_non_object_or_non_json_bodies_are_rejected_without_exception_text(client, kwargs):
    response = client.post('/api/timezone', **kwargs)
    assert response.status_code in (400, 415)
    assert b'Traceback' not in response.data and b'NoneType' not in response.data and b'object has no' not in response.data
    assert stored(client) == (None, None)


def test_a_rejected_update_keeps_the_previous_valid_preference(client):
    assert post(client, {'timezone': 'Europe/Lisbon', 'offset': 0}).status_code == 200
    assert post(client, {'timezone': 'Mars/Phobos', 'offset': 99999}).status_code == 400
    assert stored(client) == ('Europe/Lisbon', 0)


@pytest.mark.parametrize('payload', [{}, {'timezone': None, 'offset': None}, {'unrelated': 'x'}])
def test_a_body_without_timezone_or_offset_changes_nothing_and_succeeds_as_before(client, payload):
    assert post(client, {'timezone': 'Europe/Lisbon', 'offset': 0}).status_code == 200
    response = post(client, payload)
    assert response.status_code == 200 and response.json == {'success': True}
    assert stored(client) == ('Europe/Lisbon', 0)


def test_a_well_formed_zone_unknown_to_the_server_still_records_the_browsers_offset_and_keeps_the_stored_zone(client):
    """A browser newer than the server's tz database must not lose its offset or an earlier valid preference."""
    assert post(client, {'timezone': 'Europe/Lisbon', 'offset': 0}).status_code == 200
    response = post(client, {'timezone': 'Antarctica/Newly_Created', 'offset': 330})
    assert response.status_code == 200 and response.json == {'success': True}
    assert stored(client) == ('Europe/Lisbon', 330)
    fresh = client.application.test_client()
    assert post(fresh, {'timezone': 'Antarctica/Newly_Created', 'offset': -180}).status_code == 200
    assert stored(fresh) == (None, -180)
