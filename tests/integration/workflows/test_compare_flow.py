"""Comparison creation and rendering through real routes and database queries."""
import json
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from flask import template_rendered

from app.extensions import db
from app.models import FormResult


def test_compare_create_and_view(app_context, client, confirmed_user):
    records = []
    for index in range(2):
        result = FormResult(
            form_name='form1', user_identifier=confirmed_user.email,
            professional_id=str(confirmed_user.id), patient_id=None,
            submission_status='completed', form_token=uuid4().hex,
            form_data=json.dumps({str(q): '3' for q in range(1, 33)}),
            created_at=datetime(2026, 1, 15, 12) + timedelta(days=index),
        )
        db.session.add(result)
        records.append(result)
    db.session.commit()
    ids = [record.id for record in records]
    login = client.post('/login', data={
        'email': confirmed_user.email, 'password': 'ConfirmedPass123!',
    })
    assert login.status_code == 302
    response = client.post('/comparativo', data={
        'form_ids': ','.join(map(str, ids)), 'selected_form_type': 'form1',
        'is_self_evaluation': 'true',
    })
    assert response.status_code == 302
    comparison_id = response.location.rsplit('/', 1)[-1]
    assert str(UUID(comparison_id)) == comparison_id
    with client.session_transaction() as session:
        stored = session['comparisons'][comparison_id]
        assert stored['form_ids'] == ids
        assert stored['user_id'] == confirmed_user.id
        assert stored['is_self_evaluation'] is True

    contexts = []

    def rendered(sender, template, context, **extra):
        if 'forms_json' in context:
            contexts.append(context)

    with template_rendered.connected_to(rendered, app_context):
        page = client.get(response.location)
    assert page.status_code == 200
    assert len(contexts) == 1
    context = contexts[0]
    assert context['form_name'] == 'form1'
    assert {row['id'] for row in context['forms_json']} == set(ids)
    assert all(row['score_data']['readiness_score'] == 6 for row in context['forms_json'])
    assert context['form_display_name'] in page.get_data(as_text=True)
