"""Shared-result journey through Flask HTTP endpoints; SMTP is mocked."""
import json
from datetime import datetime
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import FormResult, OTPCode
from app.blueprints.forms.form1.questions import QUESTIONS
from app.blueprints.forms.form1.scoring import process_responses


@pytest.fixture
def shared_result(app_context, confirmed_user):
    answers = {str(number): 3 for number in range(1, len(QUESTIONS) + 1)}
    result = FormResult(
        user_identifier="patient@example.test",
        recipient_email="recipient@example.test",
        form_name="form1",
        professional_id=str(confirmed_user.id),
        submission_status="completed",
        share_id=uuid4().hex,
        form_data=json.dumps(answers),
        result_data=json.dumps(process_responses(answers)),
    )
    db.session.add(result)
    db.session.commit()
    return result


def test_full_shared_result_flow(app, client, shared_result):
    share_id = shared_result.share_id
    email = shared_result.recipient_email
    response = client.get(f"/verify-share/{share_id}")
    assert response.status_code == 200

    with patch("app.blueprints.shared_results.routes.send_otp_email", return_value=True) as send:
        response = client.post(
            f"/request-otp/{share_id}", data={"email": email},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
    assert response.status_code == 200
    assert response.json["success"] is True
    record = OTPCode.query.filter_by(share_id=share_id, email=email).one()
    send.assert_called_once_with(email, record.code)
    assert record.is_used is False

    response = client.post(
        f"/verify-share/{share_id}", data={"email": email, "otp": record.code},
    )
    assert response.status_code == 302
    assert response.location == f"/view-shared-result/{share_id}"
    db.session.refresh(record)
    assert record.is_used is True
    with client.session_transaction() as session:
        assert datetime.fromisoformat(session["verified_shares"][share_id]) > datetime.utcnow()
    response = client.get(response.location)
    assert response.status_code == 200
    assert "resultado" in response.get_data(as_text=True).lower()
