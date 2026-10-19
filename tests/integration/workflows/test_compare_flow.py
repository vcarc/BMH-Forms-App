"""Backend comparison creation/view journey; browser interactions live under tests/browser."""

import pytest
import json
from datetime import datetime, timezone, timedelta

from app import create_app, db
from app.models import User, FormResult


class TestCompareFlow:
    """Test comparison selection, create, and view flows."""

    @pytest.fixture
    def app(self):
        """Create test app with test database."""
        test_config = {
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_TRACK_MODIFICATIONS': False,
            'SECRET_KEY': 'test-secret-key',
            'WTF_CSRF_ENABLED': False,
            'MAIL_SUPPRESS_SEND': True,
            'SESSION_TYPE': 'filesystem',
            'SESSION_FILE_DIR': '/tmp/flask_session_test',
        }
        app = create_app(test_config)
        with app.app_context():
            db.create_all()
            yield app
            db.session.remove()
            db.drop_all()

    @pytest.fixture
    def client(self, app):
        """Create test client."""
        return app.test_client()

    @pytest.fixture
    def professional(self, app):
        """Create a confirmed professional (for login and compare). Returns dict with id, email, password for session-safe use."""
        with app.app_context():
            professional = User(
                email='compare_pro@test-com.example.test',
                cpf='12345678999',
                full_name='Dr. Compare Test',
                is_admin=False,
                is_confirmed=True,
            )
            professional.set_password('password123')
            db.session.add(professional)
            db.session.commit()
            return {
                'id': professional.id,
                'email': professional.email,
                'password': 'password123',
            }

    @pytest.fixture
    def two_form1_self_eval_results(self, app, professional):
        """Create two completed form1 self-evaluation results for the professional."""
        with app.app_context():
            # Minimal form1 answers (32 questions) so scoring can run
            form_answers = {str(i): '3' for i in range(1, 33)}
            form_data_json = json.dumps(form_answers)

            base_time = datetime.now(timezone.utc) - timedelta(days=7)
            results = []
            for i in range(2):
                fr = FormResult(
                    form_name='form1',
                    user_identifier=professional['email'],
                    professional_id=str(professional['id']),
                    patient_id=None,
                    submission_status='completed',
                    form_data=form_data_json,
                    result_data=json.dumps({'scores': {'total': 17}}),
                    short_id=f'cmp{professional["id"]:04d}{i}',  # e.g. cmp00010, cmp00011
                    created_at=base_time + timedelta(days=i),
                )
                db.session.add(fr)
                db.session.flush()
                results.append(fr.id)
            db.session.commit()
            return results



    def test_compare_create_and_view(
        self, app, client, professional, two_form1_self_eval_results
    ):
        """Create a comparison and view it: select two form1 dates, POST, then view comparison page."""
        with app.app_context():
            form_ids_str = ','.join(str(i) for i in two_form1_self_eval_results)

            # Login
            client.post(
                '/login',
                data={'email': professional['email'], 'password': professional['password']},
                follow_redirects=False,
            )

            # Create comparison
            response = client.post(
                '/comparativo',
                data={
                    'form_ids': form_ids_str,
                    'selected_form_type': 'form1',
                    'is_self_evaluation': 'true',
                },
                follow_redirects=False,
            )
            assert response.status_code == 302
            assert '/comparativo/' in response.location
            comparison_id = response.location.split('/comparativo/')[-1].rstrip('/')
            assert len(comparison_id) > 10  # UUID-like

            # View comparison page
            response = client.get(response.location)
            assert response.status_code == 200
            content = response.get_data(as_text=True)
            assert 'comparat' in content.lower() or 'form1' in content.lower() or 'evolução' in content.lower()
