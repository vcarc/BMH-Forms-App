"""SQL injection against the real MySQL: hostile text in every kind of input that reaches a query changes nothing and reveals nothing.

Run against the disposable MySQL test container, never a production URL (BMH_TEST_MYSQL_PORT=<loopback port>).
"""
import os
import time

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL

from app import create_app
from app.extensions import db
from app.models import FormResult, Patient, User
from config import ProductionConfig

pytestmark = [pytest.mark.needs_mysql,
              pytest.mark.skipif(not os.getenv('BMH_TEST_MYSQL_PORT'), reason='Requires disposable MySQL test port')]

PAYLOADS = [
    "' OR '1'='1", "' OR 1=1 -- ", "') OR ('1'='1", '" OR ""="', "'; DROP TABLE patient; -- ", "1; DELETE FROM user; -- ",
    "' UNION SELECT id, email, password_hash, 1, 1, 1, 1, 1 FROM user -- ", "' AND SLEEP(3) -- ", "\\' OR 1=1 -- ", "admin'-- ",
    "x' OR is_admin = 1 -- ", "%27%20OR%201%3D1", "Robert'); DROP TABLE form_result;--",
]
PASSWORD = 'Synthetic-Pass-123!'
SECRET = 'Paciente-De-Outro-Profissional'
LEAK_MARKERS = ('sqlalchemy', 'pymysql', 'traceback', 'sql syntax', 'you have an error in your sql', 'operationalerror', 'programmingerror')


@pytest.fixture(scope='module')
def mysql_app():
    url = URL.create('mysql+pymysql', username='bmh_test', password='synthetic-test-user', host='127.0.0.1',
                     port=int(os.environ['BMH_TEST_MYSQL_PORT']), database='bmh_injection_test')
    application = create_app({
        'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'SQLALCHEMY_DATABASE_URI': url,
        'SQLALCHEMY_ENGINE_OPTIONS': ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS, 'SQLALCHEMY_TRACK_MODIFICATIONS': False,
        'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False, 'SESSION_SQLALCHEMY_TABLE': 'injection_test_sessions',
        'CACHE_TYPE': 'NullCache', 'RATELIMIT_ENABLED': False, 'WTF_CSRF_ENABLED': False,
    })
    with application.app_context():
        db.drop_all()
        db.create_all()
        people = {}
        for index, (role, admin) in enumerate((('owner', False), ('other', False), ('admin', True)), 1):
            user = User(id=index, email=f'{role}@example.test', full_name=f'Synthetic {role.title()}', cpf=f'2000000000{index}', is_confirmed=True, is_admin=admin)
            user.set_password(PASSWORD)
            db.session.add(user)
            people[role] = index
        db.session.flush()
        db.session.add_all([Patient(id=1, name='Maria Souza', email='maria@example.test', professional_id=1),
                            Patient(id=2, name="D'Ávila Filho", email='davila@example.test', professional_id=1),
                            Patient(id=3, name=SECRET, email='secret@example.test', professional_id=2)])
        db.session.flush()
        for patient_id, owner in ((1, 1), (3, 2)):
            db.session.add(FormResult(form_name='form1', user_identifier=f'p{patient_id}@example.test', patient_id=patient_id,
                                      professional_id=str(owner), form_token=f'token-{patient_id}', submission_status='completed'))
        db.session.commit()
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


def snapshot(mysql_app):
    with mysql_app.app_context():
        tables = set(inspect(db.engine).get_table_names())
        counts = {name: db.session.execute(text(f'SELECT COUNT(*) FROM `{name}`')).scalar() for name in ('user', 'patient', 'form_result')}
        flags = [tuple(row) for row in db.session.execute(text('SELECT id, email, is_admin, password_hash FROM user ORDER BY id'))]
        patients = [tuple(row) for row in db.session.execute(text('SELECT id, name, professional_id FROM patient ORDER BY id'))]
        db.session.remove()
    return tables, counts, flags, patients


def signed_in(mysql_app, role):
    client = mysql_app.test_client()
    with mysql_app.app_context():
        user = db.session.get(User, {'owner': 1, 'other': 2, 'admin': 3}[role])
        with client.session_transaction() as session:
            session.update(user_id=user.id, user_email=user.email, is_admin=bool(user.is_admin), full_name=user.full_name)
    return client


def assert_clean(response, seconds, payload):
    body = response.get_data(as_text=True)
    assert response.status_code < 500, (payload, response.status_code)
    assert seconds < 2.5, f'{payload!r} ran {seconds:.1f}s: the SLEEP was executed'
    for marker in LEAK_MARKERS:
        assert marker.lower() not in body.lower().replace('mysql://', ''), (payload, marker)
    assert SECRET not in body, (payload, 'another professional\'s patient was returned')


def timed(call):
    start = time.monotonic()
    response = call()
    return response, time.monotonic() - start


def test_hostile_input_in_every_query_path_changes_nothing_and_reveals_nothing(mysql_app):
    before = snapshot(mysql_app)
    owner, admin, anonymous = signed_in(mysql_app, 'owner'), signed_in(mysql_app, 'admin'), mysql_app.test_client()
    for payload in PAYLOADS:
        calls = [
            lambda: anonymous.post('/login', data={'email': payload, 'password': payload}),
            lambda: anonymous.post('/login', data={'email': f'owner@example.test{payload}', 'password': PASSWORD}),
            lambda: anonymous.post('/login', data={'email': 'owner@example.test', 'password': payload}),
            lambda: anonymous.post('/esqueci-senha', data={'email': payload}),
            lambda: anonymous.post('/verificar-email', data={'email': payload}),
            lambda: anonymous.post('/verificar-cpf', data={'cpf': payload}),
            lambda: anonymous.post('/verificar-nome', data={'full_name': payload}),
            lambda: anonymous.post('/criar-conta', data={'cpf': payload, 'full_name': payload, 'email': payload, 'password': payload,
                                                          'confirm_password': payload, 'terms': 'on'}),
            lambda: owner.get('/dashboard/', query_string={'patient_id': payload, 'form_name': payload, 'date_range': payload, 'status': payload}),
            lambda: owner.get('/comparativo/api/comparable-forms', query_string={'patient_id': payload, 'form_name': payload}),
            lambda: admin.get('/admin/database-manager', query_string={'search': payload, 'type': payload}),
            lambda: admin.get('/admin/patients-data-table/1', query_string={'search': payload, 'page': payload}),
            lambda: admin.get('/admin/patients-data/' + '1'),
        ]
        for call in calls:
            response, seconds = timed(call)
            assert_clean(response, seconds, payload)
    assert snapshot(mysql_app) == before, 'a hostile input changed or removed data, or the schema'


@pytest.mark.parametrize('payload', PAYLOADS)
def test_no_hostile_login_is_authenticated(mysql_app, payload):
    for email, password in ((payload, payload), (f"owner@example.test{payload}", PASSWORD), ('owner@example.test', payload),
                            (f"' OR is_admin=1 -- ", 'x'), ("admin@example.test' -- ", 'x')):
        client = mysql_app.test_client()
        client.post('/login', data={'email': email, 'password': password})
        with client.session_transaction() as session:
            assert 'user_id' not in session, (email, password)
        assert client.get('/home/').status_code == 302


def test_a_hostile_search_matches_nothing_and_a_real_search_still_finds_the_right_records(mysql_app):
    admin, owner = signed_in(mysql_app, 'admin'), signed_in(mysql_app, 'owner')

    def listed(search):
        return admin.get('/admin/database-manager', query_string={'search': search, 'type': 'all'}).get_data(as_text=True).count('@example.test')

    nothing = listed('no-such-person-anywhere')
    for payload in PAYLOADS:
        assert listed(payload) == nothing, f'{payload!r} matched records it should not'
    assert listed('Synthetic Owner') > nothing
    # A legitimate filter still returns the professional's own patient, and another professional's patient is never shown by id.
    assert 'Maria Souza' in owner.get('/dashboard/', query_string={'patient_id': 1}).get_data(as_text=True)
    assert SECRET not in owner.get('/dashboard/', query_string={'patient_id': 3}).get_data(as_text=True)
