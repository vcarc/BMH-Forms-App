"""
Form Services - Business logic for form operations.

This module contains the core business logic for handling form workflows including:
- Form introduction/landing pages
- Question display and navigation
- Answer saving and validation
- Form completion and scoring
- Session management integration
- Form access validation and redirection

Single Responsibility: Handle form workflows and business processes.

"""

# ============================================================================
# IMPORTS
# ============================================================================

from flask import request, session, url_for, redirect
from typing import Dict, Any, Optional, Tuple
import logging
from app.logging_config import UNEXPECTED_ERROR
import importlib

# Local imports
from app.extensions import db
from .session_service import FormSessionService
from .validation import FormValidator
from .responses import ResponseHelper
from .utils import get_all_answers_from_database
from app.services.form_status_service import FormStatusService

# ============================================================================
# LOGGING SETUP
# ============================================================================

# Standard logger for application flow and errors
logger = logging.getLogger(__name__)

# Business logger for important business events (form completions, etc.)
try:
    from app.logging_config import get_logger
    business_logger = get_logger('bmh.business')
except ImportError:
    # Fallback if logging_config not available
    business_logger = logging.getLogger('bmh.business')


# ============================================================================
# FORM SERVICE CLASS
# ============================================================================

class FormService:
    """
    Main service class for form business logic operations.
    
    This service orchestrates the complete form workflow from introduction
    through completion, handling all business rules and validation.
    
    Responsibilities:
    - Form access validation and routing
    - Question display and navigation
    - Answer persistence (session and database)
    - Form completion workflow
    - Session management coordination
    - Progress tracking and next form determination
    """
    
    # ========================================================================
    # SECTION 1: FORM COMPLETION STATUS CHECKS
    # ========================================================================
    
    @staticmethod
    def check_and_redirect_if_completed(token: str, form_name: str, prof_id: int) -> Optional[Any]:
        """
        Check if form is already completed and redirect to completion page if so.
        
        This method handles the browser back button scenario gracefully by
        detecting completed forms and showing the completion page instead of
        allowing users to re-enter the form.
        
        Args:
            token: Form token identifying the specific form instance
            form_name: Name of the form (e.g., 'form1', 'form2')
            prof_id: Professional ID who sent the form
            
        Returns:
            Flask redirect response if form is completed, None otherwise
            
        Note:
            This is a defensive check to prevent users from accessing
            completed forms via browser navigation.
        """
        from app.models import FormResult
        
        # Query database for form result by token
        form_result = FormResult.get_by_form_token(token)
        
        # If form exists and is marked as completed, redirect to completion page
        if form_result and form_result.submission_status == 'completed':
            # Completed form → show completion page (which handles next form logic)
            return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
        
        return None
    
    # ========================================================================
    # SECTION 2: FORM INTRODUCTION PAGE HANDLING
    # ========================================================================
    
    @staticmethod
    def handle_intro_request(form_name: str, questions_module: Any) -> Dict[str, Any]:
        """
        Handle form introduction/landing page request.
        
        This method orchestrates the complete intro page workflow:
        1. Validates URL parameters (token, professional ID)
        2. Checks for professional self-answer attempts
        3. Validates form token and retrieves context
        4. Manages form session (create or resume)
        5. Handles resume functionality (redirect to last answered question)
        6. Validates form access and redirects if needed
        7. Prepares template variables for rendering
        
        Args:
            form_name: Name of the form (e.g., 'form1', 'form2')
            questions_module: Module containing form questions and metadata
            
        Returns:
            Dictionary of template variables for rendering, or Flask Response
            object for errors/redirects
            
        Workflow:
            - New users: Creates session, shows intro page
            - Returning users: Resumes from last answered question
            - Completed forms: Redirects to completion page
            - Invalid access: Returns error response
        """
        try:
            from ...models import Patient
            from ...extensions import db
            from .utils import get_latest_answered_question
            
            logger.debug("Starting form intro request: form=%s", form_name)
            
            # --------------------------------------------------------------------
            # STEP 1: Extract and validate URL parameters
            # --------------------------------------------------------------------
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            # Basic parameter validation - both token and prof_id are required
            if not token or not prof_id:
                return ResponseHelper.validation_error("Link expirado ou inválido.")
            
            # --------------------------------------------------------------------
            # STEP 2: Check if form is already completed
            # --------------------------------------------------------------------
            # Handle browser back button - redirect to completion if already done
            completed_redirect = FormService.check_and_redirect_if_completed(token, form_name, prof_id)
            if completed_redirect:
                return completed_redirect
            
            # --------------------------------------------------------------------
            # STEP 3: Validate token and retrieve form context
            # --------------------------------------------------------------------
            # This validates the token, checks expiration, and retrieves patient info
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name
            )
            
            if not is_valid:
                logger.error("Token validation failed for intro: form=%s, error=%s", form_name, error_msg)
                return ResponseHelper.validation_error(error_msg)
            
            # --------------------------------------------------------------------
            # STEP 4: Check for professional self-answer attempt (only for patient forms, not self-evaluations)
            # --------------------------------------------------------------------
            # Allow self-evaluations (patient_id is NULL) but prevent professionals from answering forms they sent to themselves as patients
            user_id = session.get('user_id')
            patient_id = context.get('patient_id')
            if patient_id is not None:  # Only check for regular patient forms, not self-evaluations
                if FormValidator.check_professional_self_answer(int(prof_id), user_id):
                    return ResponseHelper.unauthorized_error(
                        "Você não pode responder formulários que você mesmo enviou."
                    )
            
            # Backup check: if validation marked form as completed, redirect
            if context.get('_is_completed'):
                return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
            
            # --------------------------------------------------------------------
            # STEP 5: Manage form session (create or resume)
            # --------------------------------------------------------------------
            # Check if user explicitly wants to see intro (via "voltar" button)
            show_intro = request.args.get('show_intro', 'false').lower() == 'true'
            
            # Get existing session or create new one
            session_data = FormSessionService.get_session(form_name)
            
            if not session_data:
                # No existing session - create new session (fresh start)
                success = FormSessionService.create_session(
                    token=token,
                    professional_id=int(prof_id),
                    form_name=form_name,
                    patient_id=context['patient_id'],
                    user_email=context['user_email']
                )
                
                if not success:
                    return ResponseHelper.internal_error("Erro ao criar sessão. Tente novamente.")
                
                session_data = FormSessionService.get_session(form_name)
                logger.debug("Created new session for intro: form=%s, patient_id=%s", form_name, context['patient_id'])
            else:
                # Existing session found - validate token
                if not FormSessionService.validate_session_token(form_name, token):
                    # Token mismatch: clear old session and create new one with current token
                    # This handles cases where user is starting a new form instance (e.g., redoing self-evaluation)
                    logger.debug("Token mismatch for %s - clearing old session and creating new one", form_name)
                    FormSessionService.clear_session(form_name)
                    
                    # Create new session with the current token
                    success = FormSessionService.create_session(
                        token=token,
                        professional_id=int(prof_id),
                        form_name=form_name,
                        patient_id=context['patient_id'],
                        user_email=context['user_email']
                    )
                    
                    if not success:
                        return ResponseHelper.internal_error("Erro ao criar sessão. Tente novamente.")
                    
                    session_data = FormSessionService.get_session(form_name)
                    logger.debug("Created new session after token mismatch: form=%s, patient_id=%s", form_name, context['patient_id'])
            
            # --------------------------------------------------------------------
            # STEP 6: Handle resume functionality (redirect to last answered question)
            # --------------------------------------------------------------------
            # If user hasn't explicitly requested intro page, check for existing progress
            # IMPORTANT: Only resume if form is actually pending (not completed)
            if not show_intro:
                # Verify form status is pending before resuming
                # Refresh form_result to ensure we have latest status (expire any cached queries)
                from app.models import FormResult
                db.session.expire_all()  # Expire all cached queries to get fresh data
                form_result = FormResult.get_by_form_token(token)
                patient_id = context.get('patient_id')
                is_self_evaluation = patient_id is None
                
                logger.debug("Intro resume check: form=%s, form_result=%s, status=%s, patient_id=%s",
                           form_name, form_result.id if form_result else 'None', form_result.submission_status if form_result else 'None', patient_id)
                
                if form_result and form_result.submission_status != 'pending':
                    # Form is not pending (completed/cancelled), don't resume
                    logger.debug("Form %s (form_result=%s) is not pending (status: %s), skipping resume", form_name, form_result.id, form_result.submission_status)
                elif form_result and form_result.submission_status == 'pending':
                    # Form is pending - check for progress to resume
                    # IMPORTANT: Only use session answers if the session token matches the current token
                    # This prevents using answers from a different form instance (same form_name, different token)
                    latest_question = 0
                    if FormSessionService.validate_session_token(form_name, token):
                        # Session token matches - safe to use session answers
                        latest_question = FormSessionService.get_latest_answered_question(form_name)
                        logger.debug("Session token validated, using session answers: form=%s, latest_question=%s", form_name, latest_question)
                    
                    # If session is empty or token doesn't match, check database (fallback for expired sessions or new form instance)
                    if latest_question == 0:
                        latest_question = get_latest_answered_question(
                            context['user_email'], 
                            form_name, 
                            int(prof_id), 
                            token
                        )
                        logger.debug("Session empty or token mismatch, checked database: form=%s, latest_question=%s", form_name, latest_question)
                    
                    # If user has progress, redirect to appropriate page
                    if latest_question > 0:
                        total_questions = len(questions_module.QUESTIONS)
                        
                        if latest_question >= total_questions:
                            # All questions answered - check if form is completed
                            # Refresh form_result to ensure we have latest status
                            db.session.expire_all()
                            form_result = FormResult.get_by_form_token(token)
                            
                            logger.debug("All questions answered: form=%s, form_result=%s, status=%s",
                                       form_name, form_result.id if form_result else 'None', form_result.submission_status if form_result else 'None')
                            
                            # Only redirect to completion page if form is already completed
                            # If form is still pending, redirect to last question so user can submit
                            if form_result and form_result.submission_status == 'completed':
                                # Form is completed - show completion page
                                logger.debug("Form is completed, redirecting to completion page: form=%s", form_name)
                                return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
                            else:
                                # Form is pending but all questions answered - redirect to last question to submit
                                logger.debug("Form is pending with all answers, redirecting to last question: form=%s, question=%s", form_name, total_questions)
                                return redirect(url_for(
                                    f'{form_name}.question', 
                                    question_number=total_questions, 
                                    token=token, 
                                    prof=prof_id
                                ))
                        else:
                            # Some questions answered - resume from last answered question
                            return redirect(url_for(
                                f'{form_name}.question', 
                                question_number=latest_question, 
                                token=token, 
                                prof=prof_id
                            ))
            
            # --------------------------------------------------------------------
            # STEP 7: Validate form access and redirect if needed
            # --------------------------------------------------------------------
            # Ensure user is accessing the correct form in the sequence
            # Skip this validation for self-evaluations (patient_id is None) to avoid conflicts
            # Self-evaluations should allow direct access to any pending form
            if not show_intro and context.get('patient_id') is not None:
                should_redirect, redirect_url, error_msg = FormService.validate_form_access_and_redirect(
                    context['patient_id'], int(prof_id), form_name, token
                )
                
                if should_redirect:
                    logger.debug("Redirecting from %s to correct form", form_name)
                    return redirect(redirect_url)
                elif error_msg:
                    logger.warning("Form validation error: form=%s, error=%s", form_name, error_msg)
            
            # --------------------------------------------------------------------
            # STEP 8: Prepare template variables for intro page
            # --------------------------------------------------------------------
            # Retrieve patient information
            # Get patient info (may be None for self-evaluations)
            patient = context.get('patient')
            
            # For self-evaluations, get professional name
            patient_name = ""
            if patient:
                patient_name = patient.name.split()[0] if patient.name else ""
            elif context.get('patient_id') is None:
                # Self-evaluation - use professional's name
                from app.models import User
                professional = db.session.get(User, int(prof_id))
                if professional and professional.full_name:
                    patient_name = professional.full_name.split()[0]
            
            # Get existing answers from database (for display purposes)
            existing_answers = get_all_answers_from_database(
                context['user_email'], 
                form_name, 
                int(prof_id), 
                token
            )
            
            # Build template variables dictionary
            template_vars = {
                'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                'description': getattr(questions_module, 'INTRODUCTION_TEXT', ''),
                'form_name': form_name,
                'questions': questions_module.QUESTIONS,
                'total_questions': len(questions_module.QUESTIONS),
                'existing_answers': existing_answers,
                'patient_name': patient_name,
                'token': token,
                'professional_id': prof_id,
            }
            
            # Add optional styling attributes if present in questions module
            optional_attrs = [
                'PRIMARY_COLOR', 'HOVER_COLOR', 'FOCUS_COLOR', 
                'COMPLETION_TIME', 'SCALE_LEFT', 'SCALE_RIGHT', 'CATEGORIES'
            ]
            for attr in optional_attrs:
                if hasattr(questions_module, attr):
                    template_vars[attr.lower()] = getattr(questions_module, attr)
            
            logger.debug("Intro page ready: form=%s, patient_id=%s", form_name, context['patient_id'])
            return template_vars
        
        except Exception as e:
            logger.error("Error in intro processing: form=%s, error=%s", form_name, str(e), exc_info=True)
            return ResponseHelper.internal_error("Erro interno. Tente novamente mais tarde.")
    
    # ========================================================================
    # SECTION 3: QUESTION PAGE HANDLING
    # ========================================================================
    
    @staticmethod
    def handle_question_request(form_name: str, question_number: int, questions_module: Any) -> Dict[str, Any]:
        """
        Handle question page request - displays a specific question.
        
        This method orchestrates the question display workflow:
        1. Validates URL parameters and question number
        2. Checks for professional self-answer attempts
        3. Validates form token and retrieves context
        4. Manages form session (create or validate)
        5. Retrieves current answer from session
        6. Prepares template variables for question display
        
        Args:
            form_name: Name of the form (e.g., 'form1', 'form2')
            question_number: The question number to display (1-indexed)
            questions_module: Module containing form questions and metadata
            
        Returns:
            Dictionary of template variables for rendering, or Flask Response
            object for errors/redirects
            
        Note:
            Answers are stored in session during form completion and only
            persisted to database when form is completed.
        """
        logger.debug("Starting question request: form=%s, question=%s", form_name, question_number)
        
        try:
            # --------------------------------------------------------------------
            # STEP 1: Extract and validate URL parameters
            # --------------------------------------------------------------------
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            # Basic parameter validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Link expirado ou inválido.")
            
            # --------------------------------------------------------------------
            # STEP 2: Validate question number
            # --------------------------------------------------------------------
            total_questions = len(questions_module.QUESTIONS)
            if question_number < 1 or question_number > total_questions:
                return ResponseHelper.validation_error("Número de pergunta inválido.")
            
            # --------------------------------------------------------------------
            # STEP 3: Check if form is already completed
            # --------------------------------------------------------------------
            completed_redirect = FormService.check_and_redirect_if_completed(token, form_name, prof_id)
            if completed_redirect:
                return completed_redirect
            
            # --------------------------------------------------------------------
            # STEP 4: Validate token and retrieve form context
            # --------------------------------------------------------------------
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name
            )
            
            if not is_valid:
                logger.error("Token validation failed for question: form=%s, question=%s, error=%s", 
                           form_name, question_number, error_msg)
                return ResponseHelper.validation_error(error_msg)
            
            # --------------------------------------------------------------------
            # STEP 6: Check for professional self-answer attempt (only for patient forms, not self-evaluations)
            # --------------------------------------------------------------------
            # Allow self-evaluations (patient_id is NULL) but prevent professionals from answering forms they sent to themselves as patients
            user_id = session.get('user_id')
            patient_id = context.get('patient_id')
            if patient_id is not None:  # Only check for regular patient forms, not self-evaluations
                if FormValidator.check_professional_self_answer(int(prof_id), user_id):
                    return ResponseHelper.unauthorized_error(
                        "Você não pode responder formulários que você mesmo enviou."
                    )
            
            # Backup check: if validation marked form as completed, redirect
            if context.get('_is_completed'):
                return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
            
            # --------------------------------------------------------------------
            # STEP 7: Manage form session (create or validate)
            # --------------------------------------------------------------------
            session_data = FormSessionService.get_session(form_name)
            
            if not session_data:
                # No session exists - create new session
                success = FormSessionService.create_session(
                    token=token,
                    professional_id=int(prof_id),
                    form_name=form_name,
                    patient_id=context['patient_id'],
                    user_email=context['user_email']
                )
                
                if not success:
                    return ResponseHelper.internal_error("Erro ao criar sessão. Tente novamente.")
                
                session_data = FormSessionService.get_session(form_name)
                logger.debug("Created new session for question: form=%s, question=%s", form_name, question_number)
            else:
                # Session exists - validate token matches
                if not FormSessionService.validate_session_token(form_name, token):
                    FormSessionService.clear_session(form_name)
                    return ResponseHelper.validation_error("Sessão expirada. Por favor, acesse o link novamente.")
            
            # --------------------------------------------------------------------
            # STEP 7: Retrieve current answer from session
            # --------------------------------------------------------------------
            # Get all answers from session (faster than database lookup)
            all_session_answers = FormSessionService.get_all_answers(form_name)
            current_answer = all_session_answers.get(str(question_number))
            
            # --------------------------------------------------------------------
            # STEP 8: Prepare template variables for question page
            # --------------------------------------------------------------------
            # Get question data from questions module
            question_data = questions_module.QUESTIONS[question_number - 1]
            
            # Get patient name (handle self-evaluations where patient is None)
            patient = context.get('patient')
            patient_name = ""
            if patient:
                patient_name = patient.name.split()[0] if patient.name else ""
            elif context.get('patient_id') is None:
                # Self-evaluation - use professional's name
                from app.models import User
                professional = db.session.get(User, int(prof_id))
                if professional and professional.full_name:
                    patient_name = professional.full_name.split()[0]
            
            # Build template variables dictionary
            template_vars = {
                'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                'patient_name': patient_name,
                'form_name': form_name,
                'token': token,
                'professional_id': prof_id,
                'question_number': question_number,
                'total_questions': total_questions,
                'question_data': question_data,
                'current_answer': current_answer,
                'progress_percent': (question_number / total_questions) * 100,
                # Template variable aliases for compatibility
                'question': question_data,
                'answered_questions': set(int(q_id) for q_id in all_session_answers.keys()),
                # Navigation variables for voltar/próximo buttons
                'prev_question': question_number - 1 if question_number > 1 else None,
                'next_question': question_number + 1 if question_number < total_questions else None,
                # URL for "voltar" button - goes to intro if on question 1
                'prev_url': (
                    url_for(f'{form_name}.question', question_number=question_number-1, token=token, prof=prof_id) 
                    if question_number > 1 
                    else url_for(f'{form_name}.intro', token=token, prof=prof_id, show_intro='true')
                )
            }
            
            # Add optional styling attributes if present in questions module
            optional_attrs = [
                'PRIMARY_COLOR', 'HOVER_COLOR', 'FOCUS_COLOR', 
                'SCALE_LEFT', 'SCALE_RIGHT', 'CATEGORIES', 'COMPLETION_TIME'
            ]
            for attr in optional_attrs:
                if hasattr(questions_module, attr):
                    template_vars[attr.lower()] = getattr(questions_module, attr)
            
            logger.debug("Question page ready: form=%s, question=%s", form_name, question_number)
            return template_vars
        
        except Exception as e:
            logger.error("Error in question processing: form=%s, question=%s, error=%s", 
                        form_name, question_number, str(e), exc_info=True)
            return ResponseHelper.internal_error("Erro interno. Tente novamente mais tarde.")
    
    # ========================================================================
    # SECTION 4: ANSWER SAVING HANDLING
    # ========================================================================
    
    @staticmethod
    def handle_save_answer_request(form_name: str) -> Any:
        """
        Handle save answer request - stores answer in session.
        
        This method handles AJAX requests to save individual answers.
        Answers are stored in session during form completion and only
        persisted to database when the entire form is completed.
        
        Workflow:
        1. Validates request is JSON
        2. Extracts and validates answer data
        3. Validates session exists (or creates if needed)
        4. Stores answer in session
        5. Returns success response
        
        Args:
            form_name: Name of the form (e.g., 'form1', 'form2')
            
        Returns:
            Flask JSON response with success status
            
        Note:
            This is called via AJAX as user navigates through questions.
            Database persistence happens only on form completion.
        """
        try:
            logger.debug("Starting answer save: form=%s", form_name)
            
            # --------------------------------------------------------------------
            # STEP 1: Extract and validate request parameters
            # --------------------------------------------------------------------
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            # Validate request is JSON
            if not request.is_json:
                return ResponseHelper.validation_error("Requisição inválida")
            
            # Extract answer data from JSON body
            data = request.get_json()
            question_id = data.get('question_id')
            answer = data.get('answer')
            
            # --------------------------------------------------------------------
            # STEP 2: Validate required parameters
            # --------------------------------------------------------------------
            if not token or not prof_id:
                return ResponseHelper.validation_error("Missing token or professional ID")
            
            if question_id is None or answer is None:
                return ResponseHelper.validation_error("Por favor, responda para continuar")
            
            # --------------------------------------------------------------------
            # STEP 3: Get or create session
            # --------------------------------------------------------------------
            # Session should exist from previous requests, but handle edge case
            session_data = FormSessionService.get_session(form_name)
            
            if not session_data:
                # Session doesn't exist - validate token and create session
                is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                    token, int(prof_id), form_name
                )
                
                if not is_valid:
                    return ResponseHelper.validation_error(error_msg)
                
                # Create new session
                success = FormSessionService.create_session(
                    token=token,
                    professional_id=int(prof_id),
                    form_name=form_name,
                    patient_id=context['patient_id'],
                    user_email=context['user_email']
                )
                
                if not success:
                    return ResponseHelper.internal_error("Erro ao criar sessão")
                
                session_data = FormSessionService.get_session(form_name)
            
            # --------------------------------------------------------------------
            # STEP 4: Validate session token
            # --------------------------------------------------------------------
            if not FormSessionService.validate_session_token(form_name, token):
                FormSessionService.clear_session(form_name)
                return ResponseHelper.validation_error("Sessão expirada")
            
            # --------------------------------------------------------------------
            # STEP 5: Store answer in session
            # --------------------------------------------------------------------
            # Answers are stored in session only - database save happens on completion
            session_success = FormSessionService.store_answer(form_name, int(question_id), int(answer))
            
            if not session_success:
                logger.error("Failed to store answer in session: form=%s, question_id=%s", form_name, question_id)
                return ResponseHelper.internal_error("Erro ao salvar resposta")
            
            logger.debug("Answer stored in session: form=%s, question_id=%s", form_name, question_id)
            
            # --------------------------------------------------------------------
            # STEP 6: Return success response
            # --------------------------------------------------------------------
            return ResponseHelper.success_response({'success': True})
            
        except Exception as e:
            logger.error("Error saving answer: form=%s, error=%s", form_name, str(e), exc_info=True)
            return ResponseHelper.internal_error("Erro ao salvar resposta")
    
    # ========================================================================
    # SECTION 5: FORM COMPLETION HANDLING
    # ========================================================================
    
    @staticmethod
    def handle_complete_form_request(form_name: str, questions_module: Any) -> Any:
        """
        Handle form completion request - validates, saves to DB, and processes results.
        
        This method orchestrates the complete form completion workflow:
        1. Validates URL parameters and token
        2. Checks for professional self-answer attempts
        3. Validates form is ready for completion (all questions answered)
        4. Saves all answers from session to database
        5. Verifies database persistence
        6. Calculates scores from database (source of truth)
        7. Marks form as completed
        8. Clears session
        9. Returns redirect URL to completion page
        
        Args:
            form_name: Name of the form (e.g., 'form1', 'form2')
            questions_module: Module containing form questions and metadata
            
        Returns:
            Flask JSON response with redirect URL, or error response
            
        Workflow:
            Session → Database → Validation → Scoring → Completion
        """
        try:
            logger.debug("Starting form completion: form=%s", form_name)
            
            # --------------------------------------------------------------------
            # STEP 1: Extract and validate URL parameters
            # --------------------------------------------------------------------
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            # Basic parameter validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Link expirado ou inválido")
            
            # --------------------------------------------------------------------
            # STEP 2: Validate token and retrieve form context
            # --------------------------------------------------------------------
            # For completion POST request, we need to allow PENDING forms (to complete them)
            # validate_form_instance_access allows both pending and completed forms
            # This also handles browser back button (completed forms are allowed too)
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name, allow_completed=False
            )
            
            if not is_valid:
                logger.error("Token validation failed for completion: form=%s, error=%s", form_name, error_msg)
                return ResponseHelper.validation_error(error_msg)
            
            # --------------------------------------------------------------------
            # STEP 3: Check for professional self-answer attempt (only for patient forms, not self-evaluations)
            # --------------------------------------------------------------------
            # Allow self-evaluations (patient_id is NULL) but prevent professionals from answering forms they sent to themselves as patients
            user_id = session.get('user_id')
            patient_id = context.get('patient_id')
            if patient_id is not None:  # Only check for regular patient forms, not self-evaluations
                if FormValidator.check_professional_self_answer(int(prof_id), user_id):
                    return ResponseHelper.unauthorized_error(
                        "Você não pode responder formulários que você mesmo enviou."
                    )
            
            # If form is already completed, redirect to completion page
            if context.get('_is_completed'):
                return ResponseHelper.success_response({
                    'success': True,
                    'redirect_url': url_for(f'{form_name}.show_completion', token=token, prof=prof_id)
                })
            
            # --------------------------------------------------------------------
            # STEP 4: Validate session exists
            # --------------------------------------------------------------------
            # Session should exist with all answers
            session_data = FormSessionService.get_session(form_name)
            if not session_data:
                return ResponseHelper.internal_error("Sessão não encontrada. Por favor, reinicie o formulário.")
            
            # Validate session token matches
            if not FormSessionService.validate_session_token(form_name, token):
                FormSessionService.clear_session(form_name)
                return ResponseHelper.validation_error("Sessão expirada. Por favor, acesse o link novamente.")
            
            # --------------------------------------------------------------------
            # STEP 5: Validate form is ready for completion
            # --------------------------------------------------------------------
            # Check that all required questions are answered
            is_ready, error_msg = FormValidator.validate_completion_ready(
                user_email=context['user_email'],
                form_name=form_name,
                professional_id=int(prof_id),
                token=token,
                questions_module=questions_module
            )
            
            if not is_ready:
                logger.warning("Form not ready for completion: form=%s, error=%s", form_name, error_msg)
                return ResponseHelper.validation_error(error_msg)
            
            # --------------------------------------------------------------------
            # STEP 6: Process form completion
            # --------------------------------------------------------------------
            try:
                # Complete form: save to DB, validate, calculate scores, mark complete
                success, redirect_url, error = FormService._complete_form_with_validation(
                    form_name=form_name,
                    context=context,
                    token=token,
                    prof_id=int(prof_id)
                )
                
                if not success:
                    logger.error("Form completion failed: form=%s, error=%s", form_name, error)
                    return ResponseHelper.internal_error(error)
                
                # Clear session after successful completion
                FormSessionService.clear_session(form_name)
                
                # Log business event: form completed
                business_logger.info("Form completed: form=%s, patient_id=%s, professional_id=%s", 
                                    form_name, context['patient_id'], prof_id)
                
                return ResponseHelper.success_response(redirect_url=redirect_url)
                
            except Exception as e:
                logger.error("Error during form processing: form=%s, error=%s", form_name, str(e), exc_info=True)
                return ResponseHelper.internal_error("Erro ao processar formulário")
        
        except Exception as e:
            logger.error("Unexpected error in form completion: form=%s, error=%s", form_name, str(e), exc_info=True)
            return ResponseHelper.internal_error("Erro inesperado")
    
    @staticmethod
    def _complete_form_with_validation(form_name: str, context: Dict[str, Any], 
                                      token: str, prof_id: int) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Complete form with database validation (single responsibility method).
        
        This method implements the core completion workflow with database
        as the source of truth:
        1. Save answers from session to database
        2. Verify all answers are in database
        3. Calculate scores from database (not session)
        4. Mark form as completed
        
        Args:
            form_name: Name of the form (e.g., 'form1', 'form2')
            context: Form context dictionary with patient info
            token: Form token identifying the specific form instance
            prof_id: Professional ID who sent the form
            
        Returns:
            Tuple of (success: bool, redirect_url: str, error: str)
            - success: True if completion succeeded
            - redirect_url: URL to redirect to (or None if error)
            - error: Error message (or None if success)
            
        Design Principle:
            Database is the source of truth - all validation and scoring
            uses database data, not session data.
        """
        from app.blueprints.forms.utils import (
            save_form_result, 
            save_answer_to_database,
            get_all_answers_from_database
        )
        
        try:
            # --------------------------------------------------------------------
            # STEP 1: Get answers from session
            # --------------------------------------------------------------------
            session_answers = FormSessionService.get_all_answers(form_name)
            expected_count = len(session_answers)
            
            logger.debug("Completing form: form=%s, answer_count=%s", form_name, expected_count)
            
            # --------------------------------------------------------------------
            # STEP 2: Save all answers to database
            # --------------------------------------------------------------------
            save_success = FormService._save_answers_to_database(
                session_answers=session_answers,
                user_identifier=context['user_email'],
                form_name=form_name,
                professional_id=prof_id,
                form_token=token
            )
            
            if not save_success:
                return False, None, "Erro ao salvar respostas"
            
            # --------------------------------------------------------------------
            # STEP 3: Verify database has all answers (DATABASE AS SOURCE OF TRUTH)
            # --------------------------------------------------------------------
            # Re-read from database to ensure persistence
            db_answers = get_all_answers_from_database(
                user_identifier=context['user_email'],
                form_name=form_name,
                professional_id=prof_id,
                form_token=token
            )
            
            # Validate answer count matches expected
            if len(db_answers) != expected_count:
                logger.error("Database validation failed: form=%s, expected=%s, got=%s", 
                           form_name, expected_count, len(db_answers))
                return False, None, f"Validação falhou: esperado {expected_count} respostas, encontrado {len(db_answers)}"
            
            # --------------------------------------------------------------------
            # STEP 4: Calculate scores from DATABASE data (not session!)
            # --------------------------------------------------------------------
            # Import scoring module dynamically based on form name
            scoring_module = importlib.import_module(f'app.blueprints.forms.{form_name}.scoring')
            result_data = scoring_module.process_responses(db_answers)
            
            # --------------------------------------------------------------------
            # STEP 5: Mark form as completed (with validation)
            # --------------------------------------------------------------------
            save_success, result_id, save_error = save_form_result(
                user_identifier=context['user_email'],
                form_name=form_name,
                professional_id=prof_id,
                result_data=result_data,
                form_token=token
            )
            
            if not save_success:
                if save_error == UNEXPECTED_ERROR:
                    return False, None, "Não foi possível concluir o formulário. Tente novamente."
                return False, None, f"Erro ao finalizar formulário: {save_error}"
            
            logger.debug("Form marked as completed: form=%s, result_id=%s", form_name, result_id)
            
            # --------------------------------------------------------------------
            # STEP 6: Generate redirect URL
            # --------------------------------------------------------------------
            redirect_url = url_for(f'{form_name}.show_completion', token=token, prof=prof_id)
            return True, redirect_url, None
            
        except Exception as e:
            logger.error("Exception during form completion: form=%s, error=%s", form_name, str(e), exc_info=True)
            return False, None, "Não foi possível concluir o formulário. Tente novamente."
    
    @staticmethod
    def _save_answers_to_database(session_answers: Dict[str, int], user_identifier: str, 
                                  form_name: str, professional_id: int, form_token: str) -> bool:
        """
        Save all answers from session to database (single responsibility method).
        
        This method iterates through all session answers and persists them
        to the database. It ensures all answers are saved before proceeding
        with form completion.
        
        Args:
            session_answers: Dictionary mapping question_id (str) to answer (int)
            user_identifier: User email identifier
            form_name: Name of the form (e.g., 'form1', 'form2')
            professional_id: Professional ID who sent the form
            form_token: Form token identifying the specific form instance
            
        Returns:
            bool: True if all answers saved successfully, False otherwise
            
        Note:
            This method fails fast - if any answer fails to save, it returns
            False immediately without attempting to save remaining answers.
        """
        from app.blueprints.forms.utils import save_answer_to_database
        
        logger.debug("Saving answers to database: form=%s, count=%s", form_name, len(session_answers))
        
        # Iterate through all session answers and save to database
        for question_id, answer in session_answers.items():
            db_success = save_answer_to_database(
                user_identifier=user_identifier,
                form_name=form_name,
                question_id=int(question_id),
                answer=int(answer),
                professional_id=professional_id,
                form_token=form_token
            )
            
            # Fail fast if any answer fails to save
            if not db_success:
                logger.error("Failed to save answer to database: form=%s, question_id=%s", form_name, question_id)
                return False
        
        logger.debug("All answers saved successfully: form=%s, count=%s", form_name, len(session_answers))
        return True
    
    # ========================================================================
    # SECTION 6: COMPLETION PAGE HANDLING
    # ========================================================================
    
    @staticmethod
    def handle_completion_page_request(form_name: str, questions_module: Any) -> Dict[str, Any]:
        """
        Handle completion page request - shows progress and next form info.
        
        This method orchestrates the completion page display:
        1. Validates URL parameters and token
        2. Calculates session-aware progress (completed/total forms)
        3. Determines next form in sequence
        4. Creates session for next form if available
        5. Prepares template variables for completion page
        
        Args:
            form_name: Name of the form (e.g., 'form1', 'form2')
            questions_module: Module containing form questions and metadata
            
        Returns:
            Dictionary of template variables for rendering, or Flask Response
            object for errors
            
        Note:
            Progress calculation is session-aware, meaning it considers
            the current batch of forms sent to the patient.
        """
        try:
            from app.services.form_status_service import FormStatusService
            from app.models import FormResult
            from ...extensions import db
            
            logger.debug("Starting completion page request: form=%s", form_name)
            
            # --------------------------------------------------------------------
            # STEP 1: Extract and validate URL parameters
            # --------------------------------------------------------------------
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            # Basic parameter validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Link expirado ou inválido")
            
            # --------------------------------------------------------------------
            # STEP 2: Validate token and retrieve form context
            # --------------------------------------------------------------------
            # Allow completed forms for completion page access
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name, allow_completed=True
            )
            
            if not is_valid:
                logger.error("Token validation failed for completion page: form=%s, error=%s", form_name, error_msg)
                return ResponseHelper.validation_error(error_msg)
            
            # --------------------------------------------------------------------
            # STEP 3: Get context for progress calculation
            # --------------------------------------------------------------------
            patient_id = context.get('patient_id')
            
            # --------------------------------------------------------------------
            # STEP 5: Calculate session-aware progress
            # --------------------------------------------------------------------
            # Use FormStatusService to get progress (includes current batch + pending forms)
            service = FormStatusService()
            patient = context.get('patient')
            
            # Get session progress (includes current batch + any pending forms)
            # Use separate methods for patient flow and self-evaluation
            if patient_id is None:
                # Self-evaluation: use separate method
                progress_data = service.get_professional_session_progress(int(prof_id), token)
            else:
                # Regular patient form: use original patient method (unchanged)
                progress_data = service.get_session_progress(patient.id, token)
            
            current_form_number = progress_data['completed']
            total_forms = progress_data['total']
            progress_text = f"{current_form_number}/{total_forms}"
            progress_percent = (current_form_number / total_forms * 100) if total_forms > 0 else 100
            
            # Calculate circle progress for visualization (SVG circle)
            circle_circumference = 166
            stroke_dashoffset = (
                circle_circumference - (circle_circumference * (current_form_number / total_forms)) 
                if total_forms > 0 else 0
            )
            
            # --------------------------------------------------------------------
            # STEP 6: Determine next form and create session
            # --------------------------------------------------------------------
            # Use separate methods for patient flow and self-evaluation
            if patient_id is None:
                # Self-evaluation: use separate method
                next_form = service.get_next_professional_form(int(prof_id), form_name)
            else:
                # Regular patient form: use original patient method (unchanged)
                next_form = service.get_next_form(patient.id, form_name)
            
            next_form_url = None
            next_form_name = None
            
            if next_form:
                try:
                    # Get the pending form result for the next form
                    # Use FormStatusService shared query helper to avoid duplication
                    # For patient forms, use patient.id; for self-evaluations, use None
                    next_patient_id = patient.id if patient_id is not None and patient else None
                    next_form_result = FormStatusService.query_pending_forms_for_next(
                        professional_id=prof_id,
                        form_name=next_form,
                        patient_id=next_patient_id,  # patient.id for patient forms, None for self-evaluations
                        order_by_created_desc=True
                    )
                    
                    if next_form_result:
                        # Create session for next form using session service
                        from .session_service import FormSessionService
                        next_session_created = FormSessionService.create_session(
                            token=next_form_result.form_token,
                            professional_id=int(prof_id),
                            form_name=next_form,
                            patient_id=patient_id,  # Can be None for self-evaluations
                            user_email=context['user_email']
                        )
                        
                        if next_session_created:
                            # Create proper URL with correct token
                            next_form_url = url_for(
                                f'{next_form}.intro', 
                                token=next_form_result.form_token, 
                                prof=prof_id
                            )
                            
                            logger.debug("Created session for next form: form=%s, next_form=%s", form_name, next_form)
                        else:
                            logger.warning("Failed to create session for next form: form=%s, next_form=%s", form_name, next_form)
                    else:
                        logger.warning("No pending form found: form=%s, next_form=%s", form_name, next_form)
                
                except Exception as e:
                    logger.error("Error setting up next form: form=%s, next_form=%s, error=%s", 
                               form_name, next_form, str(e))
                
                # Set form display name for UI
                next_form_name = {
                    'form1': 'Escala de Estágios de Mudança',
                    'form2': 'Roda da Saúde',
                    'form3': 'Rastreamento Metabólico',
                    'form4': 'DASS-21'
                }.get(next_form, next_form.capitalize() if next_form else None)
            
            # --------------------------------------------------------------------
            # STEP 7: Prepare template variables
            # --------------------------------------------------------------------
            # Get patient name (handle self-evaluations where patient is None)
            patient = context.get('patient')
            patient_id = context.get('patient_id')
            patient_name = ""
            if patient:
                patient_name = patient.name.split()[0] if patient.name else ""
            elif patient_id is None:
                # Self-evaluation - use professional's name
                from app.models import User
                professional = db.session.get(User, int(prof_id))
                if professional and professional.full_name:
                    patient_name = professional.full_name.split()[0]
            
            # Determine if this is a self-evaluation
            is_self_evaluation = patient_id is None
            
            template_vars = {
                'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                'patient_name': patient_name,
                'form_name': form_name,  # Required for meta tags
                'token': token,  # Required for meta tags and FormSPA.js
                'professional_id': prof_id,  # Required for meta tags
                'next_form': next_form,
                'next_form_url': next_form_url,
                'next_form_name': next_form_name,
                'progress_text': progress_text,
                'progress_percent': progress_percent,
                'stroke_dashoffset': stroke_dashoffset,
                'total_forms': total_forms,
                'current_form_number': current_form_number,
                'is_self_evaluation': is_self_evaluation
            }
            
            # Add optional styling attributes if present in questions module
            optional_attrs = ['PRIMARY_COLOR', 'HOVER_COLOR', 'FOCUS_COLOR']
            for attr in optional_attrs:
                if hasattr(questions_module, attr):
                    template_vars[attr.lower()] = getattr(questions_module, attr)
            
            logger.debug("Completion page ready: form=%s, progress=%s", form_name, progress_text)
            return template_vars
        
        except Exception as e:
            logger.error("Error in completion page: form=%s, error=%s", form_name, str(e), exc_info=True)
            return ResponseHelper.internal_error("Erro ao exibir página")
    
    # ========================================================================
    # SECTION 7: FORM ACCESS VALIDATION AND ROUTING
    # ========================================================================
    
    @staticmethod
    def get_session_aware_active_form(patient_id: int, professional_id: int) -> Optional[str]:
        """
        Get the active form considering both session state and form sequence.
        
        This method combines session service and form status service logic
        to determine which form the patient should be working on. It considers:
        - Active sessions (user was working on a form)
        - Form sequence order (form1 → form2 → form3 → form4)
        - Pending forms available
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            str: The form name the patient should be working on, or None
                 if no pending forms exist
            
        Priority Logic:
            1. Forms with active sessions and answers (user was working)
            2. Forms with active sessions but no answers (user started)
            3. Next form in sequence (form1 → form2 → form3 → form4)
        """
        try:
            from app.services.form_status_service import FormStatusService
            
            # --------------------------------------------------------------------
            # STEP 1: Get pending forms for patient
            # --------------------------------------------------------------------
            # Get form status service for form lifecycle logic
            form_service = FormStatusService()
            forms = form_service.get_patient_forms(patient_id)
            pending_forms = forms['pending']
            
            # --------------------------------------------------------------------
            # STEP 2: Handle edge cases (no forms or single form)
            # --------------------------------------------------------------------
            # No pending forms - nothing to return
            if not pending_forms:
                return None
            
            # If only one pending form, return it (no choice needed)
            if len(pending_forms) == 1:
                return pending_forms[0]['form_name']
            
            # --------------------------------------------------------------------
            # STEP 3: Check for active sessions first (user was working on a form)
            # --------------------------------------------------------------------
            # Priority: Forms with active sessions take precedence over sequence
            active_session_form = FormService._find_form_with_active_session(pending_forms)
            if active_session_form:
                logger.debug("Found active session: patient_id=%s, form=%s", patient_id, active_session_form)
                return active_session_form
            
            # --------------------------------------------------------------------
            # STEP 4: Fallback to form sequence logic
            # --------------------------------------------------------------------
            # If no active session, use form sequence logic (form1 → form2 → form3 → form4)
            return form_service.get_current_active_form(patient_id, professional_id)
            
        except Exception as e:
            logger.error("Error getting session-aware active form: patient_id=%s, error=%s", patient_id, str(e), exc_info=True)
            return None
    
    @staticmethod
    def _find_form_with_active_session(pending_forms: list) -> Optional[str]:
        """
        Find which form has an active session (user was working on it).
        
        This method prioritizes forms with answers and considers form sequence.
        It only considers sessions for forms that are actually pending (not completed).
        
        Args:
            pending_forms: List of pending form dictionaries with form info
            
        Returns:
            Form name with active session, or None if none found
            
        Priority Logic:
            1. Forms with session AND answers (user was actively working)
            2. Forms with session but no answers (user started but didn't answer)
            3. Within each category, prefer forms later in sequence
            
        Note:
            This method validates that forms with sessions are actually pending,
            clearing sessions for completed forms to prevent stale state.
        """
        try:
            from app.services.form_status_service import FormStatusService
            
            # --------------------------------------------------------------------
            # STEP 1: Initialize tracking variables
            # --------------------------------------------------------------------
            # Form sequence order for prioritization
            form_order = ['form1', 'form2', 'form3', 'form4']
            forms_with_answers = []
            forms_with_session_only = []
            
            # Get form status service to check completion status
            form_service = FormStatusService()
            
            # --------------------------------------------------------------------
            # STEP 2: Categorize forms by session state (only for pending forms)
            # --------------------------------------------------------------------
            # First pass: categorize forms by session state (only for pending forms)
            for form_info in pending_forms:
                form_name = form_info['form_name']
                session_data = FormSessionService.get_session(form_name)
                
                if session_data:
                    # --------------------------------------------------------------------
                    # STEP 2a: Validate form is actually pending (not completed)
                    # --------------------------------------------------------------------
                    # Double-check that this form is actually pending (not completed)
                    # This prevents issues with lingering sessions from completed forms
                    try:
                        # Get the patient_id from the session
                        patient_id = session_data.get('patient_id')
                        if patient_id:
                            # Check if this form is actually pending
                            forms = form_service.get_patient_forms(patient_id)
                            pending_form_names = [f['form_name'] for f in forms['pending']]
                            
                            # If form is not pending, clear stale session
                            if form_name not in pending_form_names:
                                logger.warning("Form has session but is not pending - clearing: form=%s", form_name)
                                FormSessionService.clear_session(form_name)
                                continue
                    except Exception as e:
                        logger.error("Error checking form status: form=%s, error=%s", form_name, str(e))
                        # If we can't check, assume it's valid and continue
                    
                    # --------------------------------------------------------------------
                    # STEP 2b: Categorize by session state (answers vs no answers)
                    # --------------------------------------------------------------------
                    # Categorize by session state
                    if session_data.get('answers'):
                        # Form has answers - user was actively working on it
                        forms_with_answers.append(form_name)
                    else:
                        # Form has session but no answers - user started but didn't answer
                        forms_with_session_only.append(form_name)
            
            # --------------------------------------------------------------------
            # STEP 3: Priority 1 - Return form with answers (user was actively working)
            # --------------------------------------------------------------------
            # Priority 1: Return the form with answers (user was actively working)
            if forms_with_answers:
                # If multiple forms have answers, return the one that comes later in sequence
                for form_name in form_order:
                    if form_name in forms_with_answers:
                        logger.debug("Returning form with answers: form=%s", form_name)
                        return form_name
            
            # --------------------------------------------------------------------
            # STEP 4: Priority 2 - Return form with session but no answers
            # --------------------------------------------------------------------
            # Priority 2: Return the form with session but no answers
            if forms_with_session_only:
                # If multiple forms have sessions, return the one that comes later in sequence
                for form_name in form_order:
                    if form_name in forms_with_session_only:
                        logger.debug("Returning form with session only: form=%s", form_name)
                        return form_name
            
            # --------------------------------------------------------------------
            # STEP 5: No active session found
            # --------------------------------------------------------------------
            return None
            
        except Exception as e:
            logger.error("Error checking session for forms: error=%s", str(e), exc_info=True)
            return None
    
    @staticmethod
    def validate_form_access_and_redirect(patient_id: int, professional_id: int, 
                                         current_form_name: str, token: str) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Validate if user should be accessing the current form and redirect if needed.
        
        This method ensures users are accessing the correct form in the sequence.
        If a user tries to access form2 when they should be on form1, they will
        be redirected to the correct form.
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            current_form_name: The form the user is trying to access
            token: The current form token
            
        Returns:
            Tuple of (should_redirect, redirect_url, error_message)
            - should_redirect: True if user should be redirected
            - redirect_url: URL to redirect to (or None)
            - error_message: Error message (or None)
            
        Use Case:
            Prevents users from skipping forms or accessing forms out of order.
        """
        try:
            from app.services.form_status_service import FormStatusService
            from app.models import FormResult
            
            # --------------------------------------------------------------------
            # STEP 1: Determine the correct form user should be working on
            # --------------------------------------------------------------------
            # Get the correct form the user should be working on
            correct_form = FormService.get_session_aware_active_form(patient_id, professional_id)
            
            if not correct_form:
                return False, None, "Nenhum formulário pendente encontrado"
            
            # --------------------------------------------------------------------
            # STEP 2: Check if user is already on the correct form
            # --------------------------------------------------------------------
            # If user is on the correct form, no redirect needed
            if correct_form == current_form_name:
                return False, None, None
            
            # --------------------------------------------------------------------
            # STEP 3: Get the correct form's token for redirect
            # --------------------------------------------------------------------
            # User is on wrong form - get the correct form's token
            correct_form_result = FormResult.query.filter_by(
                patient_id=patient_id,
                form_name=correct_form,
                professional_id=str(professional_id),
                submission_status='pending'
            ).order_by(FormResult.created_at.desc()).first()
            
            if not correct_form_result:
                return False, None, f"Formulário {correct_form} não encontrado"
            
            # --------------------------------------------------------------------
            # STEP 4: Create redirect URL to correct form
            # --------------------------------------------------------------------
            # Create redirect URL to correct form
            redirect_url = url_for(f'{correct_form}.intro', token=correct_form_result.form_token, prof=professional_id)
            return True, redirect_url, None
            
        except Exception as e:
            logger.error("Error validating form access: patient_id=%s, form=%s, error=%s", 
                        patient_id, current_form_name, str(e), exc_info=True)
            return False, None, "Não foi possível validar o acesso. Tente novamente."
