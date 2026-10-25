"""Dashboard fixtures own their identities and never require existing accounts."""
import importlib
import json

import pytest

from app.extensions import db
from app.models import FormResult, Patient, User, UserResponse
from tests.fixtures.dashboard.seed import seed_profiles


@pytest.mark.parametrize('form_name,count', [('form1', 4), ('form2', 5), ('form3', 4), ('form4', 5)])
def test_creates_self_contained_scored_profiles(app_context, form_name, count):
    seeded = seed_profiles(form_name)
    assert seeded.professional.is_confirmed
    assert not seeded.professional.is_admin
    assert seeded.professional.email.endswith('@example.test')
    assert seeded.professional.check_password(seeded.password)
    assert seeded.password not in repr(seeded)
    assert seeded.patient.professional_id == seeded.professional.id
    assert seeded.patient.email.endswith('@example.test')
    results = FormResult.query.filter_by(patient_id=seeded.patient.id).all()
    assert len(results) == count
    assert len({result.form_token for result in results}) == count
    scorer = importlib.import_module(f'app.blueprints.forms.{form_name}.scoring').process_responses
    for result in results:
        answers = json.loads(result.form_data)
        assert json.loads(result.result_data) == json.loads(json.dumps(scorer(answers)))
        assert result.professional_id == str(seeded.professional.id)
        assert UserResponse.query.filter_by(form_token=result.form_token).count() == len(answers)


def test_repeated_runs_create_independent_accounts_and_preserve_previous_data(app_context):
    first = seed_profiles('form1')
    second = seed_profiles('form1')
    assert first.professional.id != second.professional.id
    assert first.professional.email != second.professional.email
    assert first.professional.cpf != second.professional.cpf
    assert first.professional.full_name != second.professional.full_name
    assert first.password != second.password
    assert first.patient.name != second.patient.name
    assert User.query.count() == Patient.query.count() == 2
    assert FormResult.query.count() == 8


def test_refuses_nonlocal_or_unverified_test_environments_without_writing(app_context, monkeypatch):
    for environment, testing in [
        ('production', True), ('staging', True), ('testing', False),
        (None, True), ('unknown', True),
    ]:
        with monkeypatch.context() as settings:
            settings.setitem(app_context.config, 'APP_ENV', environment)
            settings.setitem(app_context.config, 'TESTING', testing)
            with pytest.raises(RuntimeError, match='only in development or isolated tests'):
                seed_profiles('form1')
        assert User.query.count() == Patient.query.count() == FormResult.query.count() == 0


def test_scoring_failure_preserves_existing_data(app_context, monkeypatch, sample_form_result):
    existing = {
        model: {record.id for record in db.session.query(model).all()}
        for model in (User, Patient, FormResult, UserResponse)
    }
    scorer = importlib.import_module('app.blueprints.forms.form1.scoring')
    original = scorer.process_responses
    calls = 0

    def fail_after_first_result(answers):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError('Synthetic scoring failure')
        return original(answers)

    monkeypatch.setattr(scorer, 'process_responses', fail_after_first_result)
    with pytest.raises(ValueError, match='Synthetic scoring failure'):
        seed_profiles('form1')
    for model, identifiers in existing.items():
        assert {record.id for record in db.session.query(model).all()} == identifiers
    assert db.session.get(FormResult, sample_form_result.id).submission_status == 'completed'


def test_cli_rejects_production_before_app_creation(monkeypatch):
    import sys
    import app.database
    import dotenv
    from tests.fixtures.dashboard.seed import run_cli

    monkeypatch.setattr(sys, 'argv', ['dashboard-fixtures'])
    monkeypatch.setattr(dotenv, 'load_dotenv', lambda: None)

    def forbidden():
        pytest.fail('Must reject production before creating an application')

    monkeypatch.setattr(app.database, 'create_migration_app', forbidden)
    for environment in ('production', 'staging', 'testing', ''):
        monkeypatch.setenv('APP_ENV', environment)
        with pytest.raises(SystemExit) as error:
            run_cli('form1')
        assert error.value.code == 2


@pytest.mark.parametrize('label,severity', [
    ('Normal', 'normal'), ('Leve', 'mild'), ('Moderado', 'moderate'),
    ('Severo', 'severe'), ('Extremamente Severo', 'extremely_severe'),
])
def test_dass_fixture_profiles_match_real_severity(label, severity):
    from tests.fixtures.dashboard.create_form4_stage_tests import create_form4_test_data
    from app.blueprints.forms.form4.scoring import process_responses

    scores = process_responses(create_form4_test_data(label))['scores']
    assert {scale['severity'] for scale in scores['subscales'].values()} == {severity}
