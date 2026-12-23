"""Run against the disposable MySQL test container, never a production URL.

BMH_TEST_MYSQL_PORT=<loopback port> python -m unittest \
    tests.integration.database.test_mysql_transactions -v
"""
import logging
import os
import unittest
from unittest.mock import patch
from datetime import datetime
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models import FormResult, User
from config import ProductionConfig

# Keep direct unittest execution available on hosts without pytest.
try:
    import pytest
    pytestmark = pytest.mark.needs_mysql
except ImportError:
    pass


@unittest.skipUnless(os.getenv('BMH_TEST_MYSQL_PORT'), 'Requires disposable MySQL test port')
class TestMySQLTransactions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Intentionally no configurable host/schema/password: cannot use production data.
        cls.url = URL.create('mysql+pymysql', username='bmh_test',
                             password='synthetic-test-user', host='127.0.0.1',
                             port=int(os.environ['BMH_TEST_MYSQL_PORT']),
                             database='bmh_transaction_test')
        cls.app = create_app({
            'TESTING': True, 'SECRET_KEY': 'synthetic-test-key',
            'SQLALCHEMY_DATABASE_URI': cls.url,
            'SQLALCHEMY_ENGINE_OPTIONS': ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS,
            'SQLALCHEMY_TRACK_MODIFICATIONS': False,
            'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False,
            'SESSION_SQLALCHEMY_TABLE': 'test_flask_sessions',
            'CACHE_TYPE': 'NullCache', 'RATELIMIT_ENABLED': False,
            'WTF_CSRF_ENABLED': False,
        })
        # Test-only routes exercise the real draft session service and its SQL storage.
        from app.blueprints.forms.session_service import FormSessionService

        @cls.app.route('/__test__/draft', methods=['POST'])
        def create_draft():
            created = FormSessionService.create_session(
                token='synthetic-draft-token', professional_id=1, form_name='form1',
                patient_id=None, user_email='draft@example.test')
            return {'created': created}

        @cls.app.route('/__test__/draft', methods=['GET'])
        def read_draft():
            return FormSessionService.get_session('form1') or {}

        @cls.app.route('/__test__/identity')
        def read_identity():
            from flask import session
            return {'user_id': session.get('user_id'), 'user_email': session.get('user_email')}

        with cls.app.app_context():
            db.create_all()
        cls.observer = create_engine(cls.url)

    @classmethod
    def tearDownClass(cls):
        cls.observer.dispose()
        with cls.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()

    def tearDown(self):
        db.session.rollback()
        db.session.remove()
        self.context.pop()

    def test_successful_form_write_persists_after_commit(self):
        token = uuid4().hex
        result = FormResult(form_name='form1', user_identifier='synthetic@example.test',
                            form_token=token, submission_status='completed')
        db.session.add(result)
        db.session.commit()
        with self.observer.connect() as connection:
            self.assertEqual(connection.execute(text(
                'SELECT submission_status FROM form_result WHERE form_token=:token'),
                {'token': token}).scalar(), 'completed')

    def test_failed_multi_write_rolls_back_flushed_form(self):
        token = uuid4().hex
        db.session.add(FormResult(form_name='form1', user_identifier='synthetic@example.test',
                                  form_token=token))
        db.session.flush()
        db.session.add(FormResult(form_name='form1', user_identifier='synthetic@example.test',
                                  form_token=token))
        with self.assertRaises(IntegrityError):
            db.session.flush()
        db.session.rollback()
        with self.observer.connect() as connection:
            self.assertEqual(connection.execute(text(
                'SELECT COUNT(*) FROM form_result WHERE form_token=:token'),
                {'token': token}).scalar(), 0)

    def test_login_session_persists_across_requests(self):
        user = User(email=f'{uuid4().hex}@example.test', cpf=uuid4().hex[:11],
                    full_name='Synthetic User', is_confirmed=True)
        user.set_password('synthetic-valid-password')
        db.session.add(user)
        db.session.commit()
        user_id = user.id
        email = user.email
        client = self.app.test_client()
        response = client.post('/login', data={'email': email, 'password': 'synthetic-valid-password'})
        self.assertEqual(response.status_code, 302)
        db.session.remove()
        identity = client.get('/__test__/identity')
        self.assertEqual(identity.json, {'user_id': user_id, 'user_email': email})

    def stored_session_ids(self):
        with self.observer.connect() as connection:
            return {row[0] for row in connection.execute(text('SELECT session_id FROM test_flask_sessions'))}

    def store_id_of(self, cookie):
        interface = self.app.session_interface
        sid = interface._unsign(self.app, cookie) if interface.use_signer else cookie
        return interface._get_store_id(sid)

    def test_login_replaces_the_session_identifier_and_the_previous_one_opens_nothing(self):
        user = User(email=f'{uuid4().hex}@example.test', cpf=uuid4().hex[:11],
                    full_name='Synthetic User', is_confirmed=True)
        user.set_password('synthetic-valid-password')
        db.session.add(user)
        db.session.commit()
        user_id, email = user.id, user.email
        client = self.app.test_client()
        client.get('/login')
        before = client.get_cookie('session').value               # the real cookie of the pre-login session
        old_row = self.store_id_of(before)
        self.assertIn(old_row, self.stored_session_ids())          # it is a row of the real MySQL session table
        self.assertEqual(client.post('/login', data={'email': email, 'password': 'synthetic-valid-password'}).status_code, 302)
        after = client.get_cookie('session').value
        self.assertNotEqual(before, after)
        # The previous identifier's row was deleted from the store and the new one holds the identity.
        stored = self.stored_session_ids()
        self.assertNotIn(old_row, stored)
        self.assertIn(self.store_id_of(after), stored)
        db.session.remove()
        self.assertEqual(client.get('/__test__/identity').json, {'user_id': user_id, 'user_email': email})
        # Replaying that previous cookie against the database-backed store yields an anonymous session.
        replay = self.app.test_client()
        replay.set_cookie('session', before)
        self.assertEqual(replay.get('/__test__/identity').json, {'user_id': None, 'user_email': None})

    def test_duplicate_cpf_is_explained_without_the_mysql_text(self):
        from app.services.admin_service import AdminService
        # The migration tests in this process run logging.config.fileConfig, which disables loggers created before it.
        logger = logging.getLogger('app.services.admin_service')
        for cvs in (False, True):
            with self.subTest(cvs_member=cvs):
                data = {'full_name': 'Synthetic Member', 'cpf': f'{uuid4().int % 10 ** 11:011d}', 'is_cvs_member': cvs}
                self.assertTrue(AdminService().add_member(dict(data))[0])
                with patch.object(logger, 'disabled', False), self.assertLogs(logger, 'ERROR') as logs:
                    result = AdminService().add_member(dict(data))
                self.assertEqual(result, (False, 'Já existe um usuário cadastrado com este CPF.'))
                self.assertIn('IntegrityError (database error 1062)', logs.output[0])
                self.assertNotIn('Duplicate entry', logs.output[0])
                self.assertNotIn(data['cpf'][:3] + '.' + data['cpf'][3:6], logs.output[0])

    def test_another_unique_constraint_is_not_reported_as_a_duplicate_cpf(self):
        from app.services.admin_service import DUPLICATE_CPF
        email = f'{uuid4().hex}-cpf@example.test'
        for number in range(2):
            db.session.add(User(email=email, cpf=uuid4().hex[:11], full_name=f'Synthetic {number}'))
        with self.assertRaises(IntegrityError) as raised:
            db.session.commit()
        self.assertIsNone(DUPLICATE_CPF.search(str(raised.exception.orig.args[-1])))

    def test_scheduler_explicit_commit_persists(self):
        from app.services.scheduler_service import record_scheduler_job_run
        job_id = uuid4().hex
        with db.engine.begin() as connection:
            connection.execute(text('INSERT INTO apscheduler_jobs (id, job_state) VALUES (:id, :state)'),
                               {'id': job_id, 'state': b'synthetic-job-state'})
        timestamp = datetime(2026, 1, 1, 12, 0, 0)
        record_scheduler_job_run(job_id, when=timestamp)
        with self.observer.connect() as connection:
            self.assertEqual(connection.execute(text(
                'SELECT last_run_time FROM apscheduler_jobs WHERE id=:id'),
                {'id': job_id}).scalar(), timestamp)

    def test_unfinished_answers_persist_in_session_across_requests(self):
        client = self.app.test_client()
        self.assertTrue(client.post('/__test__/draft').json['created'])
        response = client.post('/form1/save-answer?token=synthetic-draft-token&prof=1',
                               json={'question_id': 1, 'answer': 2})
        self.assertEqual(response.status_code, 200)
        # End the ORM session; the next request must reload committed session data.
        db.session.remove()
        resumed = client.get('/__test__/draft')
        self.assertEqual(resumed.json['token'], 'synthetic-draft-token')
        self.assertEqual(resumed.json['answers'], {'1': 2})
        with self.observer.connect() as connection:
            self.assertEqual(connection.execute(text(
                'SELECT COUNT(*) FROM user_response WHERE user_identifier=:user'),
                {'user': 'draft@example.test'}).scalar(), 0)

    def test_full_form_completion_on_mysql(self):
        from app.blueprints.forms.form1 import questions
        from app.models import Patient, UserResponse
        professional = User(email=f'{uuid4().hex}@example.test', cpf=uuid4().hex[:11],
                            full_name='Synthetic Professional', is_confirmed=True)
        db.session.add(professional)
        db.session.flush()
        patient = Patient(name='Synthetic Patient', email=f'{uuid4().hex}@example.test',
                          professional_id=professional.id)
        db.session.add(patient)
        db.session.flush()
        form = FormResult(form_name='form1', user_identifier=patient.email, patient_id=patient.id,
                          professional_id=str(professional.id), form_token=uuid4().hex,
                          submission_status='pending')
        db.session.add(form)
        db.session.commit()
        token, professional_id = form.form_token, professional.id
        client = self.app.test_client()
        query = f'?token={token}&prof={professional_id}'
        self.assertEqual(client.get('/form1/intro' + query + '&show_intro=true').status_code, 200)
        for number in range(1, len(questions.QUESTIONS) + 1):
            self.assertEqual(client.post('/form1/save-answer' + query,
                json={'question_id': number, 'answer': 3}).status_code, 200)
        response = client.post('/form1/complete' + query, json={})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json['success'])
        db.session.refresh(form)
        self.assertEqual(form.submission_status, 'completed')
        self.assertEqual(UserResponse.query.filter_by(form_token=token).count(), len(questions.QUESTIONS))

    def test_patient_cleanup_obeys_mysql_foreign_keys(self):
        from datetime import timedelta
        from app.models import Patient, OTPCode, ResultEmailLog
        from app.services.patient_deletion_service import PatientDeletionService
        professional = User(email=f'{uuid4().hex}@example.test', cpf=uuid4().hex[:11],
                            full_name='Synthetic Professional')
        db.session.add(professional)
        db.session.flush()
        patient = Patient(name='Synthetic Patient', email=f'{uuid4().hex}@example.test',
                          professional_id=professional.id)
        db.session.add(patient)
        db.session.flush()
        form = FormResult(form_name='form1', user_identifier=patient.email,
                          professional_id=str(professional.id), patient_id=patient.id, share_id=str(uuid4()))
        db.session.add(form)
        db.session.flush()
        form_id, share_id = form.id, form.share_id
        db.session.add_all([
            ResultEmailLog(result_id=form_id, email=patient.email, professional_id=str(professional.id)),
            OTPCode(share_id=share_id, email=patient.email, code='123456',
                    expires_at=datetime.utcnow() + timedelta(hours=1)),
        ])
        db.session.commit()
        self.assertTrue(PatientDeletionService().delete_patient_data_cascade(patient.id))
        self.assertIsNone(db.session.get(FormResult, form_id))
        self.assertEqual(OTPCode.query.filter_by(share_id=share_id).count(), 0)
        self.assertEqual(ResultEmailLog.query.filter_by(result_id=form_id).count(), 0)

    def test_patient_deletion_removes_only_its_answers(self):
        from tests.support.patient_deletion import PatientDeletionRecords, check_deletion
        for bulk in (False, True):
            with self.subTest(bulk=bulk):
                check_deletion(self, PatientDeletionRecords(), bulk)

    def test_failed_patient_deletion_restores_the_deleted_answers(self):
        from tests.support.patient_deletion import PatientDeletionRecords, check_rollback
        for bulk in (False, True):
            with self.subTest(bulk=bulk):
                check_rollback(self, PatientDeletionRecords(), bulk)

    def test_deleting_all_members_removes_what_the_accounts_own(self):
        from tests.support.patient_deletion import AccountRecords, check_account_deletion
        check_account_deletion(self, AccountRecords())

    def test_failed_deletion_of_all_members_restores_every_row(self):
        from tests.support.patient_deletion import AccountRecords, check_account_rollback
        check_account_rollback(self, AccountRecords())

    def test_deleting_one_member_removes_only_what_it_owns(self):
        from tests.support.patient_deletion import AccountRecords, check_account_deletion, member_ids
        for kind in range(3):
            with self.subTest(kind=kind):
                records = AccountRecords()
                check_account_deletion(self, records, member_ids(records)[kind])

    def test_failed_deletion_of_one_member_restores_every_row(self):
        from tests.support.patient_deletion import AccountRecords, check_account_rollback, member_ids
        for kind in range(2):
            with self.subTest(kind=kind):
                records = AccountRecords()
                check_account_rollback(self, records, member_ids(records)[kind])

    def test_an_administrator_cannot_be_deleted_as_a_member(self):
        from tests.support.patient_deletion import AccountRecords, check_administrator_is_refused
        check_administrator_is_refused(self, AccountRecords())

if __name__ == '__main__':
    unittest.main()
