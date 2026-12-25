"""An administrator who is demoted loses access to other professionals' results at once, not when the session ends."""
from app.extensions import db
from app.models import CVSMember, User
from tests.integration.api.test_results import completed_result  # noqa: F401  (the fixture)


def test_an_admin_session_opens_another_professionals_result_while_still_admin(admin_client, completed_result, sample_patient):
    response = admin_client.get(f'/resultados/{completed_result.short_id}')
    assert response.status_code == 200
    assert sample_patient.name in response.get_data(as_text=True)


def test_a_demoted_admin_keeps_no_access_with_the_existing_session(admin_client, admin_user, completed_result, sample_patient):
    token_before = completed_result.share_id
    db.session.get(User, admin_user.id).is_admin = False
    db.session.commit()

    view = admin_client.get(f'/resultados/{completed_result.short_id}')
    assert view.status_code == 302
    assert sample_patient.name not in view.get_data(as_text=True)

    pdf = admin_client.get(f'/resultados/{completed_result.short_id}/pdf')
    assert pdf.status_code == 302

    send = admin_client.post(f'/resultados/{completed_result.short_id}/enviar-email', json={'email': 'recipient@example.test'})
    assert send.status_code == 403

    db.session.refresh(completed_result)
    assert completed_result.share_id == token_before


def test_a_deleted_admin_keeps_no_access_with_the_existing_session(admin_client, admin_user, completed_result, sample_patient):
    db.session.delete(db.session.get(User, admin_user.id))
    db.session.commit()

    response = admin_client.get(f'/resultados/{completed_result.short_id}')
    assert response.status_code == 302
    assert sample_patient.name not in response.get_data(as_text=True)


def test_a_demoted_admin_loses_the_administrator_pages_and_actions_with_the_existing_session(admin_client, admin_user, sample_cvs_member):
    assert admin_client.get('/admin/database-manager').status_code == 200
    db.session.get(User, admin_user.id).is_admin = False
    db.session.commit()

    assert admin_client.get('/admin/database-manager').status_code == 302
    assert admin_client.post('/admin/cache/clear/all').status_code == 302
    assert admin_client.post(f'/admin/excluir-membro/{sample_cvs_member.id}').status_code == 302
    db.session.expire_all()
    assert db.session.get(CVSMember, sample_cvs_member.id) is not None
