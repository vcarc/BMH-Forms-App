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


class AccountRecords:
    """Two accounts and an administrator, each with a CVS record and one of every record an account can own, a CVS member without an
    account, and answers nobody owns."""

    def __init__(self):
        self.owned, self.settings = [], {}
        first, second, admin = (self._account(is_admin) for is_admin in (False, False, True))
        self.account, self.other_account, self.admin = first, second, admin
        self.lone_member = self._add([], CVSMember(cpf=uuid4().hex[:11], full_name='Synthetic Lone Member'))
        self.unowned = self._add([], UserResponse(user_identifier='nobody@example.test', form_name='form1', question_id=1,
                                                  answer='no-professional', professional_id=None, form_token=uuid4().hex))
        db.session.commit()
        for account in (first, second, admin):
            account['rows'] = [(type(row), row.id) for row in account['rows']]
        self.lone_member = (CVSMember, self.lone_member.id)
        self.unowned = (UserResponse, self.unowned.id)

    @staticmethod
    def _add(owned, row):
        db.session.add(row)
        db.session.flush()
        owned.append(row)
        return row

    def _account(self, is_admin):
        email, cpf, later = f'{uuid4().hex}@example.test', uuid4().hex[:11], datetime.utcnow() + timedelta(hours=1)
        owned = []
        user = self._add(owned, User(email=email, cpf=cpf, full_name='Synthetic Account', is_admin=is_admin))
        professional = str(user.id)
        member = self._add(owned, CVSMember(cpf=cpf, full_name='Synthetic Member'))
        self._add(owned, EmailVerificationToken(user_id=user.id, token=uuid4().hex, expires_at=later))
        self._add(owned, PasswordResetToken(user_id=user.id, token_hash=uuid4().hex, expires_at=later))
        patient = self._add(owned, Patient(name='Synthetic Patient', email=email, professional_id=user.id))
        # A patient's result, one imported under another email, and a self-evaluation.
        for of_patient, identifier in ((patient, email), (patient, f'file-{uuid4().hex}@example.test'), (None, email)):
            token = uuid4().hex
            result = self._add(owned, FormResult(form_name='form1', user_identifier=identifier, professional_id=professional,
                                                 patient_id=of_patient.id if of_patient else None, form_token=token, share_id=str(uuid4())))
            self._add(owned, ResultEmailLog(result_id=result.id, email=identifier, professional_id=professional))
            self._add(owned, OTPCode(share_id=result.share_id, email=identifier, code='123456', expires_at=later))
            for answer_token in (token, None):
                self._add(owned, UserResponse(user_identifier=identifier, form_name='form1', question_id=1, answer='answer',
                                              professional_id=professional, form_token=answer_token))
        setting = SecuritySettings(setting_key=uuid4().hex, setting_value='1', setting_type='int', updated_by=user.id)
        db.session.add(setting)
        db.session.flush()
        self.settings[setting.id] = user.id
        return {'user_id': user.id, 'member_id': member.id, 'rows': owned, 'setting_id': setting.id}

    def expected(self, member_id):
        """The rows that go and that stay, and the settings that lose their author. No member_id: delete all members."""
        first, second, admin = self.account, self.other_account, self.admin
        if member_id is None:
            gone, cleared = first['rows'] + second['rows'] + [self.lone_member], [first, second]
        elif member_id == str(self.lone_member[1]):
            gone, cleared = [self.lone_member], []
        else:
            gone, cleared = list(first['rows']), [first]
            if member_id == f"user_{first['user_id']}":  # Deleting the account keeps its CVS record.
                gone.remove((CVSMember, first['member_id']))
        everything = first['rows'] + second['rows'] + admin['rows'] + [self.lone_member, self.unowned]
        return gone, [row for row in everything if row not in gone], {account['setting_id'] for account in cleared}


def _by_id(rows):
    return {model: {row[0]: row for row in of_model} for model, of_model in rows.items()}


def _delete_members(member_id):
    service = AdminService()
    return service.delete_all_members() if member_id is None else service.delete_member(member_id)


def check_account_deletion(test, records, member_id=None):
    """Exactly what the deleted members own goes, every other row stays as it was, and the member caches are invalidated."""
    gone, kept, cleared = records.expected(member_id)
    before = _by_id(stored_rows())
    with patch.object(cache, 'delete', wraps=cache.delete) as delete, patch.object(cache, 'clear', wraps=cache.clear) as clear:
        succeeded, message = _delete_members(member_id)
    test.assertTrue(succeeded, message)
    if member_id is None:
        clear.assert_called_once_with()
    else:
        delete.assert_any_call('members:count')
    after = _by_id(stored_rows())
    test.assertEqual([(m.__name__, i) for m, i in gone if i in after[m]], [])
    for model, row_id in kept:
        test.assertEqual(after[model].get(row_id), before[model][row_id], model.__name__)
    author = list(SecuritySettings.__table__.columns.keys()).index('updated_by')
    for row_id in records.settings:
        row, was = after[SecuritySettings][row_id], before[SecuritySettings][row_id]
        test.assertEqual(row, was[:author] + (None,) + was[author + 1:] if row_id in cleared else was)


def check_account_rollback(test, records, member_id=None):
    """A failure at the accounts themselves, after every dependent row was deleted, leaves every row as it was."""
    before = stored_rows()
    with patch.object(cache, 'delete') as delete, patch.object(cache, 'clear') as clear, \
            refused_deletion(r'DELETE FROM [`"]?user[`"]?(\s|$)') as statements:
        test.assertFalse(_delete_members(member_id)[0])
    for table in ('otp_codes', 'result_email_log', 'user_response', 'form_result', 'patient', 'email_verification_tokens',
                  'password_reset_tokens'):
        test.assertTrue(any(s.startswith(f'DELETE FROM {table}') for s in statements), f'{table} was not deleted first')
    delete.assert_not_called()
    clear.assert_not_called()
    test.assertEqual(stored_rows(), before)


def check_administrator_is_refused(test, records):
    """Neither way of naming an administrator sends a single change to the database."""
    before = stored_rows()
    for member_id in (f"user_{records.admin['user_id']}", str(records.admin['member_id'])):
        with patch.object(cache, 'delete') as delete, refused_deletion(r'(DELETE|UPDATE|INSERT)\b') as statements:
            test.assertEqual(AdminService().delete_member(member_id), (False, AdminService.ADMIN_DELETION_REFUSED))
        test.assertEqual([s for s in statements if not s.startswith('SELECT')], [])
        delete.assert_not_called()
    test.assertEqual(stored_rows(), before)


def member_ids(records):
    """The three kinds of single deletion: an account, a CVS member with an account, and one without."""
    return f"user_{records.account['user_id']}", str(records.account['member_id']), str(records.lone_member[1])
