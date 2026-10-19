"""The current two-phase import contract, including no writes during validation."""
import io
from pathlib import Path

from app.extensions import db
from app.models import CVSMember


def test_professional_import_validate_then_confirm(admin_client):
    csv = b'ID DAV;CPF;Nome do Profissional\nDAV123;12345678901;Synthetic Professional\n'
    result = admin_client.post('/admin/importar-profissionais/validar',
                               data={'csv_file': (io.BytesIO(csv), 'synthetic.csv')})
    assert result.status_code == 302
    assert CVSMember.query.count() == 0
    with admin_client.session_transaction() as session:
        temporary = Path(session['professionals_import_temp_path'])
    try:
        confirmed = admin_client.post('/admin/importar-profissionais/confirmar')
        assert confirmed.status_code == 302
        member = CVSMember.query.filter_by(full_name='Synthetic Professional').one()
        assert member.cpf == '12345678901'
        assert member.id_dav == 'DAV123'
        assert not temporary.exists()
    finally:
        temporary.unlink(missing_ok=True)


def test_professional_import_requires_an_uploaded_file(admin_client):
    response = admin_client.post('/admin/importar-profissionais/validar')
    assert response.status_code == 302
    assert response.location.endswith('/admin/importar#profissionais')
    assert CVSMember.query.count() == 0


def test_professional_template_is_downloadable(admin_client):
    response = admin_client.get('/admin/importar-profissionais/baixar-modelo')
    assert response.status_code == 200
    assert response.mimetype == 'text/csv'
    assert b'CPF' in response.data
    assert 'attachment' in response.headers['Content-Disposition']
