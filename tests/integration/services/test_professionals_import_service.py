"""
Unit tests for professionals import service: all scenarios with expected log messages and counts.
"""
import io
import pytest
from app.services.professionals_import_service import run_import
from app.models import User, CVSMember
from app.extensions import db


def _log_text(result):
    return '\n'.join(result.get('log_lines', []))


def _header():
    return "ID DAV;CPF;Nome do Profissional\n"


class TestProfessionalsImportBlankAndDuplicate:
    """Blank rows and duplicate CPF in file."""

    def test_blank_cpf_skipped_red(self, app_context):
        # Empty CPF: second column empty
        content = _header() + "dav-1;;Nome\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert r['rows_processed'] == 0
        assert r['rows_skipped'] == 1
        assert 'CPF ou Nome em branco' in _log_text(r)
        assert 'R ' in _log_text(r)

    def test_blank_name_skipped_red(self, app_context):
        content = _header() + "dav-1;12345678901;\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert r['rows_skipped'] == 1
        assert 'CPF ou Nome em branco' in _log_text(r)

    def test_duplicate_cpf_all_rows_ignored_red(self, app_context):
        content = _header() + "dav-1;11122233344;First\n" + "dav-2;111.222.333-44;Second\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert r['rows_processed'] == 0
        assert r['rows_skipped'] == 2
        assert _log_text(r).count('CPF duplicado no arquivo') == 2
        assert 'importando profissional' not in _log_text(r)


class TestProfessionalsImportWithIdDav:
    """Row WITH ID DAV: new member, already member, empty→full."""

    def test_new_cpf_with_id_dav_added_green(self, app_context):
        content = _header() + "dav-1;12345678901;New Member\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=False)
        assert r['added'] == 1
        assert r['rows_processed'] == 1
        assert 'adicionando status como membro CVS' in _log_text(r)
        assert 'G ' in _log_text(r)
        m = CVSMember.query.filter_by(cpf='12345678901').first()
        assert m is not None
        assert m.id_dav == 'dav-1'
        assert m.full_name == 'New Member'

    def test_already_member_with_id_dav_ignored_red(self, app_context):
        db.session.add(CVSMember(full_name='Old', cpf='11122233344', id_dav='dav-old'))
        db.session.commit()
        content = _header() + "dav-new;11122233344;Other Name\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert r['rows_processed'] == 0
        assert r['rows_skipped'] == 1
        assert 'já cadastrado como membro CVS' in _log_text(r)
        assert 'R ' in _log_text(r)

    def test_member_empty_id_dav_row_has_id_dav_updated_green(self, app_context):
        db.session.add(CVSMember(full_name='Existing', cpf='11122233344', id_dav=None))
        db.session.commit()
        content = _header() + "dav-new;11122233344;Other Name\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=False)
        assert r['skipped'] == 1
        assert r['rows_processed'] == 1
        assert 'adicionando status como membro CVS' in _log_text(r)
        m = CVSMember.query.filter_by(cpf='11122233344').first()
        assert m.id_dav == 'dav-new'
        assert m.full_name == 'Existing'  # name not updated


class TestProfessionalsImportWithoutIdDav:
    """Row WITHOUT ID DAV: had CVS→remove, already no link, not in system."""

    def test_user_with_cvs_link_removed_green(self, app_context):
        u = User(email='u@x-com.example.test', full_name='U', cpf='98765432100', password_hash='x',
                 is_confirmed=True, is_cvs_member=True, is_admin=False)
        db.session.add(u)
        db.session.commit()
        content = _header() + ";98765432100;User No DAV\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=False)
        assert r['rows_processed'] == 1
        assert r['rows_skipped'] == 0
        assert 'removendo status como membro CVS' in _log_text(r)
        db.session.refresh(u)
        assert u.is_cvs_member is False

    def test_member_with_id_dav_row_empty_clears_link_green(self, app_context):
        db.session.add(CVSMember(full_name='M', cpf='11122233344', id_dav='dav-1'))
        db.session.commit()
        content = _header() + ";11122233344;M\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=False)
        assert r['rows_processed'] == 1
        assert 'removendo status como membro CVS' in _log_text(r)
        m = CVSMember.query.filter_by(cpf='11122233344').first()
        assert m.id_dav is None

    def test_already_no_link_ignored_red(self, app_context):
        u = User(email='u2@x-com.example.test', full_name='U2', cpf='98765432101', password_hash='x',
                 is_confirmed=True, is_cvs_member=False, is_admin=False)
        db.session.add(u)
        db.session.commit()
        content = _header() + ";98765432101;U2\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert r['rows_skipped'] == 1
        assert 'sem status de membro CVS' in _log_text(r)

    def test_not_in_system_no_id_dav_registered_green(self, app_context):
        """CPF not in system and row has no ID DAV: always register professional (not CVS member)."""
        content = _header() + ";12345678999;Unknown Person\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=False)
        assert r['rows_processed'] == 1
        assert r['rows_skipped'] == 0
        assert 'importando profissional' in _log_text(r)
        m = CVSMember.query.filter_by(cpf='12345678999').first()
        assert m is not None
        assert m.full_name == 'Unknown Person'
        assert m.id_dav is None


class TestProfessionalsImportSummaryAndResumo:
    """Resumo line and counts."""

    def test_resumo_dry_run_singular_plural(self, app_context):
        content = _header() + "dav-1;12345678901;One\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert '1 linha processada' in _log_text(r)
        assert '1 profissional pronto para importação' in _log_text(r)

    def test_resumo_dry_run_multiple(self, app_context):
        content = _header() + "dav-1;11111111111;A\n" + "dav-2;22222222222;B\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert '2 linhas processadas' in _log_text(r)
        assert '2 profissionais prontos para importação' in _log_text(r)

    def test_resumo_real_run(self, app_context):
        content = _header() + "dav-1;12345678901;New\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=False)
        assert '1 profissional adicionado' in _log_text(r)
        assert '0 atualizados' in _log_text(r) or 'atualizados' in _log_text(r)


class TestProfessionalsImportInvalidFile:
    """Invalid columns or read error."""

    def test_missing_columns_returns_error(self, app_context):
        content = "ColA;ColB\n;a;b\n"
        r = run_import(io.BytesIO(content.encode('utf-8')), dry_run=True)
        assert r.get('error') or r.get('errors')
        assert 'colunas' in _log_text(r).lower() or 'ID DAV' in _log_text(r)
