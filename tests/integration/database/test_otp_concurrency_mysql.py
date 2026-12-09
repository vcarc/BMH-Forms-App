"""One-time codes against the disposable MySQL container: simultaneous requests cannot both consume a code.

BMH_TEST_MYSQL_PORT=<loopback port> python -m unittest tests.integration.database.test_otp_concurrency_mysql -v
"""
import os
import threading
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy.engine import URL

from app import create_app
from app.extensions import db
from app.models import FormResult, OTPCode
from app.services.time_service import TimeService
from config import ProductionConfig

try:
    import pytest
    pytestmark = pytest.mark.needs_mysql
except ImportError:
    pass


@unittest.skipUnless(os.getenv('BMH_TEST_MYSQL_PORT'), 'Requires disposable MySQL test port')
class TestOneTimeCodeConcurrency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = URL.create('mysql+pymysql', username='bmh_test', password='synthetic-test-user', host='127.0.0.1',
                         port=int(os.environ['BMH_TEST_MYSQL_PORT']), database='bmh_transaction_test')
        cls.app = create_app({
            'TESTING': True, 'SECRET_KEY': 'synthetic-test-key', 'SQLALCHEMY_DATABASE_URI': url,
            'SQLALCHEMY_ENGINE_OPTIONS': ProductionConfig.SQLALCHEMY_ENGINE_OPTIONS,
            'SQLALCHEMY_TRACK_MODIFICATIONS': False, 'SESSION_TYPE': 'sqlalchemy', 'SESSION_PERMANENT': False,
            'SESSION_SQLALCHEMY_TABLE': 'test_flask_sessions_otp', 'CACHE_TYPE': 'NullCache',
            'RATELIMIT_ENABLED': False, 'WTF_CSRF_ENABLED': False,
        })
        with cls.app.app_context():
            db.create_all()

    @classmethod
    def tearDownClass(cls):
        with cls.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def setUp(self):
        self.email = f'{uuid4().hex}@example.test'
        self.share = uuid4().hex
        with self.app.app_context():
            db.session.add(FormResult(form_name='form1', user_identifier=self.email, share_id=self.share,
                                      recipient_email=self.email, submission_status='completed'))
            db.session.add(OTPCode(share_id=self.share, email=self.email, code='004321',
                                   expires_at=TimeService.get_current_utc() + timedelta(minutes=10)))
            db.session.commit()

    def verify_at_once(self, requests, hold_between_check_and_claim):
        """Send identical verifications together; optionally make every request finish its check before any claims."""
        from app.blueprints.shared_results import routes
        real = routes.validate_otp
        gate = threading.Barrier(requests, timeout=10)
        answers, failures = [], []

        def checked_then_wait(*args):
            outcome = real(*args)
            gate.wait()
            return outcome

        def attempt():
            try:
                client = self.app.test_client()
                answers.append(client.post(f'/verify-share/{self.share}',
                    data={'email': self.email, 'otp': '004321'}, headers={'X-Requested-With': 'XMLHttpRequest'}))
            except Exception as error:   # pragma: no cover - reported below
                failures.append(error)

        with patch.object(routes, 'validate_otp', side_effect=checked_then_wait if hold_between_check_and_claim else real):
            threads = [threading.Thread(target=attempt) for _ in range(requests)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        self.assertEqual(failures, [])
        return sorted(answer.status_code for answer in answers)

    def code_is_used(self):
        with self.app.app_context():
            return OTPCode.query.filter_by(share_id=self.share).one().is_used

    def test_two_requests_that_both_passed_the_check_cannot_both_win(self):
        # 302 is the redirect to the result (access granted); 400 is "invalid or expired".
        self.assertEqual(self.verify_at_once(2, hold_between_check_and_claim=True), [302, 400])
        self.assertTrue(self.code_is_used())

    def test_many_unsynchronised_requests_yield_exactly_one_access(self):
        statuses = self.verify_at_once(8, hold_between_check_and_claim=False)
        self.assertEqual(statuses.count(302), 1, statuses)
        self.assertEqual(statuses.count(400), 7, statuses)
        self.assertTrue(self.code_is_used())

    def test_a_code_that_expires_between_the_check_and_the_claim_is_not_consumed(self):
        from contextlib import ExitStack
        from app.blueprints.shared_results import routes
        real = routes.validate_otp
        later = TimeService.get_current_utc() + timedelta(minutes=11)
        clock = ExitStack()
        self.addCleanup(clock.close)

        def check_then_expire(*args):
            outcome = real(*args)
            self.assertTrue(outcome[0])                        # valid when looked up
            clock.enter_context(patch.object(TimeService, 'get_current_utc', staticmethod(lambda: later)))
            return outcome                                     # ...past its ten minutes by the time it is claimed

        with patch.object(routes, 'validate_otp', side_effect=check_then_expire):
            response = self.app.test_client().post(f'/verify-share/{self.share}',
                data={'email': self.email, 'otp': '004321'}, headers={'X-Requested-With': 'XMLHttpRequest'})
        clock.close()
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.code_is_used())
