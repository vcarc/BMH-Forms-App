"""
Clean validation service for forms.
Single responsibility: validate tokens, forms, and permissions.
"""
from typing import Tuple, Optional, Dict, Any
from app.models import Patient, FormResult, UserResponse
from app.services.form_status_service import FormStatusService
from app.extensions import db
import logging

logger = logging.getLogger(__name__)


class FormValidator:
    """Clean validation logic for form operations."""
    
    @staticmethod
    def validate_token_and_get_context(token: str, professional_id: int, 
                                     form_name: str, allow_completed: bool = False) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Validate form token and get all context needed for form operations.
        
        Args:
            token: Form instance token
            professional_id: Professional ID from request
            form_name: Name of the form
            allow_completed: Whether to allow completed forms (for completion processing)
            
        Returns:
            Tuple of (is_valid, error_message, context_dict)
            context_dict contains: patient_id, user_email, form_data
        """
        try:
            # Basic parameter validation
            if not token or not professional_id:
                return False, "Missing token or professional ID", None
            
            # Use appropriate FormStatusService validation based on context
            service = FormStatusService()
            if allow_completed:
                # For completion processing - allow completed forms
                is_valid, error_msg, form_data = service.validate_form_instance_access_for_completion(token)
            else:
                # For normal form access - block completed forms
                is_valid, error_msg, form_data = service.validate_form_instance_access(token)
            
            if not is_valid:
                return False, error_msg, None
            
            # Verify professional ID matches
            if str(form_data['professional_id']) != str(professional_id):
                return False, "Invalid professional access", None
            
            # Verify form name matches
            if form_data['form_name'] != form_name:
                return False, "Form name mismatch", None
            
            # Get patient info
            patient = db.session.get(Patient, form_data['patient_id'])
            if not patient:
                return False, "Patient not found", None
            
            context = {
                'patient_id': form_data['patient_id'],
                'user_email': form_data['user_identifier'],
                'professional_id': form_data['professional_id'],
                'token': token,
                'form_name': form_name,
                'patient': patient
            }
            
            # Copy any additional flags from form_data (e.g. _is_completed)
            if '_is_completed' in form_data:
                context['_is_completed'] = form_data['_is_completed']
            
            return True, "", context
            
        except Exception as e:
            logger.error(f"Error validating token {token[:8] if token else 'None'}: {e}")
            return False, "Internal validation error", None
    
    @staticmethod
    def validate_completion_ready(user_email: str, form_name: str, 
                                professional_id: int, token: str,
                                questions_module) -> Tuple[bool, str]:
        """
        Check if form is ready for completion (all questions answered).
        
        Args:
            user_email: Patient email
            form_name: Name of the form
            professional_id: Professional ID
            token: Form token
            questions_module: Form questions module
            
        Returns:
            Tuple of (is_ready, error_message)
        """
        try:
            from .session_service import FormSessionService
            from app.blueprints.forms.utils import validate_answers
            
            # Get all answers from session (the source of truth)
            session_answers = FormSessionService.get_all_answers(form_name)
            
            # Convert string keys to integer keys for validation
            answers = {int(q_id): answer for q_id, answer in session_answers.items()}
            
            logger.info(f"🔍 VALIDATION: Session answers: {session_answers}")
            logger.info(f"🔍 VALIDATION: Converted answers: {answers}")
            
            # Validate all questions are answered
            total_questions = len(questions_module.QUESTIONS)
            is_valid, error_msg = validate_answers(answers, total_questions)
            
            if not is_valid:
                return False, error_msg
            
            return True, ""
            
        except Exception as e:
            logger.error(f"Error validating completion readiness for {form_name}: {e}")
            return False, "Error checking form completion status"
    
    @staticmethod
    def check_professional_self_answer(professional_id: int, session_user_id: Optional[int]) -> bool:
        """
        Check if professional is trying to answer their own form.
        
        Args:
            professional_id: Professional who sent the form
            session_user_id: Current logged-in user ID (if any)
            
        Returns:
            bool: True if professional is trying to answer own form
        """
        if session_user_id is None:
            return False
        
        return str(session_user_id) == str(professional_id)
    
    @staticmethod
    def get_last_answered_question(user_email: str, form_name: str, 
                                 professional_id: int, token: str) -> int:
        """
        Get the last answered question number for form navigation.
        
        Args:
            user_email: Patient email
            form_name: Name of the form
            professional_id: Professional ID
            token: Form token
            
        Returns:
            int: Last answered question number (0 if none answered)
        """
        try:
            from app.blueprints.forms.utils import get_all_answers_from_database
            
            answers = get_all_answers_from_database(
                user_identifier=user_email,
                form_name=form_name,
                professional_id=professional_id,
                form_token=token
            )
            
            if not answers:
                return 0
            
            # Return highest question number answered
            return max(int(q_id) for q_id in answers.keys())
            
        except Exception as e:
            logger.error(f"Error getting last answered question for {form_name}: {e}")
            return 0