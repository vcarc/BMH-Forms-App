"""Synthetic schema/data for a brand-new Compose project; refuses existing data."""

from datetime import timedelta
from app.database import initialize_database
from sqlalchemy import inspect
import importlib
import json

from application import create_stack_app, create_stack_migration_app
from app.extensions import db
from app.models import User, Patient, FormResult, SecuritySettings, UserResponse
from app.services.time_service import TimeService

migration_app = create_stack_migration_app()
initialize_database(migration_app)
app = create_stack_app()
with app.app_context():
    # Exercise the actual fresh-database migration chain, not create_all().
    initialize_database(migration_app)
    inspector = inspect(db.engine)
    for table in db.metadata.sorted_tables:
        assert set(table.columns.keys()) == {
            column["name"] for column in inspector.get_columns(table.name)
        }, table.name
    assert User.query.count() == 0, "Refusing to seed an existing database"
    for index, role in enumerate(["owner", "other", "admin", "reset"], 1):
        user = User(
            id=index,
            email=f"{role}@example.test",
            full_name=f"Synthetic {role.title()}",
            cpf=f"1000000000{index}",
            is_confirmed=True,
            is_admin=role == "admin",
        )
        user.set_password("SyntheticPass123!")
        db.session.add(user)
    db.session.flush()
    patient = Patient(
        id=1, name="Private Patient", email="private@example.test", professional_id=1
    )
    db.session.add(patient)
    db.session.flush()
    # Separate tokens and dates support comparison, sharing and ownership tests.
    for index in range(2):
        answers = {
            str(n): 3
            for n in range(
                1,
                len(
                    importlib.import_module(
                        "app.blueprints.forms.form1.questions"
                    ).QUESTIONS
                )
                + 1,
            )
        }
        result = FormResult(
            form_name="form1",
            user_identifier=patient.email,
            patient_id=patient.id,
            professional_id="1",
            form_token=f"synthetic-completed-{index}",
            short_id=f"stack00{index}",
            share_id=f"synthetic-share-{index}",
            recipient_email="recipient@example.test",
            submission_status="completed",
            form_data=json.dumps(answers),
            result_data=json.dumps(
                importlib.import_module(
                    "app.blueprints.forms.form1.scoring"
                ).process_responses(answers)
            ),
            created_at=TimeService.get_current_utc() - timedelta(days=index + 1),
        )
        db.session.add(result)
        for question, answer in answers.items():
            db.session.add(
                UserResponse(
                    form_name="form1",
                    user_identifier=patient.email,
                    professional_id="1",
                    form_token=result.form_token,
                    question_id=int(question),
                    answer=str(answer),
                )
            )
    # The stack has reCAPTCHA keys; it stays off unless a test turns it on (test_login_protection).
    SecuritySettings.set_setting('recaptcha_enabled', False, 'bool')
    db.session.commit()
    # Re-running upgrades on a populated current schema must preserve data.
    initialize_database(migration_app)
    assert User.query.count() == 4
    assert FormResult.query.count() == 2
print("Disposable schema and synthetic users/results initialized")
