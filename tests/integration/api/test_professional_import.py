"""Professional import HTTP boundaries; row-level rules live in service tests."""

import csv
import io
from pathlib import Path
from uuid import uuid4

import pytest

from app.models import CVSMember


@pytest.fixture
def import_directory(tmp_path, monkeypatch):
    # Keep real upload files inside pytest's disposable directory.
    monkeypatch.setattr('app.blueprints.admin.routes.tempfile.gettempdir', lambda: str(tmp_path))
    return tmp_path


def test_professional_import_preview_confirm_and_replay(admin_client, import_directory):
    marker = uuid4().hex
    name = f'Synthetic Professional {marker}'
    content = f'ID DAV;CPF;Nome do Profissional\n{marker};12345678901;{name}\n'.encode()
    response = admin_client.post('/admin/importar-profissionais/validar',
        data={'csv_file': (io.BytesIO(content), 'synthetic.csv')})
    assert response.status_code == 302
    assert response.location == '/admin/importar#profissionais'
    assert CVSMember.query.count() == 0
    with admin_client.session_transaction() as session:
        temporary = Path(session['professionals_import_temp_path'])
        assert session['professionals_import_validation']['rows_processed'] == 1
        assert session['professionals_import_validation']['rows_skipped'] == 0
    assert temporary.parent == import_directory
    assert temporary.read_bytes() == content

    preview = admin_client.get('/admin/importar')
    assert preview.status_code == 200
    assert name in preview.get_data(as_text=True)
    assert 'action="/admin/importar-profissionais/confirmar"' in preview.get_data(as_text=True)
    assert CVSMember.query.count() == 0

    response = admin_client.post('/admin/importar-profissionais/confirmar')
    assert response.status_code == 302
    assert response.location == '/admin/importar#profissionais'
    member = CVSMember.query.one()
    assert (member.full_name, member.cpf, member.id_dav) == (name, '123.456.789-01', marker)
    assert not temporary.exists()
    with admin_client.session_transaction() as session:
        assert 'professionals_import_temp_path' not in session
        assert session['import_results']['summary']['added'] == 1
    member_id = member.id

    response = admin_client.post('/admin/importar-profissionais/confirmar')
    assert response.status_code == 302
    assert CVSMember.query.one().id == member_id
    with admin_client.session_transaction() as session:
        assert session['_flashes'][-1][0] == 'error'


@pytest.mark.parametrize('upload', ['missing', 'empty-name', 'unsupported'])
def test_professional_import_rejects_invalid_upload(admin_client, import_directory, upload):
    data = {} if upload == 'missing' else {
        'csv_file': (io.BytesIO(b'not a spreadsheet'), '' if upload == 'empty-name' else 'invalid.exe')
    }
    response = admin_client.post('/admin/importar-profissionais/validar', data=data)
    assert response.status_code == 302
    assert response.location == '/admin/importar#profissionais'
    assert CVSMember.query.count() == 0
    assert list(import_directory.iterdir()) == []
    with admin_client.session_transaction() as session:
        assert 'professionals_import_temp_path' not in session
        assert session['_flashes'][-1][0] == 'error'


def test_professional_import_confirmation_requires_existing_upload(admin_client, import_directory):
    for stale_path in (None, str(import_directory / 'deleted.csv')):
        with admin_client.session_transaction() as session:
            if stale_path:
                session['professionals_import_temp_path'] = stale_path
        response = admin_client.post('/admin/importar-profissionais/confirmar')
        assert response.status_code == 302
        assert response.location == '/admin/importar#profissionais'
        assert CVSMember.query.count() == 0
        with admin_client.session_transaction() as session:
            assert 'professionals_import_temp_path' not in session
            assert session['_flashes'][-1][0] == 'error'


@pytest.mark.parametrize('logged_in', [False, True], ids=['anonymous', 'non-admin'])
def test_professional_import_requires_admin(client, confirmed_user, import_directory, logged_in):
    if logged_in:
        with client.session_transaction() as session:
            session['user_email'] = confirmed_user.email
            session['user_id'] = confirmed_user.id
    expected = '/home/' if logged_in else '/login'
    content = b'ID DAV;CPF;Nome do Profissional\ndav;12345678901;Synthetic Professional\n'
    # A valid pending upload proves that unauthorized confirmation cannot import it.
    pending = import_directory / 'pending.csv'
    pending.write_bytes(content)
    with client.session_transaction() as session:
        session['professionals_import_temp_path'] = str(pending)
    responses = [
        client.post('/admin/importar-profissionais/validar',
                    data={'csv_file': (io.BytesIO(content), 'synthetic.csv')}),
        client.post('/admin/importar-profissionais/confirmar'),
        client.get('/admin/importar-profissionais/baixar-modelo'),
    ]
    for response in responses:
        assert response.status_code == 302
        assert response.location == expected
    assert CVSMember.query.count() == 0
    assert pending.read_bytes() == content
    assert list(import_directory.iterdir()) == [pending]
    with client.session_transaction() as session:
        assert session['professionals_import_temp_path'] == str(pending)


def test_professional_template_matches_import_columns(admin_client):
    response = admin_client.get('/admin/importar-profissionais/baixar-modelo')
    assert response.status_code == 200
    assert response.mimetype == 'text/csv'
    assert 'attachment' in response.headers['Content-Disposition']
    rows = list(csv.reader(io.StringIO(response.get_data(as_text=True)), delimiter=';'))
    assert rows[0] == ['ID DAV', 'CPF', 'Nome do Profissional']
    assert len(rows) == 2
    assert len(rows[1]) == 3
