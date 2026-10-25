"""Email delivery records persist required metadata and remain linked to one result."""

from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import FormResult, ResultEmailLog


@pytest.mark.models
class TestResultEmailLog:
    def test_delivery_metadata_and_relationship_are_persisted(self, app_context, confirmed_user, sample_form_result):
        other_result = FormResult(
            form_name='form2', user_identifier='other@example.test',
            professional_id=str(confirmed_user.id), submission_status='completed',
        )
        db.session.add(other_result)
        db.session.flush()
        before = datetime.now(timezone.utc).replace(tzinfo=None)
        own_log = ResultEmailLog(result_id=sample_form_result.id, email='recipient@example.test',
                                 professional_id=str(confirmed_user.id))
        other_log = ResultEmailLog(result_id=other_result.id, email='other@example.test',
                                   professional_id=str(confirmed_user.id))
        db.session.add_all([own_log, other_log])
        db.session.commit()
        db.session.expire_all()
        after = datetime.now(timezone.utc).replace(tzinfo=None)
        assert own_log.email == 'recipient@example.test'
        assert own_log.professional_id == str(confirmed_user.id)
        assert before <= own_log.sent_at <= after
        assert [log.id for log in sample_form_result.email_logs] == [own_log.id]
        assert [log.id for log in other_result.email_logs] == [other_log.id]
        assert own_log.form_result.id == sample_form_result.id

    def test_required_fields_cannot_be_null(self, app_context, sample_form_result):
        valid = dict(result_id=sample_form_result.id, email='recipient@example.test', professional_id='42')
        for missing in valid:
            fields = {name: value for name, value in valid.items() if name != missing}
            db.session.add(ResultEmailLog(**fields))
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()
        assert ResultEmailLog.query.count() == 0
