from app.models import UserResponse  # Import the database model
from app import db  # Import the SQLAlchemy instance

def save_response(user_identifier, answers, form_name):
    """
    Save the response data to the database.

    Args:
        user_identifier (str): The unique identifier for the user.
        answers (dict): A dictionary of question IDs and their corresponding answers.
        form_name (str): The name of the form.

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
                answer=str(answer)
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
    if len(answers) != total_questions:
        return False, 'Por favor, responda todas as perguntas.'
    return True, ''