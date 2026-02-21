"""
E2E tests for the comparison (comparativo) flow.
Tests selection page, create comparison, view comparison, and page wiring for compare.js
(dates emptied when form type changes).
"""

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
                email='compare_pro@test.com',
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

    def test_compare_requires_login(self, app, client):
        """Unauthenticated access to comparativo redirects to login."""
        with app.app_context():
            response = client.get('/comparativo/')
            assert response.status_code == 302
            assert 'login' in response.location.lower()

    def test_compare_selection_page_after_login(
        self, app, client, professional, two_form1_self_eval_results
    ):
        """Authenticated professional can open comparison selection page with compare.js wired."""
        with app.app_context():
            # Login
            response = client.post(
                '/login',
                data={'email': professional['email'], 'password': professional['password']},
                follow_redirects=False,
            )
            assert response.status_code == 302
            assert 'home' in response.location or 'dashboard' in response.location or response.location == '/'

            # Selection page
            response = client.get('/comparativo/')
            assert response.status_code == 200
            content = response.get_data(as_text=True)
            assert 'comparat' in content.lower() or 'comparar' in content.lower()
            # Page must load compare page script (pages/compare.js)
            assert 'js/pages/compare.js' in content or 'pages/compare.js' in content
            # Root must have data-compare-select so compare.js can attach and clear dates on form type change
            assert 'data-compare-select' in content
            assert 'data-api-url' in content
            assert 'data-max-forms' in content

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

    def test_compare_selection_page_has_structure_for_clear_dates_on_form_type_change(
        self, app, client, professional, two_form1_self_eval_results
    ):
        """Selection page has elements/ids so compare.js can clear dates when form type (avaliação) changes."""
        with app.app_context():
            client.post(
                '/login',
                data={'email': professional['email'], 'password': professional['password']},
                follow_redirects=False,
            )
            response = client.get('/comparativo/')
            assert response.status_code == 200
            content = response.get_data(as_text=True)
            # Self-eval form: form type dropdown and dates dropdown so JS can clear dates on form type change
            assert 'self-eval-form-type-select' in content
            assert 'self-eval-dates-dropdown' in content
            assert 'self-eval-form-ids-input' in content
            assert 'self-eval-compare-button' in content
            # Patients form same structure
            assert 'patients-form-type-select' in content
            assert 'patients-dates-dropdown' in content
            assert 'patients-form-ids-input' in content

    def test_compare_api_comparable_forms_per_form_type(
        self, app, client, professional, two_form1_self_eval_results
    ):
        """API returns comparable forms per form type; changing form type gets different data (dates cleared in UI)."""
        with app.app_context():
            client.post(
                '/login',
                data={'email': professional['email'], 'password': professional['password']},
                follow_redirects=False,
            )
            # Form1 self-eval: we have two form1 results
            r1 = client.get('/comparativo/api/comparable-forms?form_name=form1')
            assert r1.status_code == 200
            data1 = r1.get_json()
            assert 'forms' in data1
            assert len(data1['forms']) == 2

            # Form2 self-eval: no form2 results, so different list (empty) – UI would clear dates
            r2 = client.get('/comparativo/api/comparable-forms?form_name=form2')
            assert r2.status_code == 200
            data2 = r2.get_json()
            assert 'forms' in data2
            assert len(data2['forms']) == 0

            # Form type change (form1 -> form2) returns different data; compare.js clears dates selection
            assert data1['forms'] != data2['forms']
