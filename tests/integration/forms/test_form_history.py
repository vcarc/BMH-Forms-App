"""Replacing or deleting one instance must preserve completed survey history."""
from datetime import datetime, timedelta, timezone
import pytest

from app.extensions import db
from app.models import FormResult, UserResponse
from app.services.form_status_service import FormStatusService


@pytest.mark.parametrize('operation', ['replace', 'resend', 'delete', 'cleanup'])
def test_form_operations_preserve_other_instances_answers(sample_patient, confirmed_user, operation):
    forms = []
    for token, status in [('history-token', 'completed'),
                          ('target-token', 'pending' if operation == 'replace' else 'cancelled')]:
        result = FormResult(form_name='form1', user_identifier=sample_patient.email,
                            professional_id=str(confirmed_user.id), patient_id=sample_patient.id,
                            form_token=token, submission_status=status,
                            created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=3))
        forms.append(result)
        db.session.add(result)
        db.session.add(UserResponse(form_name='form1', user_identifier=sample_patient.email,
                                    professional_id=str(confirmed_user.id), form_token=token,
                                    question_id=1, answer='3'))
    db.session.commit()
    history_id, target_id = [form.id for form in forms]
    service = FormStatusService()
    if operation == 'replace':
        success, _, error = service.create_forms_for_patient(sample_patient.id, ['form1'], confirmed_user.id)
    elif operation == 'resend':
        success, _, error = service.resend_cancelled_forms([target_id], confirmed_user.id)
    elif operation == 'delete':
        success, _, error = service.delete_forms([target_id], confirmed_user.id)
    else:
        success, _, error = service.delete_old_cancelled_forms(hours=48)
    assert success, error
    assert db.session.get(FormResult, history_id).submission_status == 'completed'
    saved = UserResponse.query.filter_by(form_token='history-token').one()
    assert saved.answer == '3'
    assert saved.professional_id == str(confirmed_user.id)
    assert FormResult.query.filter_by(form_token='target-token').first() is None
    assert UserResponse.query.filter_by(form_token='target-token').count() == 0
