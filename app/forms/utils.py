# app/forms/utils.py

from app.models import UserResponse, FormResult  # Import the database models
from app import db  # Import the SQLAlchemy instance
import json
from datetime import datetime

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
        if str(question_id) not in answers:
            return False, f'Por favor, responda a pergunta {question_id}.'
    
    return True, ''


def save_form_result(user_identifier, form_name, form_data, result_data, professional_id=None, token=None):
    """
    Save form result data including visualization data.

    Args:
        user_identifier (str): The unique identifier for the user.
        form_name (str): The name of the form.
        form_data (dict): The original form data submitted.
        result_data (dict): The processed result data including visualizations.
        professional_id (str, optional): The ID of the professional who sent the form.
        token (str, optional): The form token associated with the patient.

    Returns:
        tuple: (success, result_id, error_message) where success is a boolean indicating if the save was successful,
               result_id is the ID of the saved result (if successful), and error_message is a string describing any errors.
    """
    # Debug info at the start of the function
    print(f"save_form_result called for form_name={form_name}, token={token}, professional_id={professional_id}")
    try:
        # Update the patient's forms_in_progress and forms_completed fields if token is provided
        if token and professional_id:
            from app.models import Patient
            import json
            
            # Find the patient using the token and professional_id
            patient = Patient.query.filter_by(form_token=token, professional_id=professional_id).first()
            if patient:
                # Update the completed forms list for this patient
                completed_forms = json.loads(patient.forms_completed) if patient.forms_completed else []
                if form_name not in completed_forms:
                    completed_forms.append(form_name)
                    patient.forms_completed = json.dumps(completed_forms)
                    
                # Update the in-progress forms list (remove this form)
                in_progress = json.loads(patient.forms_in_progress) if patient.forms_in_progress else []
                if form_name in in_progress:
                    in_progress.remove(form_name)
                    patient.forms_in_progress = json.dumps(in_progress)
                
                # Check if the patient has any remaining forms to complete
                # We need to track all required forms here
                from app.forms.routes import get_required_forms_for_patient
                required_forms = get_required_forms_for_patient(patient)
                
                # If all required forms are completed, flag the patient as done
                if set(completed_forms) >= set(required_forms):
                    patient.all_forms_completed = True
                    print(f"All forms completed for patient {patient.id} - marking as complete")
                else:
                    print(f"Patient {patient.id} has completed forms: {completed_forms}, required: {required_forms}")
                
                # Save the patient record
                db.session.add(patient)
        
        # Check if any existing FormResult needs to be updated
        existing_result = FormResult.query.filter_by(
            user_identifier=user_identifier,
            form_name=form_name,
            professional_id=professional_id
        ).first()
        
        if existing_result:
            # Update the existing result
            existing_result.form_data = json.dumps(form_data)
            existing_result.result_data = json.dumps(result_data)
            existing_result.created_at = datetime.now()
            result_id = existing_result.id
        else:
            # Create a new FormResult record
            form_result = FormResult(
                user_identifier=user_identifier,
                form_name=form_name,
                form_data=json.dumps(form_data),
                result_data=json.dumps(result_data),
                professional_id=professional_id,
                created_at=datetime.now()
            )
            db.session.add(form_result)
            result_id = form_result.id
        
        # Add and commit to the database
        db.session.commit()
        
        return True, result_id, None
    except Exception as e:
        # Rollback in case of error
        db.session.rollback()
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
        result = FormResult.query.get(result_id)
        if not result:
            return False, None, 'Resultado não encontrado.'
        
        # Create a clean dictionary with the result data
        clean_result = {
            'id': result.id,
            'user_identifier': result.user_identifier,
            'form_name': result.form_name,
            'professional_id': result.professional_id,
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
            print(f"Error parsing JSON for result {result.id}: {str(e)}")
            return False, None, f"Error parsing JSON: {str(e)}"
            
        return True, clean_result, None
    except Exception as e:
        print(f"Error in get_form_result: {str(e)}")
        return False, None, str(e)


def delete_form_result(result_id, user_id):
    """
    Delete a form result by ID, ensuring the user has permission to do so.
    
    Args:
        result_id (int): The ID of the form result to delete.
        user_id (int): The ID of the user attempting to delete the result.
        
    Returns:
        tuple: (success, error_message) where success is a boolean indicating if the deletion was successful,
               and error_message is a string describing any errors that occurred.
    """
    try:
        # Find the form result
        result = FormResult.query.get(result_id)
        
        # Check if result exists
        if not result:
            return False, "Resultado não encontrado."
        
        # Check if user has permission (is the professional who sent the form)
        if str(user_id) != str(result.professional_id):
            return False, "Você não tem permissão para excluir este resultado."
        
        # Delete the result
        db.session.delete(result)
        db.session.commit()
        
        return True, None
    except Exception as e:
        db.session.rollback()
        print(f"Error in delete_form_result: {str(e)}")
        return False, str(e)


def get_user_form_results(user_identifier, form_name=None, is_professional=True):
    """
    Retrieve all form results for a user, optionally filtered by form name.
    If is_professional is True, returns forms sent by this user as a professional.
    If is_professional is False, returns forms completed by this user.

    Args:
        user_identifier (str): The unique identifier for the user.
        form_name (str, optional): The name of the form to filter by. Defaults to None.
        is_professional (bool, optional): Whether to query as a professional or as a user. Defaults to True.

    Returns:
        tuple: (success, results, error_message) where success is a boolean indicating if the retrieval was successful,
               results is a list of FormResult objects (if successful), and error_message is a string describing any errors.
    """
    try:
        # Use a new session for this query to avoid interference with the main session
        from sqlalchemy.orm import Session
        from sqlalchemy import create_engine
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
            
        # Execute the query with expiring disabled    
        results = query.order_by(FormResult.created_at.desc()).all()
        
        # Extract data to simple dictionaries to avoid SQLAlchemy issues
        clean_results = []
        for result in results:
            # Create a new dict with the result's data
            clean_result = {
                'id': result.id,
                'user_identifier': result.user_identifier,
                'form_name': result.form_name,
                'professional_id': result.professional_id,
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
                print(f"Error parsing JSON for result {result.id}: {str(e)}")
                # Skip results with invalid JSON
                continue
                
            # Add this result to our list
            clean_results.append(clean_result)
        
        # Return success and the cleaned results
        return True, clean_results, None
    except Exception as e:
        print(f"Error in get_user_form_results: {str(e)}")
        return False, None, str(e)