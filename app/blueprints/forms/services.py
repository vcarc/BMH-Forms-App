"""
Form Services - Business logic for form operations.
Single responsibility: Handle form workflows and business processes.
"""
from flask import request, session, url_for, redirect
from .session_service import FormSessionService
from .validation import FormValidator
from .responses import ResponseHelper
from .utils import get_all_answers_from_database
import logging

logger = logging.getLogger(__name__)


class FormService:
    """Main service for form business logic."""
    
    @staticmethod
    def check_and_redirect_if_completed(token, form_name, prof_id):
        """
        Check if form is completed and redirect to completion page if so.
        Handles browser back button gracefully by showing completion page.
        
        Args:
            token: Form token
            form_name: Name of the form
            prof_id: Professional ID
            
        Returns:
            Redirect response if form is completed, None otherwise
        """
        from app.models import FormResult
        from flask import url_for, redirect
        
        form_result = FormResult.get_by_form_token(token)
        if form_result and form_result.submission_status == 'completed':
            # Completed form → show completion page (which handles next form logic)
            return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
        
        return None
    
    @staticmethod
    def handle_intro_request(form_name, questions_module):
        """
        Handle intro page request - clean service implementation.
        """
        try:
            from flask import request, session, url_for, redirect
            from .session_service import FormSessionService
            from .validation import FormValidator
            from .responses import ResponseHelper
            from .utils import get_latest_answered_question, get_all_answers_from_database
            from ...models import Patient
            from ...extensions import db
            import logging
            
            logger = logging.getLogger(__name__)
            logger.info(f"🚀 SERVICE: Starting intro for {form_name}")
            
            # 1. Get parameters from URL
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            logger.info(f"🔍 SERVICE: Intro - Token: {token[:8] if token else 'None'}..., Prof: {prof_id}")
            
            # 2. Basic parameter validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Link expirado ou inválido.")
            
            # 3. Check for professional self-answer
            user_id = session.get('user_id')
            if FormValidator.check_professional_self_answer(int(prof_id), user_id):
                return ResponseHelper.unauthorized_error(
                    "Você não pode responder formulários que você mesmo enviou. Por favor, acesse os resultados pelo dashboard."
                )
            
            # 4. Check if form is completed - redirect to completion page if so
            completed_redirect = FormService.check_and_redirect_if_completed(token, form_name, prof_id)
            if completed_redirect:
                return completed_redirect
            
            # 5. Validate token and get context
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name
            )
            
            if not is_valid:
                logger.error(f"❌ SERVICE: Token validation failed for intro: {error_msg}")
                return ResponseHelper.validation_error(error_msg)
            
            # Check if form is completed (backup check after validation)
            if context.get('_is_completed'):
                logger.info(f"✅ SERVICE: Form is completed, redirecting to completion page")
                return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
            
            logger.info(f"✅ SERVICE: Intro validation successful for patient: {context['user_email']}")
            
            # 6. Get or create session 
            # Check if we're showing intro explicitly (voltar button)
            show_intro = request.args.get('show_intro', 'false').lower() == 'true'
            
            # Get or create session, preserving answers when using voltar button
            session_data = FormSessionService.get_session(form_name)
            if not session_data:
                # No existing session - create new (fresh start)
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
                logger.info(f"📝 SERVICE: Created new session for intro {form_name}")
            else:
                # Existing session - validate token but preserve answers
                if not FormSessionService.validate_session_token(form_name, token):
                    FormSessionService.clear_session(form_name)
                    return ResponseHelper.validation_error("Sessão expirada. Por favor, acesse o link novamente.")
                
                if show_intro:
                    logger.info(f"📝 SERVICE: Using existing session for intro {form_name} (voltar - preserving answers)")
                else:
                    logger.info(f"📝 SERVICE: Using existing session for intro {form_name} (resume)")
            
            # 7. Check if form already has answers (resume functionality)
            # But allow showing intro if user explicitly navigated back (voltar button)
            
            if not show_intro:
                # Check if user has already started this form and redirect to the last answered question
                # First check session (fast path)
                latest_question = FormSessionService.get_latest_answered_question(form_name)
                
                # If session is empty, check database (fallback for expired sessions)
                if latest_question == 0:
                    from .utils import get_latest_answered_question
                    latest_question = get_latest_answered_question(
                        context['user_email'], 
                        form_name, 
                        int(prof_id), 
                        token
                    )
                    logger.info(f"🔍 SERVICE: Session empty, checked database - latest answered: {latest_question}")
                
                if latest_question > 0:
                    total_questions = len(questions_module.QUESTIONS)
                    
                    if latest_question >= total_questions:
                        # All questions answered, go to completion
                        return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
                    else:
                        # Some questions answered, go to last answered question
                        return redirect(url_for(f'{form_name}.question', question_number=latest_question, token=token, prof=prof_id))
            
            # 8. Validate form access (only for normal navigation, not voltar)
            if not show_intro:
                should_redirect, redirect_url, error_msg = FormService.validate_form_access_and_redirect(
                    context['patient_id'], int(prof_id), form_name, token
                )
                
                if should_redirect:
                    logger.info(f"Redirecting from {form_name} to correct form")
                    return redirect(redirect_url)
                elif error_msg:
                    logger.warning(f"Form validation error: {error_msg}")
            
            # 9. Get patient info
            patient = db.session.get(Patient, context['patient_id'])
            
            # 10. Prepare template variables
            existing_answers = get_all_answers_from_database(
                context['user_email'], 
                form_name, 
                int(prof_id), 
                token
            )
            
            template_vars = {
                'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                'description': getattr(questions_module, 'INTRODUCTION_TEXT', ''),
                'form_name': form_name,
                'questions': questions_module.QUESTIONS,
                'total_questions': len(questions_module.QUESTIONS),
                'existing_answers': existing_answers,
                'patient_name': patient.name.split()[0] if patient and patient.name else "",
                'token': token,
                'professional_id': prof_id,
            }
            
            # Add optional styling attributes
            for attr in ['PRIMARY_COLOR', 'HOVER_COLOR', 'FOCUS_COLOR', 'COMPLETION_TIME', 'SCALE_LEFT', 'SCALE_RIGHT', 'CATEGORIES']:
                if hasattr(questions_module, attr):
                    template_vars[attr.lower()] = getattr(questions_module, attr)
            
            logger.info(f"✅ SERVICE: Intro page ready for {form_name}")
            return template_vars
        
        except Exception as e:
            logger.error(f"❌ SERVICE: Error in intro processing: {e}")
            return ResponseHelper.internal_error("Erro interno. Tente novamente mais tarde.")

    @staticmethod
    def handle_question_request(form_name, question_number, questions_module):
        """
        Handle the complete question request workflow.
        Returns template context dict or Response object for errors.
        """
        logger.info(f"🚀 SERVICE: Starting question {question_number} for {form_name}")
        
        try:
            # 1. Get parameters from URL
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            logger.info(f"🔍 SERVICE: Question {question_number} - Token: {token[:8] if token else 'None'}..., Prof: {prof_id}")
            
            # 2. Basic parameter validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Link expirado ou inválido.")
            
            # 3. Validate question number
            total_questions = len(questions_module.QUESTIONS)
            if question_number < 1 or question_number > total_questions:
                return ResponseHelper.validation_error("Número de pergunta inválido.")
            
            # 4. Check for professional self-answer
            user_id = session.get('user_id')
            if FormValidator.check_professional_self_answer(int(prof_id), user_id):
                return ResponseHelper.unauthorized_error(
                    "Você não pode responder formulários que você mesmo enviou. Por favor, acesse os resultados pelo dashboard."
                )
            
            # 5. Check if form is completed - redirect to completion page if so
            completed_redirect = FormService.check_and_redirect_if_completed(token, form_name, prof_id)
            if completed_redirect:
                return completed_redirect
            
            # 6. Validate token and get context
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name
            )
            
            if not is_valid:
                logger.error(f"❌ SERVICE: Token validation failed for question {question_number}: {error_msg}")
                return ResponseHelper.validation_error(error_msg)
            
            # Check if form is completed (backup check after validation)
            if context.get('_is_completed'):
                logger.info(f"✅ SERVICE: Form is completed, redirecting to completion page")
                return redirect(url_for(f'{form_name}.show_completion', token=token, prof=prof_id))
            
            logger.info(f"✅ SERVICE: Question {question_number} validation successful for patient: {context['user_email']}")
            
            # 7. Get or create session
            session_data = FormSessionService.get_session(form_name)
            if not session_data:
                # Create new session if needed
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
                logger.info(f"📝 SERVICE: Created new session for question {question_number}")
            else:
                # Validate existing session
                if not FormSessionService.validate_session_token(form_name, token):
                    FormSessionService.clear_session(form_name)
                    return ResponseHelper.validation_error("Sessão expirada. Por favor, acesse o link novamente.")
                
                logger.info(f"📝 SERVICE: Using existing session for question {question_number}")
            
            # 8. Get answers from session (faster than database)
            all_session_answers = FormSessionService.get_all_answers(form_name)
            current_answer = all_session_answers.get(str(question_number))
            
            logger.info(f"🔍 SERVICE: Question {question_number} - Current answer from session: {current_answer}")
            logger.info(f"🔍 SERVICE: Question {question_number} - All session answers: {all_session_answers}")
            
            # 9. Build template context
            question_data = questions_module.QUESTIONS[question_number - 1]
            
            template_vars = {
                'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                'patient_name': context['patient'].name.split()[0] if context['patient'].name else "",
                'form_name': form_name,
                'token': token,
                'professional_id': prof_id,
                'question_number': question_number,
                'total_questions': total_questions,
                'question_data': question_data,
                'current_answer': current_answer,
                'progress_percent': (question_number / total_questions) * 100,
                # Fix template variable names
                'question': question_data,
                'answered_questions': set(int(q_id) for q_id in all_session_answers.keys()),
                # Navigation variables for voltar/próximo buttons
                'prev_question': question_number - 1 if question_number > 1 else None,
                'next_question': question_number + 1 if question_number < total_questions else None,
                # For voltar from question 1 back to intro
                'prev_url': (url_for(f'{form_name}.question', question_number=question_number-1, token=token, prof=prof_id) 
                           if question_number > 1 
                           else url_for(f'{form_name}.intro', token=token, prof=prof_id, show_intro='true'))
            }
            
            # Add optional styling attributes
            for attr in ['PRIMARY_COLOR', 'HOVER_COLOR', 'FOCUS_COLOR', 'SCALE_LEFT', 'SCALE_RIGHT', 'CATEGORIES', 'COMPLETION_TIME']:
                if hasattr(questions_module, attr):
                    template_vars[attr.lower()] = getattr(questions_module, attr)
            
            logger.info(f"✅ SERVICE: Question {question_number} context ready for {form_name}")
            return template_vars
        
        except Exception as e:
            logger.error(f"❌ SERVICE: Error in question {question_number} processing: {e}")
            return ResponseHelper.internal_error("Erro interno. Tente novamente mais tarde.")

    @staticmethod
    def handle_save_answer_request(form_name):
        """
        Handle save answer request - stores answer in session.
        """
        try:
            from flask import request
            from .session_service import FormSessionService
            from .validation import FormValidator
            from .responses import ResponseHelper
            import logging
            
            logger = logging.getLogger(__name__)
            logger.info(f"🚀 SERVICE: Starting answer save for {form_name}")
            
            # 1. Get parameters
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            # Get JSON data
            if not request.is_json:
                return ResponseHelper.validation_error("Request must be JSON")
            
            data = request.get_json()
            question_id = data.get('question_id')
            answer = data.get('answer')
            
            logger.info(f"🔍 SERVICE: Save answer - Q{question_id}: {answer}, Token: {token[:8] if token else 'None'}...")
            
            # 2. Basic validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Missing token or professional ID")
            
            if question_id is None or answer is None:
                return ResponseHelper.validation_error("Por favor, responda para continuar")
            
            # 3. Get session (should exist from previous requests)
            session_data = FormSessionService.get_session(form_name)
            if not session_data:
                # Try to create session if it doesn't exist
                is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                    token, int(prof_id), form_name
                )
                
                if not is_valid:
                    return ResponseHelper.validation_error(error_msg)
                
                success = FormSessionService.create_session(
                    token=token,
                    professional_id=int(prof_id),
                    form_name=form_name,
                    patient_id=context['patient_id'],
                    user_email=context['user_email']
                )
                if not success:
                    return ResponseHelper.internal_error("Failed to create session")
                
                session_data = FormSessionService.get_session(form_name)
            
            # 4. Validate session token
            if not FormSessionService.validate_session_token(form_name, token):
                FormSessionService.clear_session(form_name)
                return ResponseHelper.validation_error("Session token mismatch")
            
            # 5. Store answer in session only (database save happens on form completion)
            session_success = FormSessionService.store_answer(form_name, int(question_id), int(answer))
            if not session_success:
                logger.error(f"❌ SERVICE: Failed to store answer in session Q{question_id}: {answer}")
                return ResponseHelper.internal_error("Failed to store answer")
            
            logger.info(f"✅ SERVICE: Answer stored in session Q{question_id}: {answer} (will save to DB on completion)")
            
            # 6. Return success
            return ResponseHelper.success_response({'success': True})
            
        except Exception as e:
            logger.error(f"❌ SERVICE: Error saving answer: {e}")
            return ResponseHelper.internal_error("Error saving answer")

    @staticmethod
    def handle_complete_form_request(form_name, questions_module):
        """
        Handle form completion request - validates, saves to DB, and processes results.
        """
        try:
            from flask import request, session, url_for
            from .session_service import FormSessionService
            from .validation import FormValidator
            from .responses import ResponseHelper
            import logging
            
            logger = logging.getLogger(__name__)
            logger.info(f"🚀 SERVICE: Starting form completion for {form_name}")
            
            # 1. Get parameters from URL
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            logger.info(f"🔍 SERVICE: Token: {token[:8] if token else 'None'}..., Prof: {prof_id}")
            logger.info(f"🔍 SERVICE: Request headers - CT: {request.headers.get('Content-Type')}, Accept: {request.headers.get('Accept')}")
            
            # 2. Basic parameter validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Missing token or professional ID")
            
            # 3. Check for professional self-answer
            user_id = session.get('user_id')
            if FormValidator.check_professional_self_answer(int(prof_id), user_id):
                return ResponseHelper.unauthorized_error(
                    "You cannot answer forms you sent. Please access results via dashboard."
                )
            
            # 4. Validate token and get context
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name, allow_completed=True
            )
            
            if not is_valid:
                logger.error(f"❌ SERVICE: Token validation failed: {error_msg}")
                return ResponseHelper.validation_error(error_msg)
            
            # Check if form is already completed (user pressed finalizar again after browser back)
            if context.get('_is_completed'):
                logger.info(f"✅ SERVICE: Form already completed, redirecting to completion page")
                return ResponseHelper.success_response({
                    'success': True,
                    'redirect_url': url_for(f'{form_name}.show_completion', token=token, prof=prof_id)
                })
            
            logger.info(f"✅ SERVICE: Token validation successful for patient: {context['user_email']}")
            
            # 5. Use existing session (with answers) for completion
            session_data = FormSessionService.get_session(form_name)
            if not session_data:
                return ResponseHelper.internal_error("Sessão não encontrada. Por favor, reinicie o formulário.")
            
            # Validate session token
            if not FormSessionService.validate_session_token(form_name, token):
                FormSessionService.clear_session(form_name)
                return ResponseHelper.validation_error("Sessão expirada. Por favor, acesse o link novamente.")
            
            logger.info(f"📝 SERVICE: Using existing session for completion {form_name}")
            
            # 6. Validate form is ready for completion
            is_ready, error_msg = FormValidator.validate_completion_ready(
                user_email=context['user_email'],
                form_name=form_name,
                professional_id=int(prof_id),
                token=token,
                questions_module=questions_module
            )
            
            if not is_ready:
                logger.error(f"❌ SERVICE: Form not ready for completion: {error_msg}")
                return ResponseHelper.validation_error(error_msg)
            
            logger.info(f"✅ SERVICE: Form ready for completion")
            
            # 7. Process form completion
            try:
                # Process completion: save to DB, validate, calculate scores, mark complete
                success, redirect_url, error = FormService._complete_form_with_validation(
                    form_name=form_name,
                    context=context,
                    token=token,
                    prof_id=int(prof_id)
                )
                
                if not success:
                    logger.error(f"❌ SERVICE: Form completion failed: {error}")
                    return ResponseHelper.internal_error(error)
                
                # Clear session after successful completion
                FormSessionService.clear_session(form_name)
                
                logger.info(f"✅ SERVICE: Form completion successful")
                return ResponseHelper.success_response(redirect_url=redirect_url)
                
            except Exception as e:
                logger.error(f"❌ SERVICE: Error during form processing: {e}")
                import traceback
                logger.error(f"Traceback: {traceback.format_exc()}")
                return ResponseHelper.internal_error("Error processing form completion")
        
        except Exception as e:
            logger.error(f"❌ SERVICE: Unexpected error in form completion: {e}")
            return ResponseHelper.internal_error("Unexpected error during completion")

    @staticmethod
    def _complete_form_with_validation(form_name: str, context: dict, token: str, prof_id: int):
        """
        Complete form with database validation (single responsibility).
        
        Steps:
        1. Save answers from session to database
        2. Verify answers in database
        3. Calculate scores from database (source of truth)
        4. Mark form as completed
        
        Returns:
            Tuple of (success: bool, redirect_url: str, error: str)
        """
        from app.blueprints.forms.utils import (
            save_form_result, 
            save_answer_to_database,
            get_all_answers_from_database
        )
        from flask import url_for
        import importlib
        
        try:
            # Step 1: Get answers from session
            session_answers = FormSessionService.get_all_answers(form_name)
            expected_count = len(session_answers)
            
            logger.info(f"📝 COMPLETE: Completing {form_name} with {expected_count} answers")
            
            # Step 2: Save all answers to database
            save_success = FormService._save_answers_to_database(
                session_answers=session_answers,
                user_identifier=context['user_email'],
                form_name=form_name,
                professional_id=prof_id,
                form_token=token
            )
            
            if not save_success:
                return False, None, "Failed to save answers to database"
            
            # Step 3: Verify database has all answers (DATABASE AS SOURCE OF TRUTH)
            db_answers = get_all_answers_from_database(
                user_identifier=context['user_email'],
                form_name=form_name,
                professional_id=prof_id,
                form_token=token
            )
            
            # Validate answer count matches
            if len(db_answers) != expected_count:
                logger.error(f"❌ COMPLETE: Database validation failed - expected {expected_count} answers, got {len(db_answers)}")
                return False, None, f"Data validation failed: expected {expected_count} answers, found {len(db_answers)}"
            
            logger.info(f"✅ COMPLETE: Database verified with {len(db_answers)} answers")
            
            # Step 4: Calculate scores from DATABASE data (not session!)
            scoring_module = importlib.import_module(f'app.blueprints.forms.{form_name}.scoring')
            result_data = scoring_module.process_responses(db_answers)
            
            logger.info(f"✅ COMPLETE: Scores calculated from database")
            
            # Step 5: Mark form as completed (with validation)
            save_success, result_id, save_error = save_form_result(
                user_identifier=context['user_email'],
                form_name=form_name,
                professional_id=prof_id,
                result_data=result_data,
                form_token=token
            )
            
            if not save_success:
                return False, None, f"Failed to mark form as completed: {save_error}"
            
            logger.info(f"✅ COMPLETE: Form marked as completed (result_id: {result_id})")
            
            # Generate redirect URL
            redirect_url = url_for(f'{form_name}.show_completion', token=token, prof=prof_id)
            return True, redirect_url, None
            
        except Exception as e:
            logger.error(f"❌ COMPLETE: Exception during form completion: {str(e)}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            return False, None, f"Unexpected error: {str(e)}"
    
    @staticmethod
    def _save_answers_to_database(session_answers: dict, user_identifier: str, 
                                  form_name: str, professional_id: int, form_token: str) -> bool:
        """
        Save all answers from session to database (single responsibility).
        
        Returns:
            bool: True if all answers saved successfully, False otherwise
        """
        from app.blueprints.forms.utils import save_answer_to_database
        
        logger.info(f"💾 SAVE: Saving {len(session_answers)} answers to database")
        
        for question_id, answer in session_answers.items():
            db_success = save_answer_to_database(
                user_identifier=user_identifier,
                form_name=form_name,
                question_id=int(question_id),
                answer=int(answer),
                professional_id=professional_id,
                form_token=form_token
            )
            
            if not db_success:
                logger.error(f"❌ SAVE: Failed to save answer for question {question_id}")
                return False
        
        logger.info(f"✅ SAVE: All {len(session_answers)} answers saved successfully")
        return True

    @staticmethod
    def handle_completion_page_request(form_name, questions_module):
        """
        Handle completion page request - shows progress and next form info.
        """
        try:
            from flask import request, render_template
            from .validation import FormValidator
            from .responses import ResponseHelper
            from app.services.form_status_service import FormStatusService
            from app.models import FormResult
            from ...extensions import db
            import logging
            
            logger = logging.getLogger(__name__)
            logger.info(f"🚀 SERVICE: Starting completion page for {form_name}")
            
            # 1. Get parameters from URL
            token = request.args.get('token')
            prof_id = request.args.get('prof')
            
            logger.info(f"🔍 SERVICE: Completion page - Token: {token[:8] if token else 'None'}..., Prof: {prof_id}")
            
            # 2. Basic parameter validation
            if not token or not prof_id:
                return ResponseHelper.validation_error("Missing token or professional ID")
            
            # 3. Validate token and get context
            is_valid, error_msg, context = FormValidator.validate_token_and_get_context(
                token, int(prof_id), form_name, allow_completed=True
            )
            
            if not is_valid:
                logger.error(f"❌ SERVICE: Token validation failed for completion page: {error_msg}")
                return ResponseHelper.validation_error(error_msg)
            
            logger.info(f"✅ SERVICE: Completion page validation successful for patient: {context['user_email']}")
            
            # 4. Calculate CORRECT progress (only current batch forms)
            service = FormStatusService()
            patient = context['patient']
            
            # Find the current form to get its creation timestamp
            current_form = FormResult.query.filter_by(
                form_token=token,
                patient_id=patient.id
            ).first()
            
            if current_form:
                # Get all forms from the same batch (same timestamp and professional)
                batch_forms = FormResult.query.filter_by(
                    patient_id=patient.id,
                    professional_id=str(prof_id),
                    created_at=current_form.created_at
                ).all()
                
                # Count only forms from THIS batch
                total_forms = len(batch_forms)
                completed_forms = len([f for f in batch_forms if f.submission_status == 'completed'])
                
                logger.info(f"✅ SERVICE: Found {total_forms} forms in current batch, {completed_forms} completed")
            else:
                # Fallback if we can't find the current form
                total_forms = 1
                completed_forms = 1
                logger.warning(f"⚠️ SERVICE: Could not find current form, using fallback 1/1")
            
            current_form_number = completed_forms
            progress_text = f"{current_form_number}/{total_forms}"
            progress_percent = (current_form_number / total_forms * 100) if total_forms > 0 else 100
            
            # Calculate circle progress for visualization
            circle_circumference = 166
            stroke_dashoffset = circle_circumference - (circle_circumference * (current_form_number / total_forms)) if total_forms > 0 else 0
            
            logger.info(f"✅ SERVICE: Progress calculated as {progress_text} ({progress_percent}%)")
            
            # 5. Check for next form and create proper session
            next_form = service.get_next_form(patient.id, form_name)
            next_form_url = None
            next_form_name = None
            
            if next_form:
                try:
                    # Get the pending form result for the next form
                    next_form_result = FormResult.query.filter_by(
                        patient_id=patient.id,
                        form_name=next_form,
                        professional_id=str(prof_id),
                        submission_status='pending'
                    ).order_by(FormResult.created_at.desc()).first()
                    
                    if next_form_result:
                        # Create session for next form using clean session service
                        from .session_service import FormSessionService
                        next_session_created = FormSessionService.create_session(
                            token=next_form_result.form_token,
                            professional_id=int(prof_id),
                            form_name=next_form,
                            patient_id=patient.id,
                            user_email=context['user_email']
                        )
                        
                        if next_session_created:
                            # Create proper URL with correct token
                            from flask import url_for
                            next_form_url = url_for(f'{next_form}.intro', 
                                                  token=next_form_result.form_token, 
                                                  prof=prof_id)
                            
                            logger.info(f"✅ SERVICE: Created session and URL for next form {next_form}")
                        else:
                            logger.warning(f"⚠️ SERVICE: Failed to create session for next form {next_form}")
                    else:
                        logger.warning(f"⚠️ SERVICE: No pending form found for next form {next_form}")
                
                except Exception as e:
                    logger.error(f"❌ SERVICE: Error setting up next form {next_form}: {e}")
                
                # Set form display name
                next_form_name = {
                    'form1': 'Escala de Estágios de Mudança',
                    'form2': 'Roda da Saúde',
                    'form3': 'Rastreamento Metabólico',
                    'form4': 'DASS-21'
                }.get(next_form, next_form.capitalize() if next_form else None)
            
            # 6. Prepare template variables
            template_vars = {
                'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                'patient_name': patient.name.split()[0] if patient and patient.name else "",
                'next_form': next_form,
                'next_form_url': next_form_url,
                'next_form_name': next_form_name,
                'progress_text': progress_text,
                'progress_percent': progress_percent,
                'stroke_dashoffset': stroke_dashoffset,
                'total_forms': total_forms,
                'current_form_number': current_form_number
            }
            
            # Add optional styling attributes
            for attr in ['PRIMARY_COLOR', 'HOVER_COLOR', 'FOCUS_COLOR', 'THANK_YOU_MESSAGE']:
                if hasattr(questions_module, attr):
                    template_vars[attr.lower()] = getattr(questions_module, attr)
            
            logger.info(f"✅ SERVICE: Completion page ready with progress {progress_text}")
            return template_vars
        
        except Exception as e:
            logger.error(f"❌ SERVICE: Error in completion page: {e}")
            return ResponseHelper.internal_error("Error displaying completion page")

    @staticmethod
    def get_session_aware_active_form(patient_id: int, professional_id: int) -> str:
        """
        Get the active form considering both session state and form sequence.
        This method combines session service and form status service logic.
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            str: The form name the patient should be working on
        """
        try:
            from app.services.form_status_service import FormStatusService
            
            # Get form status service for form lifecycle logic
            form_service = FormStatusService()
            forms = form_service.get_patient_forms(patient_id)
            pending_forms = forms['pending']
            
            if not pending_forms:
                return None
            
            # If only one pending form, return it
            if len(pending_forms) == 1:
                return pending_forms[0]['form_name']
            
            # Check for active sessions first (user was working on a form)
            active_session_form = FormService._find_form_with_active_session(pending_forms)
            if active_session_form:
                logger.info(f"Found active session for {active_session_form}, returning as current active form")
                return active_session_form
            
            # If no active session, use form sequence logic
            return form_service.get_current_active_form(patient_id, professional_id)
            
        except Exception as e:
            logger.error(f"Error getting session-aware active form for patient {patient_id}: {str(e)}")
            return None

    @staticmethod
    def _find_form_with_active_session(pending_forms: list) -> str:
        """
        Find which form has an active session (user was working on it).
        Prioritizes forms with answers and considers form sequence.
        Only considers sessions for forms that are actually pending.
        
        Args:
            pending_forms: List of pending form dictionaries
            
        Returns:
            Form name with active session, or None if none found
        """
        try:
            from app.services.form_status_service import FormStatusService
            
            form_order = ['form1', 'form2', 'form3', 'form4']
            forms_with_answers = []
            forms_with_session_only = []
            
            # Get form status service to check completion status
            form_service = FormStatusService()
            
            # First pass: categorize forms by session state (only for pending forms)
            for form_info in pending_forms:
                form_name = form_info['form_name']
                session_data = FormSessionService.get_session(form_name)
                
                if session_data:
                    # Double-check that this form is actually pending (not completed)
                    # This prevents issues with lingering sessions from completed forms
                    try:
                        # Get the patient_id from the session
                        patient_id = session_data.get('patient_id')
                        if patient_id:
                            # Check if this form is actually pending
                            forms = form_service.get_patient_forms(patient_id)
                            pending_form_names = [f['form_name'] for f in forms['pending']]
                            
                            if form_name not in pending_form_names:
                                logger.warning(f"Form {form_name} has session but is not pending - clearing session")
                                FormSessionService.clear_session(form_name)
                                continue
                    except Exception as e:
                        logger.error(f"Error checking form status for {form_name}: {str(e)}")
                        # If we can't check, assume it's valid and continue
                    
                    if session_data.get('answers'):
                        # Form has answers - user was actively working on it
                        forms_with_answers.append(form_name)
                        logger.info(f"Found form with answers: {form_name}")
                    else:
                        # Form has session but no answers - user started but didn't answer
                        forms_with_session_only.append(form_name)
                        logger.info(f"Found form with session only: {form_name}")
            
            # Priority 1: Return the form with answers (user was actively working)
            if forms_with_answers:
                # If multiple forms have answers, return the one that comes later in sequence
                for form_name in form_order:
                    if form_name in forms_with_answers:
                        logger.info(f"Returning form with answers: {form_name}")
                        return form_name
            
            # Priority 2: Return the form with session but no answers
            if forms_with_session_only:
                # If multiple forms have sessions, return the one that comes later in sequence
                for form_name in form_order:
                    if form_name in forms_with_session_only:
                        logger.info(f"Returning form with session only: {form_name}")
                        return form_name
            
            return None
            
        except Exception as e:
            logger.error(f"Error checking session for forms: {str(e)}")
            return None

    @staticmethod
    def validate_form_access_and_redirect(patient_id: int, professional_id: int, current_form_name: str, token: str) -> tuple:
        """
        Validate if user should be accessing the current form and redirect if needed.
        Clean service method for form navigation validation.
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            current_form_name: The form the user is trying to access
            token: The current form token
            
        Returns:
            Tuple of (should_redirect, redirect_url, error_message)
        """
        try:
            from app.services.form_status_service import FormStatusService
            from app.models import FormResult
            from flask import url_for
            
            # Get the correct form the user should be working on
            correct_form = FormService.get_session_aware_active_form(patient_id, professional_id)
            
            if not correct_form:
                return False, None, "No pending forms found"
            
            # If user is on the correct form, no redirect needed
            if correct_form == current_form_name:
                return False, None, None
            
            # User is on wrong form, get the correct form's token
            correct_form_result = FormResult.query.filter_by(
                patient_id=patient_id,
                form_name=correct_form,
                professional_id=str(professional_id),
                submission_status='pending'
            ).order_by(FormResult.created_at.desc()).first()
            
            if not correct_form_result:
                return False, None, f"Could not find pending form result for {correct_form}"
            
            # Create redirect URL
            redirect_url = url_for(f'{correct_form}.intro', token=correct_form_result.form_token, prof=professional_id)
            return True, redirect_url, None
            
        except Exception as e:
            logger.error(f"Error validating form access: {str(e)}")
            return False, None, f"Error validating form access: {str(e)}"