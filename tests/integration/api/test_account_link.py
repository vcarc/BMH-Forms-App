""""Enviar link" on the database page, against the real MySQL: the email is validated and saved as Editar saves it, the account
creation link is sent once, and a professional who already has an account is never changed.

Run against the disposable MySQL test container, never a production URL (BMH_TEST_MYSQL_PORT=<loopback port>).
"""
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL

from app import create_app
from app.extensions import cache, db
from app.models import CVSMember, User
from config import ProductionConfig

pytestmark = [pytest.mark.needs_mysql,
              pytest.mark.skipif(not os.getenv('BMH_TEST_MYSQL_PORT'), reason='Requires disposable MySQL test port')]

ADMIN = 'admin@example.test'
SENT = 'Link de cadastro enviado para {}.'
NOT_SENT = 'Email salvo, mas não foi possível enviar o link. Tente novamente.'
RECENT = 'O link já foi enviado há pouco. Aguarde um minuto para reenviar.'
IN_USE = 'Um usuário com este email já existe.'
HAS_ACCOUNT = 'Este profissional já criou a conta. Nada foi alterado.'


@pytest.fixture(scope='module')
def mysql_app():
    url = URL.create('mysql+pymysql', username='bmh_test', password='synthetic-test-user', host='127.0.0.1',
                     port=int(os.environ['BMH_TEST_MYSQL_PORT']), database='bmh_account_link_test')
    application = create_app({
        'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'SQLALCHEMY_DATABASE_URI': url,
        'SQLALCHEMY_ENGINE_OPTIONS': ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS, 'SQLALCHEMY_TRACK_MODIFICATIONS': False,
        'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False, 'SESSION_SQLALCHEMY_TABLE': 'account_link_test_sessions',
        # A cache that keeps keys, so the resend guard is exercised (Redis in production; its atomicity is tested with Redis).
        'CACHE_TYPE': 'SimpleCache', 'RATELIMIT_ENABLED': False, 'WTF_CSRF_ENABLED': False,
    })
    with application.app_context():
        db.drop_all()
        db.create_all()
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


@pytest.fixture
def site(mysql_app):
    """Each test starts from the four kinds of row the page shows, and an administrator."""
    with mysql_app.app_context():
        for table in ('user', 'cvs_member'):
            db.session.execute(text(f'DELETE FROM `{table}`'))
        admin = User(email=ADMIN, full_name='Synthetic Admin', cpf='401.002.001-68', is_confirmed=True, is_admin=True)
        admin.set_password('Synthetic-Pass-123!')
        registered = User(email='registered@example.test', full_name='Bruno Lima', cpf='401.002.002-49', is_confirmed=True)
        registered.set_password('Synthetic-Pass-123!')
        db.session.add_all([
            admin, registered,
            User(email='ana@example.test', full_name="Ana D'Ávila Souza", cpf='401.002.003-20', is_preregistered=True),
            User(email=None, full_name='Carla Dias', cpf='401.002.004-00', is_preregistered=True),
            CVSMember(full_name='Davi Rocha', cpf='401.002.005-91', id_dav='DAV-5'),
        ])
        db.session.commit()
        cache.clear()
        db.session.remove()
    return mysql_app


def ids(site):
    with site.app_context():
        found = {user.cpf: f'user_{user.id}' for user in User.query.all()}
        found['401.002.005-91'] = str(CVSMember.query.filter_by(cpf='401.002.005-91').one().id)
        db.session.remove()
    return found


def user(site, cpf):
    with site.app_context():
        row = db.session.execute(text('SELECT email, password_hash, is_preregistered, is_cvs_member, full_name FROM user '
                                      'WHERE cpf = :cpf'), {'cpf': cpf}).mappings().first()
        db.session.remove()
    return dict(row) if row else None


def as_admin(site, email=ADMIN):
    client = site.test_client()
    with site.app_context():
        person = User.query.filter_by(email=email).one()
        with client.session_transaction() as session:
            session.update(user_id=person.id, user_email=person.email, is_admin=bool(person.is_admin), full_name=person.full_name)
        db.session.remove()
    return client


@pytest.fixture
def mail():
    """The SMTP send is replaced; everything before it (template, URL, recipient) is real."""
    with patch('app.services.auth_helpers.is_email_configured', return_value=True), \
         patch('app.services.auth_helpers.send_email', return_value=True) as send:
        yield send


def send(client, member_id, email):
    response = client.post(f'/admin/enviar-link-cadastro/{member_id}', data={'email': email})
    assert response.status_code == 302
    return client.get(response.location).get_data(as_text=True)


def test_the_saved_email_receives_the_link_with_the_approved_content(site, mail):
    m_cpf = '401.002.003-20'
    page = send(as_admin(site), ids(site)[m_cpf], 'ana@example.test')
    assert SENT.format('ana@example.test') in page
    (args, kwargs), = mail.call_args_list
    assert kwargs['subject'] == 'Crie sua conta - 360BMH' and kwargs['recipients'] == ['ana@example.test']
    body = kwargs['html_body']
    assert 'Olá Ana,' in body and 'Seja bem-vindo(a) ao 360BMH.' in body
    for step in ('Informe seu CPF', 'Confira seu nome e email', 'Crie uma senha'):
        assert step in body
    assert 'Após o cadastro, você receberá um email para confirmar sua conta.' in body
    assert 'href="http://localhost/criar-conta"' in body and 'Criar Conta' in body
    # No CPF, token or password.
    assert m_cpf not in body and m_cpf.replace('.', '').replace('-', '') not in body and 'token' not in body.lower()


def test_a_new_email_is_saved_for_a_preregistered_professional_and_another_replaces_it(site, mail):
    admin = as_admin(site)
    member = ids(site)['401.002.004-00']
    assert SENT.format('carla@example.test') in send(admin, member, '  carla@example.test ')
    assert user(site, '401.002.004-00')['email'] == 'carla@example.test'
    with site.app_context():
        cache.clear()
    assert SENT.format('carla.dias@example.test') in send(admin, member, 'carla.dias@example.test')
    assert user(site, '401.002.004-00')['email'] == 'carla.dias@example.test'


def test_a_cvs_member_imported_without_a_user_gets_the_same_preregistered_user_as_editar_creates(site, mail):
    assert SENT.format('davi@example.test') in send(as_admin(site), ids(site)['401.002.005-91'], 'davi@example.test')
    assert user(site, '401.002.005-91') == {'email': 'davi@example.test', 'password_hash': None, 'is_preregistered': 1,
                                            'is_cvs_member': 1, 'full_name': 'Davi Rocha'}
    with site.app_context():
        assert CVSMember.query.filter_by(cpf='401.002.005-91').one().id_dav == 'DAV-5'
        db.session.remove()
    # The CPF still opens the account creation form, now with the pre-registered user.
    response = site.test_client().post('/verificar-cpf', data={'cpf': '401.002.005-91'})
    assert response.get_json()['valid'] is True


@pytest.mark.parametrize('email, message', [('', 'E-mail é obrigatório.'), ('ana-sem-arroba', 'Formato de e-mail inválido.'),
                                            ('registered@example.test', IN_USE)])
def test_an_empty_invalid_or_taken_email_changes_nothing_and_sends_nothing(site, mail, email, message):
    before = user(site, '401.002.003-20')
    assert message in send(as_admin(site), ids(site)['401.002.003-20'], email)
    assert user(site, '401.002.003-20') == before and not mail.called


def test_a_professional_who_already_has_an_account_is_never_changed(site, mail):
    """Also what a popup opened before the account was created meets: the server reads the row again, locked."""
    member = ids(site)['401.002.002-49']
    before = user(site, '401.002.002-49')
    assert HAS_ACCOUNT in send(as_admin(site), member, 'someone-else@example.test')
    assert user(site, '401.002.002-49') == before and not mail.called
    # The button is not shown for that row either.
    page = as_admin(site).get('/admin/database-manager').get_data(as_text=True)
    rows = page.split('<tr class="member-row')
    assert not any('Bruno Lima' in row and 'send-account-link' in row for row in rows)
    assert any('Carla Dias' in row and 'send-account-link' in row for row in rows)
    assert any('Davi Rocha' in row and 'send-account-link' in row for row in rows)


def test_a_resend_within_a_minute_is_refused_and_allowed_after(site, mail):
    admin, member, now = as_admin(site), ids(site)['401.002.003-20'], [1_000_000.0]
    backend = cache.cache if hasattr(cache, 'cache') else site.extensions['cache'][cache]
    plain_add = backend.add

    def add(key, value, timeout=None):
        # Redis drops an expired key before SET NX; the test cache keeps it until pruned, so drop it the same way.
        if not backend.has(key):
            backend.delete(key)
        return plain_add(key, value, timeout)

    with patch('cachelib.simple.time', side_effect=lambda: now[0]), patch.object(backend, 'add', side_effect=add):
        assert SENT.format('ana@example.test') in send(admin, member, 'ana@example.test')
        assert RECENT in send(admin, member, 'ana.nova@example.test')
        assert user(site, '401.002.003-20')['email'] == 'ana@example.test'
        now[0] += 61
        assert SENT.format('ana.nova@example.test') in send(admin, member, 'ana.nova@example.test')
    assert mail.call_count == 2


def test_a_failed_delivery_keeps_the_saved_email_and_can_be_retried_at_once(site, mail):
    admin, member = as_admin(site), ids(site)['401.002.004-00']
    mail.return_value = False
    page = send(admin, member, 'carla@example.test')
    assert NOT_SENT in page and 'Link de cadastro enviado' not in page
    assert user(site, '401.002.004-00')['email'] == 'carla@example.test'
    mail.return_value = True
    assert SENT.format('carla@example.test') in send(admin, member, 'carla@example.test')


def test_two_professionals_given_the_same_new_email_at_once_get_it_only_once(site, mail):
    # One login per request: the messages wait in the login's session, so a shared one can show the other request's message too.
    admins = [as_admin(site), as_admin(site)]
    members = [ids(site)['401.002.004-00'], ids(site)['401.002.005-91']]
    with ThreadPoolExecutor(max_workers=2) as pool:
        pages = list(pool.map(lambda admin, member: send(admin, member, 'shared@example.test'), admins, members))
    assert sum(SENT.format('shared@example.test') in page for page in pages) == 1
    assert sum(IN_USE in page for page in pages) == 1
    owners = [cpf for cpf in ('401.002.004-00', '401.002.005-91') if (user(site, cpf) or {}).get('email') == 'shared@example.test']
    assert len(owners) == 1 and mail.call_count == 1


def test_anonymous_users_and_professionals_cannot_send(site, mail):
    member = ids(site)['401.002.004-00']
    anonymous = site.test_client().post(f'/admin/enviar-link-cadastro/{member}', data={'email': 'x@example.test'})
    assert anonymous.status_code == 302 and '/login' in anonymous.location
    professional = as_admin(site, 'registered@example.test')
    response = professional.post(f'/admin/enviar-link-cadastro/{member}', data={'email': 'x@example.test'})
    assert response.status_code == 302 and '/admin' not in response.location
    assert user(site, '401.002.004-00')['email'] is None and not mail.called
