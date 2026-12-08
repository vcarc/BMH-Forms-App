# app/forms/utils.py

from app.models import UserResponse, FormResult, ResultEmailLog, OTPCode  # Import the database models
from app import db  # Import the SQLAlchemy instance
import json
import logging
from app.logging_config import UNEXPECTED_ERROR
from datetime import datetime

logger = logging.getLogger(__name__)

def format_readiness_score(score):
    """Format readiness score to show whole numbers without decimal places when appropriate"""
    if score is None:
        return "0"
    # Convert to float and check if it's a whole number
    score_float = float(score)
    if score_float.is_integer():
        return str(int(score_float))
    else:
        return f"{score_float:.2f}"

def save_response(user_identifier, answers, form_name, professional_id=None):
    """
    Save the response data to the database.

    Args:
        user_identifier (str): The unique identifier for the user.
        answers (dict): A dictionary of question IDs and their corresponding answers.
        form_name (str): The name of the form.
        professional_id (str, optional): The ID of the professional who sent the form.

    Returns:
        tuple: (success, error_message) where success is a boolean indicating if the save was successful,
               and error_message is a string describing any errors that occurred.
    """
    try:
        # Delete any existing responses for this user and form to avoid duplicates
        UserResponse.query.filter_by(user_identifier=user_identifier, form_name=form_name).delete()

        # Save each answer to the database
        for question_id, answer in answers.items():
            response = UserResponse(
                user_identifier=user_identifier,
                form_name=form_name,
                question_id=int(question_id),
                answer=str(answer),
                professional_id=professional_id  # Include professional_id in the response
            )
            db.session.add(response)

        # Commit the changes to the database
        db.session.commit()
        return True, None
    except Exception as e:
        # Rollback the transaction in case of an error
        db.session.rollback()
        return False, str(e)


def validate_answers(answers, total_questions):
    """
    Validate that all questions have been answered.

    Args:
        answers (dict): A dictionary of question IDs and their corresponding answers.
        total_questions (int): The total number of questions in the form.

    Returns:
        tuple: (is_valid, error_message) where is_valid is a boolean indicating if the validation passed,
               and error_message is a string describing any validation errors.
    """
    # Check if all questions are answered by verifying each question ID is present
    for question_id in range(1, total_questions + 1):
        if question_id not in answers:
            return False, f'Por favor, responda a pergunta {question_id}.'
    
    return True, ''


def save_form_result(user_identifier, form_name, professional_id, result_data, form_token=None):
    """
    Mark form as completed and save result data.
    
    IMPORTANT: This function validates that UserResponse records exist before
    marking the form as completed (database as source of truth).
    
    Args:
        user_identifier: Patient email
        form_name: Form name (form1, form2, etc.)
        professional_id: Professional ID
        result_data: Calculated scores/results
        form_token: Specific form instance token
        
    Returns:
        Tuple of (success: bool, result_id: int, error_message: str)
    """
    try:
        # Find the FormResult record
        form_result = _find_pending_form_result(
            user_identifier=user_identifier,
            form_name=form_name,
            professional_id=professional_id,
            form_token=form_token
        )
        
        if not form_result:
            return False, None, 'Resultado não encontrado.'
        
        # CRITICAL: Validate UserResponse records exist (database as source of truth)
        if not _validate_user_responses_exist(form_result, form_token):
            logger.error(f"Cannot mark form {form_result.id} as completed: no UserResponse records found")
            return False, None, 'Não foi possível concluir o formulário: nenhuma resposta encontrada.'
        
        # Mark as completed
        form_result.submission_status = 'completed'
        form_result.result_data = _format_result_data(result_data)
        
        # Update patient completion state
        _update_patient_completion_state(form_result)
        
        # Commit changes
        db.session.commit()
        
        # Cache completed result
        _cache_completed_result(form_result.id)
        
        logger.info(f"✅ Form {form_result.id} marked as completed with validated data")
        return True, form_result.id, None
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in save_form_result: {str(e)}")
        return False, None, UNEXPECTED_ERROR


def _find_pending_form_result(user_identifier, form_name, professional_id, form_token=None):
    """Find pending FormResult (single responsibility)."""
    if form_token:
        return FormResult.query.filter_by(
            form_token=form_token,
            submission_status='pending'
        ).first()
    else:
        return FormResult.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name,
            professional_id=str(professional_id),
            submission_status='pending'
        ).order_by(FormResult.created_at.desc()).first()


def _validate_user_responses_exist(form_result, form_token=None):
    """
    Validate that UserResponse records exist (database as source of truth).
    
    Returns:
        bool: True if UserResponse records found, False otherwise
    """
    from app.models import UserResponse
    
    query = UserResponse.query.filter_by(
        user_identifier=form_result.user_identifier,
        form_name=form_result.form_name,
        professional_id=form_result.professional_id
    )
    
    if form_token:
        query = query.filter_by(form_token=form_token)
    
    count = query.count()
    logger.debug(f"Validation: Found {count} UserResponse records for form {form_result.id}")
    return count > 0


def _format_result_data(result_data):
    """Format result data for storage (single responsibility)."""
    import json
    
    if isinstance(result_data, dict):
        # Store as JSON string for consistency
        return json.dumps(result_data)
    elif isinstance(result_data, str):
        return result_data
    else:
        return str(result_data)


def _update_patient_completion_state(form_result):
    """Update patient completion state (single responsibility)."""
    from app.models import Patient
    
    patient = Patient.query.filter_by(
        email=form_result.user_identifier,
        professional_id=form_result.professional_id
    ).first()
    
    if patient:
        from app.services.form_status_service import FormStatusService
        service = FormStatusService()
        service.mark_form_completed(patient.id, form_result.form_name)


def _cache_completed_result(result_id):
    """Cache completed result (single responsibility)."""
    from app.services.cache_management_service import CacheManagementService
    
    cache_service = CacheManagementService()
    cache_service.get_completed_form_result(result_id)
    cache_service.get_form_result_summary(result_id)


def save_form_result_from_session(user_identifier, form_name, professional_id, result_data):
    """
    Save form result data using session information instead of short_id.
    Update the record to completed.
    """
    try:
        # Find the most recent pending FormResult for this user and form
        form_result = FormResult.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name,
            professional_id=str(professional_id),
            submission_status='pending'
        ).order_by(FormResult.created_at.desc()).first()
        
        if not form_result:
            return False, None, 'FormResult not found.'
        
        # Update the form result
        form_result.submission_status = 'completed'
        # Store result_data as simple text summary
        if isinstance(result_data, dict) and 'total_score' in result_data:
            form_result.result_data = f"Score: {result_data['total_score']}"
        elif isinstance(result_data, str):
            form_result.result_data = result_data
        else:
            form_result.result_data = str(result_data)
        
        # Update patient completion state
        from app.models import Patient
        patient = Patient.query.filter_by(
            email=form_result.user_identifier,
            professional_id=form_result.professional_id
        ).first()
        
        if patient:
            # Use FormStatusService instead of legacy patient method
            from app.services.form_status_service import FormStatusService
            service = FormStatusService()
            service.mark_form_completed(patient.id, form_result.form_name)
        
        db.session.commit()
        
        # Cache completed result (never changes - dashboard no longer cached)
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        # Cache the completed result (never changes)
        cache_service.get_completed_form_result(form_result.id)
        cache_service.get_form_result_summary(form_result.id)
        
        return True, form_result.id, None
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in save_form_result_from_session: {str(e)}")
        return False, None, str(e)


def get_form_result(result_id):
    """
    Retrieve a form result by ID.

    Args:
        result_id (int): The ID of the form result to retrieve.

    Returns:
        tuple: (success, result, error_message) where success is a boolean indicating if the retrieval was successful,
               result is the FormResult object (if successful), and error_message is a string describing any errors.
    """
    try:
        from app import db
        
        # Get the result from the database
        result = db.session.get(FormResult, result_id)
        if not result:
            return False, None, 'Resultado não encontrado.'
        
        # Create a clean dictionary with the result data
        clean_result = {
            'id': result.id,
            'short_id': result.short_id,  # Include short_id for URL generation
            'user_identifier': result.user_identifier,
            'form_name': result.form_name,
            'professional_id': result.professional_id,
            'created_at': result.created_at,
            'form_data': result.get_form_answers(),
            'result_data': result.get_result_summary(),
            'submission_status': result.submission_status
        }
            
        return True, clean_result, None
    except Exception as e:
        logger.error(f"Error in get_form_result: {str(e)}")
        return False, None, UNEXPECTED_ERROR


def cleanup_duplicate_form_results():
    """
    Clean up only truly problematic FormResult records (same short_id or clearly corrupted data).
    This is much more conservative than the previous version that incorrectly treated multiple
    form instances as duplicates.
    
    Returns:
        tuple: (success, cleaned_count, error_message) where success is a boolean,
               cleaned_count is the number of records cleaned up, and error_message describes any errors.
    """
    try:
        from app.models import FormResult
        from sqlalchemy import func
        
        cleaned_count = 0
        
        # Only clean up records with duplicate short_ids (which should never happen)
        # This is the only case where we have truly invalid duplicates
        duplicates = db.session.query(
            FormResult.short_id,
            func.count(FormResult.id).label('count')
        ).group_by(
            FormResult.short_id
        ).having(
            func.count(FormResult.id) > 1
        ).all()
        
        for duplicate in duplicates:
            # Find all records with this short_id
            records_to_clean = FormResult.query.filter_by(
                short_id=duplicate.short_id
            ).order_by(FormResult.created_at.desc()).all()
            
            # Keep the most recent one, delete the rest (this should rarely happen)
            if len(records_to_clean) > 1:
                for record in records_to_clean[1:]:  # Skip the first (most recent) one
                    # Delete related data
                    UserResponse.query.filter_by(
                        user_identifier=record.user_identifier,
                        form_name=record.form_name,
                        professional_id=record.professional_id
                    ).delete()
                    
                    if record.share_id:
                        OTPCode.query.filter_by(share_id=record.share_id).delete()
                    
                    ResultEmailLog.query.filter_by(result_id=record.id).delete()
                    
                    db.session.delete(record)
                    cleaned_count += 1
        
        if cleaned_count > 0:
            db.session.commit()
            logger.info(f"Cleaned up {cleaned_count} records with duplicate short_ids")
        
        return True, cleaned_count, None
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error in cleanup_duplicate_form_results: {str(e)}")
        return False, 0, str(e)


def delete_form_result(result_id, user_id, form_ids=None):
    """
    Delete a form result by ID, ensuring the user has permission to do so.
    Can also delete multiple form results if form_ids is provided.
    Uses FormStateManager for consistent state management.
    
    Args:
        result_id (int): The ID of the form result to delete.
        user_id (int): The ID of the user attempting to delete the result.
        form_ids (list, optional): A list of form result IDs to delete in batch.
        
    Returns:
        tuple: (success, deleted_info, error_message) where success is a boolean indicating if the deletion was successful,
               deleted_info is a dict with counts of completed vs pending/cancelled forms, and error_message describes any errors.
    """
    try:
        # Use FormStatusService for deletion
        from app.services.form_status_service import FormStatusService
        service = FormStatusService()
        
        # Handle batch deletion if form_ids is provided
        if form_ids:
            # Convert to integers if they're strings
            form_ids = [int(fid) if isinstance(fid, str) else fid for fid in form_ids]
            success, deleted_info, error = service.delete_forms(form_ids, user_id)
            return success, deleted_info, error
        
        # Handle single deletion
        success, deleted_info, error = service.delete_forms([result_id], user_id)
        return success, deleted_info, error
        
    except Exception as e:
        logger.error(f"Error in delete_form_result: {str(e)}")
        return False, None, str(e)


def get_user_form_results(user_identifier, form_name=None, is_professional=True, include_historical=False):
    """
    Retrieve form results for a user, optionally filtered by form name.
    If is_professional is True, returns forms sent by this user as a professional.
    If is_professional is False, returns forms completed by this user.

    Args:
        user_identifier (str): The unique identifier for the user.
        form_name (str, optional): The name of the form to filter by. Defaults to None.
        is_professional (bool, optional): Whether to query as a professional or as a user. Defaults to True.
        include_historical (bool, optional): Whether to include historical (non-current) results. Defaults to False.

    Returns:
        tuple: (success, results, error_message) where success is a boolean indicating if the retrieval was successful,
               results is a list of FormResult objects (if successful), and error_message is a string describing any errors.
    """
    try:
        # Use a new session for this query to avoid interference with the main session
        from sqlalchemy.orm import Session
        from sqlalchemy import create_engine, or_
        from app import db
        import copy
        
        # Convert user_identifier to string
        user_identifier_str = str(user_identifier)
        
        # Create the query
        query = db.session.query(FormResult)
        
        if is_professional:
            # Query for forms where this user is the professional who sent them
            query = query.filter(FormResult.professional_id == user_identifier_str)
        else:
            # Query for forms completed by this user
            query = query.filter(FormResult.user_identifier == user_identifier)
        
        if form_name:
            query = query.filter(FormResult.form_name == form_name)
            
        # Show all forms - the short_id system ensures each form is unique and trackable
        if not include_historical:
            query = query.filter(
                FormResult.submission_status.in_(['completed', 'pending', 'cancelled'])
            )
            
        # Execute the query with expiring disabled    
        results = query.order_by(FormResult.created_at.desc()).all()
        
        # Extract data to simple dictionaries to avoid SQLAlchemy issues
        clean_results = []
        for result in results:
            clean_result = {
                'id': result.id,
                'short_id': result.short_id,  # Include short_id for URL-friendly identifiers
                'form_name': result.form_name,
                'user_identifier': result.user_identifier,
                'professional_id': result.professional_id,
                'created_at': result.created_at,
                'submission_status': result.submission_status,
                'form_data': None,
                'result_data': None
            }
            
            # Get form data from UserResponse table instead of JSON  
            try:
                # Get answers from UserResponse table
                form_answers = result.get_form_answers()
                clean_result['form_data'] = form_answers
                
                # Result data is now simple text
                clean_result['result_data'] = result.result_data
            except Exception as e:
                logger.error(f"Error getting form data for result {result.id}: {str(e)}")
                continue
                
            clean_results.append(clean_result)
        
        # Return success and the cleaned results
        return True, clean_results, None
    except Exception as e:
        logger.error(f"Error in get_user_form_results: {str(e)}")
        return False, None, str(e)


# NEW FUNCTIONS FOR STEP 2: Database-based form answer management

def save_answer_to_database(user_identifier, form_name, question_id, answer, professional_id=None, token=None, form_token=None):
    """
    Save a single answer to the database.
    
    Args:
        user_identifier (str): The patient's email or identifier
        form_name (str): The name of the form
        question_id (int): The question ID
        answer (int): The answer value
        professional_id (str, optional): The professional ID for session context
        token (str, optional): The session token (deprecated, use form_token instead)
        form_token (str, optional): The specific form instance token
        
    Returns:
        bool: True if successful, False otherwise
    """
    try:
        # Use form_token if provided, otherwise fall back to token for backward compatibility
        actual_form_token = form_token if form_token else token

        
        # Check if answer already exists
        existing_answer = UserResponse.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name,
            question_id=question_id,
            professional_id=professional_id,
            form_token=actual_form_token
        ).first()
        
        if existing_answer:
            # Update existing answer
            existing_answer.answer = str(answer)
        else:
            # Create new answer
            new_answer = UserResponse(
                user_identifier=user_identifier,
                form_name=form_name,
                question_id=question_id,
                answer=str(answer),
                professional_id=professional_id,
                form_token=actual_form_token
            )
            db.session.add(new_answer)
        
        db.session.commit()
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error saving answer to database: {str(e)}")
        return False


def get_answer_from_database(user_identifier, form_name, question_id, professional_id=None, form_token=None):
    """
    Get a specific answer from the database.
    
    Args:
        user_identifier (str): The patient's email or identifier
        form_name (str): The name of the form
        question_id (int): The question ID
        professional_id (str, optional): The professional ID for session context
        form_token (str, optional): The specific form instance token
        
    Returns:
        str: The answer value or None if not found
    """
    try:
        query = UserResponse.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name,
            question_id=question_id
        )
        
        if professional_id:
            query = query.filter_by(professional_id=professional_id)
        
        if form_token:
            query = query.filter_by(form_token=form_token)
        
        answer = query.first()
        result = int(answer.answer) if answer else None
        return result
        
    except Exception as e:
        logger.error(f"Error getting answer from database: {str(e)}")
        return None


def get_all_answers_from_database(user_identifier, form_name, professional_id=None, form_token=None):
    """
    Get all answers for a form from the database.
    
    Args:
        user_identifier (str): The patient's email or identifier
        form_name (str): The name of the form
        professional_id (str, optional): The professional ID for session context
        form_token (str, optional): The specific form instance token
        
    Returns:
        dict: Dictionary with question_id as key and answer as value
    """
    try:
        query = UserResponse.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name
        )
        
        if professional_id:
            query = query.filter_by(professional_id=professional_id)
        
        if form_token:
            query = query.filter_by(form_token=form_token)
        
        answers = query.order_by(UserResponse.question_id.asc()).all()
        
        return {answer.question_id: int(answer.answer) for answer in answers}
        
    except Exception as e:
        logger.error(f"Error getting all answers from database: {str(e)}")
        return {}


def get_latest_answered_question(user_identifier, form_name, professional_id=None, form_token=None):
    """
    Get the highest question ID that has been answered by the user for a specific form.
    
    Args:
        user_identifier (str): The patient's email or identifier
        form_name (str): The name of the form
        professional_id (str, optional): The professional ID for session context
        form_token (str, optional): The specific form instance token
        
    Returns:
        int: The highest question ID answered, or 0 if no questions have been answered
    """
    try:
        # Build query based on available parameters
        query = UserResponse.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name
        )
        
        if professional_id:
            query = query.filter_by(professional_id=professional_id)
        
        if form_token:
            query = query.filter_by(form_token=form_token)
        
        answers = query.order_by(UserResponse.question_id.desc()).first()
        result = answers.question_id if answers else 0
        
        return result
    except Exception as e:
        logger.error(f"Error getting latest answered question: {str(e)}")
        return 0


def clear_form_answers_from_database(user_identifier, form_name, professional_id=None, form_token=None):
    """
    Clear all answers for a form from the database for the current session.
    
    Args:
        user_identifier (str): The patient's email or identifier
        form_name (str): The name of the form
        professional_id (str, optional): The professional ID for session context
        form_token (str, optional): The specific form instance token
        
    Returns:
        bool: True if successful, False otherwise
    """
    try:
        query = UserResponse.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name
        )
        
        if professional_id:
            query = query.filter_by(professional_id=professional_id)
        
        if form_token:
            query = query.filter_by(form_token=form_token)
        
        query.delete()
        db.session.commit()
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error clearing answers from database: {str(e)}")
        return False


def get_patient_form_history(patient_email, form_name, professional_id):
    """
    Get all completed form results for a patient and form type, ordered chronologically.
    Useful for tracking patient progress/evolution over time.
    
    Args:
        patient_email (str): The patient's email identifier
        form_name (str): The form type (e.g., 'form1', 'form2')
        professional_id (str): The professional ID
        
    Returns:
        tuple: (success, results, error_message) where results is a list of form results
               ordered by completion date (oldest to newest)
    """
    try:
        from app.models import FormResult
        
        # Get all completed results for this patient/form/professional combination
        results = FormResult.query.filter_by(
            user_identifier=patient_email,
            form_name=form_name,
            professional_id=professional_id,
            submission_status='completed'
        ).order_by(FormResult.created_at.asc()).all()
        
        # Convert to clean dictionaries
        clean_results = []
        for result in results:
            clean_result = {
                'id': result.id,
                'created_at': result.created_at,
                'form_data': None,
                'result_data': None
            }
            
            # Parse JSON data if it exists
            try:
                if result.form_data:
                    clean_result['form_data'] = json.loads(result.form_data)
                if result.result_data:
                    clean_result['result_data'] = json.loads(result.result_data)
            except json.JSONDecodeError as e:
                logger.error(f"Error parsing JSON for result {result.id}: {str(e)}")
                continue
                
            clean_results.append(clean_result)
            
        return True, clean_results, None
        
    except Exception as e:
        logger.error(f"Error in get_patient_form_history: {str(e)}")
        return False, None, str(e)


def get_form_result_by_short_id(short_id):
    """
    Retrieve a form result by short_id.

    Args:
        short_id (str): The short_id of the form result to retrieve.

    Returns:
        tuple: (success, result, error_message) where success is a boolean indicating if the retrieval was successful,
               result is the FormResult object (if successful), and error_message is a string describing any errors.
    """
    try:
        from app.models import FormResult
        
        # Get the result from the database by short_id
        result = FormResult.get_by_short_id(short_id)
        if not result:
            return False, None, 'Resultado não encontrado.'
        
        # Create a clean dictionary with the result data
        clean_result = {
            'id': result.id,
            'short_id': result.short_id,
            'user_identifier': result.user_identifier,
            'form_name': result.form_name,
            'professional_id': result.professional_id,
            'created_at': result.created_at,
            'form_data': result.get_form_answers(),
            'result_data': result.get_result_summary(),
            'submission_status': result.submission_status
        }
            
        return True, clean_result, None
    except Exception as e:
        logger.error(f"Error in get_form_result_by_short_id: {str(e)}")
        return False, None, UNEXPECTED_ERROR


def delete_form_result_by_short_id(short_id, user_id, form_ids=None):
    """
    Delete form result by short_id with proper authorization checks.
    Uses FormStateManager for consistent state management.

    Args:
        short_id (str): The short_id of the form result to delete.
        user_id (str): The ID of the user performing the deletion.
        form_ids (list, optional): List of specific form IDs to delete. If None, deletes all forms for the result.

    Returns:
        tuple: (success, deleted_info, error_message) where success is a boolean indicating if the deletion was successful,
               deleted_info is a dictionary with deletion statistics, and error_message is a string describing any errors.
    """
    try:
        from app.models import FormResult, User
        from app.services.form_status_service import FormStatusService
        
        # Get the form result by short_id
        form_result = FormResult.get_by_short_id(short_id)
        if not form_result:
            return False, None, 'Resultado não encontrado.'
        
        # Check if user has permission to delete this result
        user = db.session.get(User, user_id)
        if not user:
            return False, None, 'Usuário não encontrado.'
        
        if str(user_id) != form_result.professional_id and not user.is_admin:
            return False, None, 'Você não tem permissão para excluir este resultado.'
        
        # Use FormStatusService for deletion
        service = FormStatusService()
        if form_ids:
            # Convert to integers if they're strings
            form_ids = [int(fid) if isinstance(fid, str) else fid for fid in form_ids]
            success, deleted_info, error = service.delete_forms(form_ids, user_id, user.is_admin)
        else:
            # Delete only the single form specified by short_id
            success, deleted_info, error = service.delete_forms([form_result.id], user_id, user.is_admin)
        
        return success, deleted_info, error
        
    except Exception as e:
        logger.error(f"Error in delete_form_result_by_short_id: {str(e)}")
        return False, None, UNEXPECTED_ERROR