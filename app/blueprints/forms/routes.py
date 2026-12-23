from flask import Blueprint, render_template, request, session, redirect, url_for, flash, jsonify, current_app
from app.extensions import db
from app.models import Patient, FormResult, UserResponse
from app.blueprints.forms.utils import save_answer_to_database, get_all_answers_from_database, get_latest_answered_question, clear_form_answers_from_database, validate_answers, save_form_result
# FormSessionManager removed - using clean session_service.py instead
from app.services.form_status_service import FormStatusService
import json
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

# OLD: decorators.py and session_manager.py DELETED - replaced with clean session_service.py, validation.py, responses.py

def get_required_forms_for_patient(patient):
    """
    Determine which forms are required for a patient.
    
    Args:
        patient (Patient): The patient object
        
    Returns:
        list: List of form names required for this patient
    """
    try:
        # Use FormStatusService to get pending forms
        service = FormStatusService()
        forms = service.get_patient_forms(patient.id)
        return [form['form_name'] for form in forms['pending']]
    except Exception as e:
        logger.error(f"Error getting required forms for patient {patient.id}: {str(e)}")
        return []

def get_current_active_form(patient, professional_id):
    """
    Determine which form the patient should be working on currently.
    
    Args:
        patient (Patient): The patient object
        professional_id (int): The professional ID
        
    Returns:
        str: The form name the patient should be working on, or None if all completed
    """
    try:
        # Use FormService for session-aware form navigation
        from .services import FormService
        return FormService.get_session_aware_active_form(patient.id, professional_id)
    except Exception as e:
        logger.error(f"Error getting current active form for patient {patient.id}: {str(e)}")
        return None

def create_form_blueprint(form_name, questions_module):
    form_bp = Blueprint(form_name, __name__, url_prefix=f'/{form_name}')
    
    @form_bp.route('/save-answer', methods=['POST'])
    def save_answer():
        """
        CLEAN answer saving endpoint - delegates to service layer.
        """
        from .services import FormService
        
        # Delegate to service layer
        return FormService.handle_save_answer_request(form_name)

    @form_bp.route('/intro', methods=['GET', 'POST'])
    def intro():
        """
        CLEAN intro endpoint - delegates to service layer.
        """
        from .services import FormService
        
        # Delegate to service layer
        context = FormService.handle_intro_request(form_name, questions_module)
        
        # Check if service returned an error response
        if hasattr(context, 'status_code'):  # It's a Flask Response object
            return context
        
        # Return template with context
        return render_template('forms/intro.html', **context)

    @form_bp.route('/', methods=['GET'])
    def root():
        """Single entry point - redirect to intro with any parameters."""
        # The query string is appended as text: passed to url_for as arguments, names such as _method or endpoint change how the URL is built.
        target = url_for(f'{form_name}.intro')
        if request.query_string:
            target += '?' + request.query_string.decode(errors='replace')
        return redirect(target)

    @form_bp.route('/question/<int:question_number>', methods=['GET', 'POST'])
    def question(question_number):
        """
        CLEAN question endpoint - delegates to service layer.
        """
        from .services import FormService
        
        # Delegate to service layer
        context = FormService.handle_question_request(form_name, question_number, questions_module)
        
        # Check if service returned an error response
        if hasattr(context, 'status_code'):  # It's a Flask Response object
            return context
        
        # Return template with context
        return render_template('forms/question.html', **context)



    @form_bp.route('/complete', methods=['POST'])
    def complete_form():
        """
        CLEAN form completion endpoint - delegates to service layer.
        """
        from .services import FormService
        
        # Delegate to service layer
        return FormService.handle_complete_form_request(form_name, questions_module)

    @form_bp.route('/completion', methods=['GET'])
    def show_completion():
        """
        CLEAN completion page endpoint - delegates to service layer.
        """
        from .services import FormService
        
        # Delegate to service layer
        context = FormService.handle_completion_page_request(form_name, questions_module)
        
        # Check if service returned an error response
        if hasattr(context, 'status_code'):  # It's a Flask Response object
            return context
        
        # Return template with context
        return render_template('forms/complete.html', **context)

    return form_bp