"""Local dashboard data: random synthetic identities and real application scoring."""
import argparse
import importlib
import json
import os
import secrets
from uuid import uuid4
from dataclasses import dataclass, field

from flask import current_app
from app.extensions import db
from app.models import FormResult, Patient, User, UserResponse


@dataclass
class SeededProfiles:
    professional: User
    patient: Patient
    password: str = field(repr=False)


def _synthetic_cpf():
    """Generate a fresh checksum-valid identifier for a synthetic local account."""
    digits = [secrets.randbelow(10) for _ in range(9)]
    if len(set(digits)) == 1:
        digits[0] = (digits[0] + 1) % 10
    for length in (9, 10):
        remainder = sum(digit * (length + 1 - index)
                        for index, digit in enumerate(digits)) % 11
        digits.append(0 if remainder < 2 else 11 - remainder)
    value = ''.join(map(str, digits))
    return f'{value[:3]}.{value[3:6]}.{value[6:9]}-{value[9:]}'


def seed_profiles(form_name):
    """Create an independent synthetic professional, patient and scored results."""
    environment = current_app.config.get('APP_ENV')
    if environment not in ('development', 'testing') or (environment == 'testing' and not current_app.testing):
        raise RuntimeError('Dashboard fixtures are allowed only in development or isolated tests')
    if form_name not in ('form1', 'form2', 'form3', 'form4'):
        raise ValueError('Unknown questionnaire')
    profiles = importlib.import_module(f'tests.fixtures.dashboard.create_{form_name}_stage_tests').profiles()
    scoring = importlib.import_module(f'app.blueprints.forms.{form_name}.scoring').process_responses
    marker = secrets.token_hex(12)
    password = secrets.token_urlsafe(24)
    try:
        professional = User(full_name=f'Synthetic Professional {marker}',
                            email=f'professional-{marker}@example.test',
                            cpf=_synthetic_cpf(), is_confirmed=True)
        professional.set_password(password)
        db.session.add(professional)
        db.session.flush()
        patient = Patient(name=f'Synthetic Patient {marker}',
                          email=f'patient-{marker}@example.test',
                          professional_id=professional.id)
        db.session.add(patient)
        db.session.flush()
        for _, answers in profiles:
            token = secrets.token_urlsafe(32)
            result = FormResult(form_name=form_name, form_data=json.dumps(answers),
                                result_data=json.dumps(scoring(answers)), user_identifier=patient.email,
                                professional_id=str(professional.id), patient_id=patient.id,
                                form_token=token, share_id=str(uuid4()), share_token=secrets.token_urlsafe(32),
                                submission_status='completed')
            db.session.add(result)
            for question, answer in answers.items():
                db.session.add(UserResponse(user_identifier=patient.email, form_name=form_name,
                                           question_id=int(question), answer=str(answer),
                                           professional_id=str(professional.id), form_token=token))
        db.session.commit()
        return SeededProfiles(professional, patient, password)
    except Exception:
        db.session.rollback()
        raise


def run_cli(form_name):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    # Match normal local startup without reading Parameter Store or starting jobs.
    from dotenv import load_dotenv
    load_dotenv()
    if os.getenv('APP_ENV') != 'development':
        parser.error('Dashboard fixtures require APP_ENV=development')
    if not os.getenv('SQLALCHEMY_DATABASE_URI'):
        parser.error('SQLALCHEMY_DATABASE_URI must be supplied by local configuration')
    from app.database import create_migration_app, initialize_database
    app = create_migration_app()
    initialize_database(app, validate_only=True)
    with app.app_context():
        seeded = seed_profiles(form_name)
        print(f'Created {form_name} profiles for {seeded.patient.name}')
        print(f'Local synthetic login: {seeded.professional.email}')
        print(f'Generated local password (not stored in plaintext): {seeded.password}')
