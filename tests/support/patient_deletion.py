"""Records around patient and account deletions, and the checks of what they removed. Shared by the SQLite and MySQL tests: needs an app context."""
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import event

from app.extensions import db
from app.models import (CVSMember, EmailVerificationToken, FormResult, OTPCode, PasswordResetToken, Patient, ResultEmailLog,
                        SecuritySettings, User, UserResponse)
from app.services.admin_service import AdminService, cache

# Answers are named by their value. These are all a deletion may remove: those linked by token to a result of the deleted patient.
PATIENT_ANSWERS = {'own', 'imported-under-another-email'}
ALL_PATIENTS_ANSWERS = PATIENT_ANSWERS | {'second-patient'}


class PatientDeletionRecords:
    """A professional with two patients and a self-evaluation, another professional with a patient under the same email, and unattributable answers."""

    def __init__(self):
        run = uuid4().hex
        self.shared = f'shared-{run}@example.test'
        professional, stranger = (
            User(email=f'{uuid4().hex}@example.test', cpf=uuid4().hex[:11], full_name='Synthetic Professional') for _ in range(2))
        db.session.add_all([professional, stranger])
        db.session.flush()
        patient, second, other = (
            Patient(name='Synthetic Patient', email=email, professional_id=owner.id)
            for email, owner in ((self.shared, professional), (f'second-{run}@example.test', professional), (self.shared, stranger)))
        db.session.add_all([patient, second, other])
        db.session.flush()
        self.professional_id, self.patient_id = professional.id, patient.id
        for label, owner, email, of_patient in (
                ('own', professional, self.shared, patient),
                ('imported-under-another-email', professional, f'file-{run}@example.test', patient),
                ('second-patient', professional, second.email, second),
                ('other-professional', stranger, self.shared, other),
                ('self-evaluation', professional, self.shared, None)):
            result = FormResult(form_name='form1', user_identifier=email, professional_id=str(owner.id),
                                patient_id=of_patient.id if of_patient else None, form_token=f'{label}-{run}', share_id=str(uuid4()))
            db.session.add(result)
            db.session.flush()
            db.session.add_all([
                ResultEmailLog(result_id=result.id, email=email, professional_id=str(owner.id)),
                OTPCode(share_id=result.share_id, email=email, code='123456', expires_at=datetime.utcnow() + timedelta(hours=1))])
            self._answer(label, str(owner.id), email, result.form_token)
        self._answer('no-token', str(professional.id), self.shared, None)
        self._answer('result-already-gone', str(professional.id), self.shared, f'gone-{run}')
        self._answer('no-professional', None, self.shared, f'own-{run}')
        self._answer('token-of-own-result-but-another-professional', str(stranger.id), self.shared, f'own-{run}')
        db.session.commit()

    @staticmethod
    def _answer(label, professional_id, email, token):
        db.session.add(UserResponse(user_identifier=email, form_name='form1', question_id=1, answer=label,
                                    professional_id=professional_id, form_token=token))


def stored_rows():
    """Every column of every row as committed in the database."""
    with db.engine.connect() as connection:
        return {model: {tuple(row) for row in connection.execute(model.__table__.select())}
                for model in (User, CVSMember, Patient, FormResult, ResultEmailLog, OTPCode, UserResponse, EmailVerificationToken,
                              PasswordResetToken, SecuritySettings)}


def check_deletion(test, records, bulk):
    """Delete through the service: exactly the expected records go, no other row changes, and the patients cache is invalidated."""
    before = stored_rows()
    with patch.object(cache, 'delete', wraps=cache.delete) as invalidate:
        if bulk:
            test.assertEqual(AdminService().delete_patients_for_professional(records.professional_id)[:2], (True, 2))
        else:
            test.assertTrue(AdminService().delete_patient(records.patient_id, records.professional_id)[0])
    invalidate.assert_called_once_with('get_cached_patients_data')
    after = stored_rows()
    removed = {}
    for model, rows in before.items():
        test.assertLessEqual(after[model], rows, f'{model.__name__}: a remaining row changed')
        removed[model] = rows - after[model]
    answer = list(UserResponse.__table__.columns.keys()).index('answer')
    test.assertEqual({row[answer] for row in removed[UserResponse]}, ALL_PATIENTS_ANSWERS if bulk else PATIENT_ANSWERS)
    results = 3 if bulk else 2
    test.assertEqual([len(removed[m]) for m in (User, Patient, FormResult, ResultEmailLog, OTPCode)],
                     [0, 2 if bulk else 1, results, results, results])


@contextmanager
def refused_deletion(pattern):
    """The database refuses the statement matching `pattern`; the statements sent until then are collected."""
    statements = []

    def refuse(connection, cursor, statement, *args):
        statements.append(statement)
        if re.match(pattern, statement):
            raise RuntimeError('refused by the test')

    event.listen(db.engine, 'before_cursor_execute', refuse)
    try:
        yield statements
    finally:
        event.remove(db.engine, 'before_cursor_execute', refuse)


def check_rollback(test, records, bulk):
    """A deletion that fails after removing the answers leaves every row as it was, and the cache alone."""
    before = stored_rows()
    with patch.object(cache, 'delete') as invalidate, refused_deletion('DELETE FROM form_result') as statements:
        if bulk:
            test.assertFalse(AdminService().delete_patients_for_professional(records.professional_id)[0])
        else:
            test.assertFalse(AdminService().delete_patient(records.patient_id, records.professional_id)[0])
    test.assertTrue(any(s.startswith('DELETE FROM user_response') for s in statements), 'the answers were not deleted first')
    invalidate.assert_not_called()
    test.assertEqual(stored_rows(), before)
