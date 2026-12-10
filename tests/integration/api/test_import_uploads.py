"""Malformed and misleading uploads to the admin imports are refused cleanly: no server error, no database change, no file left behind."""
import io
import os
import time
import zipfile

import pytest

from app.models import CVSMember, FormResult, Patient, User

PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
# A zip with the xlsx container name but no workbook inside
EMPTY_ZIP = io.BytesIO()
with zipfile.ZipFile(EMPTY_ZIP, 'w') as archive:
    archive.writestr('notes.txt', 'not a workbook')
BROKEN_ZIP = EMPTY_ZIP.getvalue()

IMPORTS = {
    'professionals': ('/admin/importar-profissionais', 'csv_file', 'professionals_import_temp_path'),
    'results': ('/admin/importar-resultados', 'results_csv', 'results_import_temp_path'),
}
UPLOADS = {
    'image-named-csv': (PNG, 'data.csv'),
    'text-named-xlsx': (b'ID DAV;CPF;Nome\n1;12345678901;Someone\n', 'data.xlsx'),
    'zip-named-xlsx': (BROKEN_ZIP, 'data.xlsx'),
    'binary-named-xls': (PNG, 'data.xls'),
    'empty-csv': (b'', 'data.csv'),
    'invalid-utf8-csv': (b'\xff\xfe\x00\x80;\xc3(\n', 'data.csv'),
    'header-only-csv': (b'ID DAV;CPF;Nome do Profissional\n', 'data.csv'),
    'wrong-columns-csv': (b'a;b\n1;2\n', 'data.csv'),
    'path-traversal-name': (b'a;b\n', '../../etc/cron.d/x.csv'),
}


@pytest.fixture
def import_directory(tmp_path, monkeypatch):
    monkeypatch.setattr('app.blueprints.admin.routes.tempfile.gettempdir', lambda: str(tmp_path))
    return tmp_path


def database_state():
    return (CVSMember.query.count(), Patient.query.count(), FormResult.query.count(), User.query.count())


@pytest.mark.parametrize('upload', UPLOADS)
@pytest.mark.parametrize('kind', IMPORTS)
def test_a_malformed_upload_is_handled_without_changes_or_leftover_files(admin_client, import_directory, kind, upload):
    prefix, field, session_key = IMPORTS[kind]
    content, filename = UPLOADS[upload]
    before = database_state()

    response = admin_client.post(f'{prefix}/validar', data={field: (io.BytesIO(content), filename)})

    assert response.status_code == 302
    assert database_state() == before
    page = admin_client.get('/admin/importar').get_data(as_text=True)
    for leak in ('Traceback', 'File "/', 'pandas', 'openpyxl', 'xlrd', 'BadZipFile'):
        assert leak not in page

    with admin_client.session_transaction() as session:
        kept = session.get(session_key)
    leftovers = list(import_directory.iterdir())
    # A file may stay only when the validated upload is kept for the confirmation step
    assert all(str(path) == kept for path in leftovers), f'orphaned upload: {leftovers}'

    if kept:
        confirm = admin_client.post(f'{prefix}/confirmar')
        assert confirm.status_code == 302
        assert list(import_directory.iterdir()) == []


@pytest.mark.parametrize('upload', ['image-named-csv', 'zip-named-xlsx', 'invalid-utf8-csv'])
@pytest.mark.parametrize('kind', IMPORTS)
def test_confirming_a_malformed_upload_changes_nothing_and_removes_the_file(admin_client, import_directory, kind, upload):
    prefix, field, session_key = IMPORTS[kind]
    content, filename = UPLOADS[upload]
    stored = import_directory / f'planted_{filename}'
    stored.write_bytes(content)
    with admin_client.session_transaction() as session:
        session[session_key] = str(stored)
    before = database_state()

    response = admin_client.post(f'{prefix}/confirmar')

    assert response.status_code == 302
    assert database_state() == before
    assert not stored.exists()


def test_a_new_upload_removes_abandoned_files_but_keeps_another_review_in_progress(admin_client, import_directory):
    """The scheduled clean-up runs in another container, so the web process sweeps its own temporary directory when an upload starts."""
    abandoned = import_directory / 'results_import_old_patients.csv'
    abandoned.write_text('Nome;Email\nMaria Souza;maria@example.test\n')
    day_and_a_half_ago = time.time() - 36 * 3600
    os.utime(abandoned, (day_and_a_half_ago, day_and_a_half_ago))
    in_review = import_directory / 'professionals_import_other_admin.csv'
    in_review.write_text('ID DAV;CPF;Nome do Profissional\n')

    admin_client.post('/admin/importar-profissionais/validar', data={'csv_file': (io.BytesIO(b'ID DAV;CPF;Nome do Profissional\n'), 'new.csv')})

    assert not abandoned.exists()
    assert in_review.exists()


def test_validating_again_replaces_the_earlier_upload_and_the_new_one_still_imports(admin_client, import_directory):
    first = b'ID DAV;CPF;Nome do Profissional\nfirst;12345678901;Synthetic First\n'
    second = b'ID DAV;CPF;Nome do Profissional\nsecond;12345678902;Synthetic Second\n'
    admin_client.post('/admin/importar-profissionais/validar', data={'csv_file': (io.BytesIO(first), 'first.csv')})
    with admin_client.session_transaction() as session:
        earlier = session['professionals_import_temp_path']

    admin_client.post('/admin/importar-profissionais/validar', data={'csv_file': (io.BytesIO(second), 'second.csv')})
    with admin_client.session_transaction() as session:
        current = session['professionals_import_temp_path']
    assert [path.name for path in import_directory.iterdir()] == [os.path.basename(current)]
    assert earlier != current

    assert admin_client.post('/admin/importar-profissionais/confirmar').status_code == 302
    assert [member.id_dav for member in CVSMember.query.all()] == ['second']
    assert list(import_directory.iterdir()) == []
