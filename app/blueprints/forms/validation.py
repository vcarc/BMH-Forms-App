"""
Form Validation Service - Validation logic for form operations.

This module handles all validation operations for form workflows including:
- Token validation and form instance access control
- Form completion readiness validation
- Professional self-answer prevention
- Progress tracking and navigation support

Single Responsibility: Validate tokens, forms, permissions, and completion readiness.

Design Notes:
- Token validation ensures users can only access valid, non-expired form instances
- Completion validation ensures all required questions are answered before submission
- Self-answer prevention blocks professionals from answering forms they sent
- Supports both patient forms and self-evaluations (patient_id can be None)
"""

# ============================================================================
# IMPORTS
# ============================================================================

from typing import Tuple, Optional, Dict, Any
import logging

# Local imports
from app.models import Patient, FormResult, UserResponse
from app.services.form_status_service import FormStatusService
from app.extensions import db

# ============================================================================
# LOGGING SETUP
# ============================================================================

logger = logging.getLogger(__name__)


# ============================================================================
# FORM VALIDATOR CLASS
# ============================================================================

class FormValidator:
    """
    Service class for form validation operations.
    
    This service handles all validation logic for form workflows, including
    token validation, form access control, completion readiness checks, and
    permission validation. It acts as a validation layer between routes and
    business logic services.
    
    Responsibilities:
    - Validate form tokens and retrieve form context
    - Check form completion readiness (all questions answered)
    - Prevent professional self-answer attempts
    - Support progress tracking for navigation
    
    Design Principles:
    - All validation methods return (success: bool, error_message: str, ...)
    - Context dictionaries are built consistently for downstream use
    - Supports both patient forms and self-evaluations
    """
    
    # ========================================================================
    # SECTION 1: TOKEN AND CONTEXT VALIDATION
    # ========================================================================
    
    @staticmethod
    def validate_token_and_get_context(token: str, professional_id: int, 
                                     form_name: str, allow_completed: bool = False) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Validate form token and retrieve all context needed for form operations.
        
        This is the primary validation method used throughout form workflows. It
        validates the token, checks form access permissions, and builds a context
        dictionary with all information needed for downstream operations (patient
        info, user email, form metadata, etc.).
        
        Args:
            token: Form instance token from request (URL parameter)
            professional_id: Professional ID from request (URL parameter)
            form_name: Name of the form being accessed (e.g., 'form1', 'form2')
            allow_completed: If True, allows access to completed forms (for completion
                           page). If False, allows both pending and completed forms
                           (for form access, handles browser back button).
            
        Returns:
            Tuple of (is_valid: bool, error_message: str, context: Dict or None)
            - is_valid: True if validation passed
            - error_message: Error message if validation failed, empty string if success
            - context: Dictionary with form context (patient_id, user_email, patient,
                      professional_id, token, form_name, _is_completed flag) or None
                      if validation failed
            
        Use Cases:
            - allow_completed=False: Used for form access (intro, question pages)
              and completion POST. Allows both pending and completed forms to handle
              browser back button gracefully.
            - allow_completed=True: Used for completion page GET. Only allows
              completed forms to prevent accessing completion page for pending forms.
              
        Note:
            Supports both patient forms (patient_id is not None) and self-evaluations
            (patient_id is None). For self-evaluations, patient object is None and
            user_email comes from professional's email.
        """
        try:
            if not token or not professional_id:
                return False, "Missing token or professional ID", None
            
            service = FormStatusService()
            if allow_completed:
                # Only allow completed forms (prevents accessing completion page for pending forms)
                is_valid, error_msg, form_data = service.validate_form_instance_access_for_completion(token)
            else:
                # Allow pending AND completed forms (handles browser back button gracefully)
                is_valid, error_msg, form_data = service.validate_form_instance_access(token)
            
            if not is_valid:
                return False, error_msg, None
            
            # Verify professional_id matches (prevents unauthorized access)
            if str(form_data['professional_id']) != str(professional_id):
                return False, "Invalid professional access", None
            
            # Verify form_name matches (prevents using wrong form token)
            if form_data['form_name'] != form_name:
                return False, "Form name mismatch", None
            
            # Handle patient forms vs self-evaluations (patient_id can be None)
            patient_id = form_data.get('patient_id')
            patient = None
            
            if patient_id is not None:
                patient = db.session.get(Patient, patient_id)
                if not patient:
                    return False, "Paciente não encontrado.", None
            
            context = {
                'patient_id': patient_id,  # None for self-evaluations
                'user_email': form_data['user_identifier'],
                'professional_id': form_data['professional_id'],
                'token': token,
                'form_name': form_name,
                'patient': patient  # None for self-evaluations
            }
            
            if '_is_completed' in form_data:
                context['_is_completed'] = form_data['_is_completed']
            
            return True, "", context
            
        except Exception as e:
            logger.error("Error validating token %s: %s", token[:8] if token else 'None', e, exc_info=True)
            return False, "Internal validation error", None
    
    # ========================================================================
    # SECTION 2: FORM COMPLETION VALIDATION
    # ========================================================================
    
    @staticmethod
    def validate_completion_ready(user_email: str, form_name: str, 
                                professional_id: int, token: str,
                                questions_module) -> Tuple[bool, str]:
        """
        Validate that form is ready for completion (all questions answered).
        
        This method checks that all required questions have been answered before
        allowing form submission. It validates against the session answers (source
        of truth during form completion) and ensures the answer count matches the
        total number of questions.
        
        Args:
            user_email: User email identifier (for logging/context)
            form_name: Name of the form being validated
            professional_id: Professional ID (for logging/context)
            token: Form token (for logging/context)
            questions_module: Form questions module containing QUESTIONS list
            
        Returns:
            Tuple of (is_ready: bool, error_message: str)
            - is_ready: True if all questions are answered and form is ready
            - error_message: Error message if validation failed, empty string if success
            
        Note:
            Session is the source of truth during form completion. Answers are
            stored in session as user progresses and only persisted to database
            when form is completed. This method validates session state, not
            database state.
        """
        try:
            from .session_service import FormSessionService
            from app.blueprints.forms.utils import validate_answers
            
            # Session is source of truth during form completion
            session_answers = FormSessionService.get_all_answers(form_name)
            # Convert string keys to integers for validation
            answers = {int(q_id): answer for q_id, answer in session_answers.items()}
            
            logger.debug("Validating completion readiness: form=%s, answer_count=%s", 
                        form_name, len(answers))
            
            total_questions = len(questions_module.QUESTIONS)
            is_valid, error_msg = validate_answers(answers, total_questions)
            
            if not is_valid:
                logger.warning("Form not ready for completion: form=%s, error=%s", 
                             form_name, error_msg)
                return False, error_msg
            
            logger.debug("Form ready for completion: form=%s, total_questions=%s", 
                        form_name, total_questions)
            return True, ""
            
        except Exception as e:
            logger.error("Error validating completion readiness for %s: %s", form_name, e, exc_info=True)
            return False, "Error checking form completion status"
    
    # ========================================================================
    # SECTION 3: PERMISSION CHECKS
    # ========================================================================
    
    @staticmethod
    def check_professional_self_answer(professional_id: int, session_user_id: Optional[int]) -> bool:
        """
        Check if a logged-in professional is trying to answer their own form.
        
        This method prevents professionals from answering forms they sent to
        themselves as patients. This is a business rule to ensure data integrity
        and prevent professionals from gaming the system.
        
        Args:
            professional_id: Professional ID who sent the form (from form token)
            session_user_id: Current logged-in user ID from Flask session (if any)
            
        Returns:
            bool: True if professional is trying to answer their own form,
                  False otherwise (including if user is not logged in)
                  
        Use Case:
            Called during form access validation to block self-answer attempts.
            Only applies to patient forms, not self-evaluations (self-evaluations
            are explicitly allowed for professionals to answer).
            
        Note:
            Returns False if session_user_id is None (user not logged in). This
            allows anonymous users to answer forms normally. Only blocks when
            a logged-in professional tries to answer their own form.
        """
        # If user is not logged in, no self-answer check needed
        if session_user_id is None:
            return False
        
        # Check if logged-in user ID matches professional who sent the form
        is_self_answer = str(session_user_id) == str(professional_id)
        
        if is_self_answer:
            logger.warning("Professional self-answer attempt blocked: professional_id=%s", professional_id)
        
        return is_self_answer
    
    # ========================================================================
    # SECTION 4: PROGRESS TRACKING
    # ========================================================================
    
    @staticmethod
    def get_last_answered_question(user_email: str, form_name: str, 
                                 professional_id: int, token: str) -> int:
        """
        Get the last answered question number from database for form navigation.
        
        This method retrieves the highest question number that has been answered
        from the database. Used as a fallback when session data is not available
        (e.g., expired session, new form instance) to determine where user left off.
        
        Args:
            user_email: User email identifier
            form_name: Name of the form to check progress for
            professional_id: Professional ID who sent the form
            token: Form token identifying the specific form instance
            
        Returns:
            int: Highest answered question number (1-indexed), or 0 if no
                 questions have been answered yet
                 
        Use Case:
            Used in intro page handling as a fallback when session doesn't have
            progress data. Helps resume functionality when session expires or
            user starts a new form instance.
            
        Note:
            This queries the database, not session. Session is preferred for
            performance, but database is used as fallback. Returns 0 (not None)
            to make numeric comparisons easier in calling code.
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
            
            latest_question = max(int(q_id) for q_id in answers.keys())
            logger.debug("Last answered question from database: form=%s, question=%s", 
                        form_name, latest_question)
            return latest_question
            
        except Exception as e:
            logger.error("Error getting last answered question for %s: %s", form_name, e, exc_info=True)
            return 0