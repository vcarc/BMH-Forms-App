"""Malformed and misleading uploads to the admin imports are refused cleanly: no server error, no database change, no file left behind."""
import io
import os
import time
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
import pytest

from app.models import CVSMember, FormResult, Patient, User
from app.services.import_file_check import ImportFileTooLarge, check_import_file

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


def results_rows(professional_email):
    from tests.integration.services.test_form_results_import_service import _csv_with_header, _minimal_csv_row
    return _csv_with_header(_minimal_csv_row(professional_email, 'davila@example.test', name="Maria D'Ávila-Souza"))


def as_xlsx(csv_text):
    import pandas as pd
    buffer = io.BytesIO()
    pd.read_csv(io.StringIO(csv_text), sep=';', dtype=str).to_excel(buffer, index=False)
    return buffer.getvalue()


@pytest.mark.parametrize('extension', ['csv', 'xlsx'])
def test_a_legitimate_results_file_is_previewed_then_imported(admin_client, import_directory, confirmed_user, extension):
    text = results_rows(confirmed_user.email)
    content = text.encode() if extension == 'csv' else as_xlsx(text)

    admin_client.post('/admin/importar-resultados/validar', data={'results_csv': (io.BytesIO(content), f'results.{extension}')})
    with admin_client.session_transaction() as session:
        assert session['results_import_validation']['errors'] == []
    assert FormResult.query.count() == 0

    assert admin_client.post('/admin/importar-resultados/confirmar').status_code == 302
    patient = Patient.query.one()
    # The results import applies its own title-case rule to names; the accent and punctuation survive the CSV and Excel paths.
    from app.services.form_results_import_service import _normalize_name
    assert (patient.name, patient.professional_id) == (_normalize_name("Maria D'Ávila-Souza"), confirmed_user.id)
    assert FormResult.query.count() == 4
    assert list(import_directory.iterdir()) == []


def test_a_legitimate_professionals_excel_file_is_previewed_then_imported(admin_client, import_directory):
    content = as_xlsx("ID DAV;CPF;Nome do Profissional\nXLSX1;12345678903;João D'Ávila & Filhos\n")

    admin_client.post('/admin/importar-profissionais/validar', data={'csv_file': (io.BytesIO(content), 'professionals.xlsx')})
    assert CVSMember.query.count() == 0
    assert admin_client.post('/admin/importar-profissionais/confirmar').status_code == 302

    member = CVSMember.query.one()
    assert (member.id_dav, member.cpf, member.full_name) == ('XLSX1', '123.456.789-03', "João D'Ávila & Filhos")
    assert list(import_directory.iterdir()) == []


def workbook(sheet):
    """A valid workbook whose only sheet has this XML."""
    content = io.BytesIO()
    openpyxl.Workbook().save(content)
    result = io.BytesIO()
    with zipfile.ZipFile(content) as source, zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as target:
        for member in source.infolist():
            target.writestr(member, sheet if member.filename == 'xl/worksheets/sheet1.xml' else source.read(member))
    return result.getvalue()


SHEET = '{}<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{}</sheetData></worksheet>'
EXPANDING = {
    'cells-far-apart': lambda: (workbook(SHEET.format('', '<row r="1"><c r="XFD1"><v>1</v></c></row><row r="1048576"><c r="A1048576"><v>1</v></c></row>')), 'data.xlsx'),
    'compressed-text': lambda: (workbook(SHEET.format('', ' ' * 51 * 1024 * 1024)), 'data.xlsx'),
    'xml-entities': lambda: (workbook(SHEET.format('<!DOCTYPE w [<!ENTITY a "aaaa">]>', '<row r="1"><c r="A1" t="str"><v>&a;&a;</v></c></row>')), 'data.xlsx'),
    'wide-and-long-csv': lambda: (b';' * 60_000 + b'\n' + b'1\n' * 100, 'data.csv'),
}


@pytest.mark.parametrize('upload', EXPANDING)
@pytest.mark.parametrize('kind', IMPORTS)
def test_a_small_file_that_would_fill_the_memory_is_refused_before_it_is_read(admin_client, import_directory, kind, upload):
    prefix, field, _ = IMPORTS[kind]
    content, filename = EXPANDING[upload]()
    assert len(content) < 1024 * 1024  # what Nginx lets through
    before = database_state()
    with patch('pandas.read_excel') as read_excel, patch('pandas.read_csv') as read_csv:
        assert admin_client.post(f'{prefix}/validar', data={field: (io.BytesIO(content), filename)}).status_code == 302
    read_excel.assert_not_called()
    read_csv.assert_not_called()
    with admin_client.session_transaction() as session:
        assert [category for category, _ in session['_flashes']] in (['error'], ['warning'])  # the professionals import warns
    assert database_state() == before


def test_an_old_excel_file_with_too_many_cells_is_refused(tmp_path):
    path = tmp_path / 'data.xls'
    path.write_bytes(b'old format')
    with patch('xlrd.open_workbook') as book, pytest.raises(ImportFileTooLarge):
        book.return_value.sheet_by_index.return_value = SimpleNamespace(nrows=65536, ncols=256)
        check_import_file(str(path))


def test_empty_formatted_rows_do_not_count(tmp_path):
    path = tmp_path / 'data.xlsx'
    path.write_bytes(workbook(SHEET.format('', '<row r="1"><c r="EK1"><v>1</v></c></row><row r="1000000"><c r="A1000000" s="0"/></row>')))
    check_import_file(str(path))
