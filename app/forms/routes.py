from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from .utils import save_response, validate_answers  # Import the updated utils functions

def create_form_blueprint(form_name, questions_module):
    form_bp = Blueprint(form_name, __name__, url_prefix=f'/{form_name}')

    @form_bp.route('/')
    def intro():
        """Display the introduction page for the form."""
        return render_template(
            f'{form_name}/intro.html',
            title=questions_module.TITLE_TEXT,
            description=questions_module.INTRODUCTION_TEXT
        )

    @form_bp.route('/question/<int:question_id>', methods=['GET', 'POST'])
    def question(question_id):
        """Handle individual questions for the form."""
        total_questions = len(questions_module.QUESTIONS)

        # Validate question_id
        if question_id < 1 or question_id > total_questions:
            flash('Invalid question ID.', 'error')
            return redirect(url_for(f'{form_name}.intro'))

        # Initialize answers in session if not exists
        if f'{form_name}_answers' not in session:
            session[f'{form_name}_answers'] = {}

        if request.method == 'POST':
            answer = request.form.get('answer')

            # Validate the answer
            if not answer:
                flash('Por favor, selecione uma resposta.', 'error')
                return redirect(url_for(f'{form_name}.question', question_id=question_id))

            # Store the answer in the session
            session[f'{form_name}_answers'][str(question_id)] = int(answer)

            # If last question, go to completion
            if question_id == total_questions:
                return redirect(url_for(f'{form_name}.complete'))

            # Go to the next question
            return redirect(url_for(f'{form_name}.question', question_id=question_id + 1))

        # For GET request, show the current question
        current_answers = session.get(f'{form_name}_answers', {})
        return render_template(
            f'{form_name}/question.html',
            question_number=question_id,
            question=questions_module.QUESTIONS[question_id - 1],
            total_questions=total_questions,
            current_answer=current_answers.get(str(question_id)),
            prev_question=question_id - 1 if question_id > 1 else None
        )

    @form_bp.route('/complete', methods=['GET'])
    def complete():
        """Handle form completion for the form."""
        if f'{form_name}_answers' not in session:
            flash('Nenhum questionário foi preenchido.', 'error')
            return redirect(url_for(f'{form_name}.intro'))

        answers = session.get(f'{form_name}_answers', {})

        # Validate all questions are answered
        is_valid, error_message = validate_answers(answers, len(questions_module.QUESTIONS))
        if not is_valid:
            flash(error_message, 'error')
            return redirect(url_for(f'{form_name}.question', question_id=1))

        # Save responses to the database
        user_identifier = session.get('user_email', 'anonymous_user')
        success, error = save_response(user_identifier, answers, form_name)  # Pass form_name to save_response

        if not success:
            flash(f'Erro ao salvar respostas: {error}', 'error')
            return redirect(url_for(f'{form_name}.question', question_id=len(answers)))

        # Clear form answers from session after saving
        session.pop(f'{form_name}_answers', None)

        # Show completion page
        return render_template(f'{form_name}/complete.html')

    return form_bp