"""
Integration tests for compare (comparativo) API and create validation.
Uses app/client/authenticated_client from conftest.
"""

import pytest
import json
from datetime import datetime, timezone, timedelta
from app.models import User, FormResult
from app.extensions import db


@pytest.fixture
def two_form1_results(app_context, confirmed_user):
    """Two completed form1 self-evaluation results for confirmed_user."""
    form_answers = {str(i): '3' for i in range(1, 33)}
    form_data_json = json.dumps(form_answers)
    base_time = datetime.now(timezone.utc) - timedelta(days=7)
    results = []
    for i in range(2):
        fr = FormResult(
            form_name='form1',
            user_identifier=confirmed_user.email,
            professional_id=str(confirmed_user.id),
            patient_id=None,
            submission_status='completed',
            form_data=form_data_json,
            result_data=json.dumps({'scores': {'total': 17}}),
            short_id=f'cmp{confirmed_user.id:04d}{i}',
            created_at=base_time + timedelta(days=i),
        )
        db.session.add(fr)
        db.session.flush()
        results.append(fr.id)
    db.session.commit()
    return results


class TestCompareAPI:
    """Test /comparativo/api/comparable-forms."""

    def test_api_requires_auth(self, client):
        """Without login, API returns 401."""
        response = client.get('/comparativo/api/comparable-forms?form_name=form1')
        assert response.status_code == 401
        data = response.get_json()
        assert data.get('error') == 'Not authenticated'

    def test_api_invalid_form_name(self, authenticated_client):
        """Invalid or missing form_name returns 400."""
        r = authenticated_client.get('/comparativo/api/comparable-forms')
        assert r.status_code == 400
        assert r.get_json().get('error') == 'Invalid form_name'

        r = authenticated_client.get('/comparativo/api/comparable-forms?form_name=invalid')
        assert r.status_code == 400
        assert r.get_json().get('error') == 'Invalid form_name'

    def test_api_valid_returns_forms(self, authenticated_client, two_form1_results, confirmed_user, sample_user):
        """Valid form_name returns JSON with forms and count."""
        excluded = [
            FormResult(form_name='form1', user_identifier=confirmed_user.email,
                       professional_id=str(confirmed_user.id), submission_status='pending'),
            FormResult(form_name='form2', user_identifier=confirmed_user.email,
                       professional_id=str(confirmed_user.id), submission_status='completed'),
            FormResult(form_name='form1', user_identifier=sample_user.email,
                       professional_id=str(sample_user.id), submission_status='completed'),
        ]
        db.session.add_all(excluded)
        db.session.commit()
        response = authenticated_client.get('/comparativo/api/comparable-forms?form_name=form1')
        assert response.status_code == 200
        data = response.get_json()
        assert 'forms' in data
        assert 'count' in data
        assert data['count'] == 2
        assert {row['id'] for row in data['forms']} == set(two_form1_results)


class TestCompareCreateValidation:
    """Test create_compare POST validation (redirects and flashes)."""

    def test_create_requires_login(self, client, two_form1_results):
        """POST without login redirects to login."""
        form_ids = ','.join(str(i) for i in two_form1_results)
        response = client.post(
            '/comparativo',
            data={
                'form_ids': form_ids,
                'selected_form_type': 'form1',
                'is_self_evaluation': 'true',
            },
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert response.location == '/login'
        with client.session_transaction() as session:
            assert not session.get('comparisons')

    def test_create_empty_form_ids_redirects(self, authenticated_client):
        """POST with no form_ids selected redirects back to selection with error."""
        response = authenticated_client.post(
            '/comparativo',
            data={
                'form_ids': '',
                'selected_form_type': 'form1',
                'is_self_evaluation': 'true',
            },
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert '/comparativo/' in response.location
        with authenticated_client.session_transaction() as session:
            assert not session.get('comparisons')

    def test_create_single_form_id_redirects(self, authenticated_client, two_form1_results):
        """POST with only one form_id redirects back (need at least 2)."""
        response = authenticated_client.post(
            '/comparativo',
            data={
                'form_ids': str(two_form1_results[0]),
                'selected_form_type': 'form1',
                'is_self_evaluation': 'true',
            },
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert '/comparativo/' in response.location
        with authenticated_client.session_transaction() as session:
            assert not session.get('comparisons')
