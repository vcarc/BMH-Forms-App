"""Security-attempt retention and persisted runtime-setting contracts."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.extensions import db
from app.models import SecurityAttempt, SecuritySettings


@pytest.mark.models
class TestSecurityAttempt:
    def test_attempt_metadata_and_defaults_are_persisted(self, app_context):
        before = datetime.now(timezone.utc).replace(tzinfo=None)
        attempt = SecurityAttempt(email='user@example.test', attempt_type='login', attempt_count=1)
        db.session.add(attempt)
        db.session.commit()
        db.session.expire_all()
        after = datetime.now(timezone.utc).replace(tzinfo=None)
        assert attempt.email == 'user@example.test'
        assert attempt.attempt_type == 'login'
        assert attempt.attempt_count == 1
        assert attempt.was_successful is False
        assert before <= attempt.attempted_at <= after

    @pytest.mark.parametrize('hours', [1, 3])
    def test_cleanup_removes_only_attempts_before_the_retention_cutoff(self, app_context, hours):
        now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
        cutoff = now.replace(tzinfo=None) - timedelta(hours=hours)
        records = [
            SecurityAttempt(email='expired@example.test', attempt_type='forgot_password',
                            attempt_count=1, attempted_at=cutoff - timedelta(microseconds=1)),
            SecurityAttempt(email='boundary@example.test', attempt_type='login',
                            attempt_count=1, attempted_at=cutoff),
            SecurityAttempt(email='recent@example.test', attempt_type='login',
                            attempt_count=1, attempted_at=cutoff + timedelta(microseconds=1)),
        ]
        db.session.add_all(records)
        db.session.commit()
        expired_id, boundary_id, recent_id = [record.id for record in records]
        with patch('app.services.time_service.TimeService.get_current_utc', return_value=now):
            assert SecurityAttempt.cleanup_old_attempts(hours_to_keep=hours) == 1
        assert db.session.get(SecurityAttempt, expired_id) is None
        assert {record.id for record in SecurityAttempt.query.all()} == {boundary_id, recent_id}


@pytest.mark.models
class TestSecuritySettings:
    def test_missing_or_unavailable_settings_return_the_default(self, app_context):
        default = object()
        assert SecuritySettings.get_setting('missing', default) is default
        with patch('sqlalchemy.inspect', side_effect=RuntimeError('Synthetic database error')):
            assert SecuritySettings.get_setting('missing', default) is default

    def test_setting_types_round_trip_and_update_the_existing_row(self, app_context, admin_user):
        now = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
        cases = [
            ('string', 'hello', 'updated'), ('bool', True, False),
            ('int', 42, 0), ('float', 0.5, 0.0),
            ('json', {'first': 1}, {'second': [2, 3]}),
        ]
        for kind, original, updated in cases:
            key = 'synthetic_' + kind
            with patch('app.services.time_service.TimeService.get_current_utc', return_value=now):
                setting = SecuritySettings.set_setting(key, original, kind,
                                                        updated_by=admin_user.id, description='Original description')
            identifier = setting.id
            db.session.expire_all()
            assert SecuritySettings.get_setting(key) == original
            with patch('app.services.time_service.TimeService.get_current_utc', return_value=now + timedelta(minutes=1)):
                SecuritySettings.set_setting(key, updated, kind, updated_by=admin_user.id)
            db.session.expire_all()
            value = SecuritySettings.get_setting(key)
            assert value == updated and type(value) is type(updated)
            row = SecuritySettings.query.filter_by(setting_key=key).one()
            assert row.id == identifier
            assert row.updated_by == admin_user.id
            assert row.description == 'Original description'
            assert row.updated_at == (now + timedelta(minutes=1)).replace(tzinfo=None)
        assert SecuritySettings.query.count() == len(cases)

    def test_malformed_typed_values_return_the_default(self, app_context):
        default = object()
        for kind, value in [('int', 'invalid'), ('float', 'invalid'), ('json', '{invalid'), ('string', None)]:
            key = 'invalid_' + kind
            db.session.add(SecuritySettings(setting_key=key, setting_type=kind, setting_value=value))
            db.session.commit()
            db.session.expire_all()
            assert SecuritySettings.get_setting(key, default) is default
