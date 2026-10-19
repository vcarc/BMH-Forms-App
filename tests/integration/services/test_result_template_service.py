"""
Unit tests for ResultTemplateService.
"""

import pytest
from unittest.mock import patch, MagicMock
from app.services.result_template_service import ResultTemplateService
from app.models import User, Patient, FormResult
from app.extensions import db, cache


@pytest.mark.services
class TestResultTemplateService:
    """Test ResultTemplateService."""

    def test_form_display_names_mapping(self, app_context):
        assert ResultTemplateService.get_form_display_name("form1") == "Escala de Estágios de Mudança"
        assert ResultTemplateService.get_form_display_name("form2") == "Roda da Saúde"
        assert ResultTemplateService.get_form_display_name("form3") == "Rastreamento Metabólico"
        assert ResultTemplateService.get_form_display_name("form4") == "DASS-21"
        assert ResultTemplateService.get_form_display_name("unknown") == "Unknown"

    def test_get_form_display_name_uses_cache(self, app_context):
        with patch.object(cache, "get", return_value="Cached Name"):
            name = ResultTemplateService.get_form_display_name("form1")
        assert name == "Cached Name"

    def test_prepare_template_vars_minimal(self, app_context):
        result = {
            "form_name": "form1",
            "form_data": {},
            "user_identifier": "u@x-com.example.test",
            "professional_id": "1",
        }
        vars = ResultTemplateService.prepare_template_vars(
            result, patient_name="Patient", professional_name="Prof",
            is_shared_view=False, is_print_mode=False,
        )
        assert vars["result"] == result
        assert vars["form_name"] == "form1"
        assert vars["patient_name"] == "Patient"
        assert vars["professional_name"] == "Prof"
        assert vars["form_display_name"] == "Escala de Estágios de Mudança"
        assert vars["is_shared_view"] is False
        assert vars["is_print_mode"] is False

    def test_get_patient_and_professional_info_self_eval(self, app_context, confirmed_user):
        result = {
            "user_identifier": confirmed_user.email,
            "professional_id": str(confirmed_user.id),
        }
        patient_name, professional_name, is_self_eval = ResultTemplateService.get_patient_and_professional_info(
            result, form_result_obj=None
        )
        assert is_self_eval is True
        assert professional_name == confirmed_user.full_name

    def test_get_patient_and_professional_info_with_patient(self, app_context, confirmed_user, sample_patient):
        form_result = FormResult(
            user_identifier=sample_patient.email,
            form_name="form1",
            professional_id=str(confirmed_user.id),
            patient_id=sample_patient.id,
            submission_status="completed",
        )
        db.session.add(form_result)
        db.session.commit()
        result = {
            "user_identifier": sample_patient.email,
            "professional_id": str(confirmed_user.id),
        }
        patient_name, professional_name, is_self_eval = ResultTemplateService.get_patient_and_professional_info(
            result, form_result_obj=form_result
        )
        assert is_self_eval is False
        assert patient_name == sample_patient.name
        assert professional_name == confirmed_user.full_name