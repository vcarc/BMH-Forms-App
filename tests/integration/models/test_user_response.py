"""Answer persistence supports distinct form instances and legacy records."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import UserResponse


@pytest.mark.models
class TestUserResponse:
    def test_answers_keep_instance_tokens_separate_and_allow_legacy_records(self, app_context):
        for token, answer in [('first-instance', '3'), ('second-instance', '5'), (None, '2')]:
            db.session.add(UserResponse(
                user_identifier='patient@example.test', form_name='form1',
                question_id=1, answer=answer,
                professional_id='42' if token else None, form_token=token,
            ))
        db.session.commit()
        db.session.expire_all()
        for token, answer in [('first-instance', '3'), ('second-instance', '5'), (None, '2')]:
            record = UserResponse.query.filter_by(form_token=token).one()
            assert record.user_identifier == 'patient@example.test'
            assert record.form_name == 'form1'
            assert record.question_id == 1
            assert record.answer == answer
            assert record.professional_id == ('42' if token else None)

    def test_required_fields_cannot_be_null(self, app_context):
        valid = dict(user_identifier='patient@example.test', form_name='form1', question_id=1, answer='3')
        for missing in valid:
            fields = {name: value for name, value in valid.items() if name != missing}
            db.session.add(UserResponse(**fields))
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()
        assert UserResponse.query.count() == 0
