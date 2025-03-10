from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from .utils import save_response, validate_answers  # Import the updated utils functions

def create_form_blueprint(form_name, questions_module):
    form_bp = Blueprint(form_name, __name__, url_prefix=f'/{form_name}')

    @form_bp.route('/')
    def intro():
        """Display the introduction page for the form."""
        # Check for token and prof parameters
        token = request.args.get('token')
        prof_id = request.args.get('prof')
        
        # Only allow access if a token and professional ID are provided
        if not (token and prof_id):
            flash('Acesso não autorizado. Este questionário só pode ser acessado através de um link enviado por um profissional.', 'error')
            return redirect(url_for('main.home'))
        
        # Check if a user is logged in
        if 'user_id' in session:
            logged_in_user_id = str(session['user_id'])
            # If the logged-in user is the professional who sent the form, don't allow access
            if logged_in_user_id == prof_id:
                flash('Você não pode responder a um formulário que você mesmo enviou. Este link deve ser usado pelo paciente.', 'error')
                return redirect(url_for('main.dashboard'))
        
        # Store the professional ID in the session for this form
        session_key = f'{form_name}_professional_id'
        session[session_key] = prof_id
        print(f"Stored professional ID in session: {prof_id} with key {session_key}")
        
        # Verify that the token belongs to a valid patient assigned to this professional
        from app.models import Patient
        patient = Patient.query.filter_by(form_token=token, professional_id=prof_id).first()
        if not patient:
            flash('Link inválido. Por favor, use o link enviado pelo seu profissional.', 'error')
            return redirect(url_for('main.home'))
        
        # When reopening the link, always start at the intro page
        # but keep any previous answers in session for reference
        
        return render_template(
            f'{form_name}/intro.html',
            title=questions_module.TITLE_TEXT,
            description=questions_module.INTRODUCTION_TEXT
        )

    @form_bp.route('/question/<int:question_id>', methods=['GET', 'POST'])
    def question(question_id):
        """Handle individual questions for the form."""
        total_questions = len(questions_module.QUESTIONS)

        # Check for token and prof parameters from multiple sources
        token = request.args.get('token') or request.form.get('token')
        prof_id = request.args.get('prof') or request.form.get('prof')
        
        # Get stored professional ID from session
        session_key = f'{form_name}_professional_id'
        stored_prof_id = session.get(session_key)
        
        # Log parameters for debugging
        print(f"Question route: token={token}, prof_id={prof_id}, stored_prof_id={stored_prof_id}")
        
        # Only allow access if we have a valid professional ID (either from URL, form or session)
        if not (token and (prof_id or stored_prof_id)):
            print("Access unauthorized: Missing token or professional ID")
            flash('Acesso não autorizado. Este questionário só pode ser acessado através de um link enviado por um profissional.', 'error')
            return redirect(url_for('main.home'))
            
        # Use prof_id from URL, form or session
        professional_id = prof_id or stored_prof_id
        
        # Store these values in session for future use
        if professional_id and professional_id != stored_prof_id:
            session[session_key] = professional_id
            print(f"Updated professional_id in session: {professional_id}")
            
        # Check if a user is logged in
        if 'user_id' in session:
            logged_in_user_id = str(session['user_id'])
            # If the logged-in user is the professional who sent the form, don't allow access
            if logged_in_user_id == professional_id:
                flash('Você não pode responder a um formulário que você mesmo enviou. Este link deve ser usado pelo paciente.', 'error')
                return redirect(url_for('main.dashboard'))
        
        # Verify that the token belongs to a valid patient assigned to this professional
        from app.models import Patient
        patient = Patient.query.filter_by(form_token=token, professional_id=professional_id).first()
        if not patient:
            print(f"Invalid link: No patient found with token={token} and professional_id={professional_id}")
            flash('Link inválido. Por favor, use o link enviado pelo seu profissional.', 'error')
            return redirect(url_for('main.home'))

        # Validate question_id
        if question_id < 1 or question_id > total_questions:
            flash('Invalid question ID.', 'error')
            return redirect(url_for(f'{form_name}.intro', prof=professional_id, token=token))

        # Initialize answers in session if not exists
        if f'{form_name}_answers' not in session:
            session[f'{form_name}_answers'] = {}

        if request.method == 'POST':
            print(f"Processing POST for question {question_id} of {total_questions}")
            answer = request.form.get('answer')
            print(f"Answer received: {answer}")

            # Validate the answer
            if not answer:
                flash('Por favor, selecione uma resposta.', 'error')
                # Get prof and token from form if submitted
                prof_id = request.form.get('prof')
                token = request.form.get('token')
                
                # Prepare redirect parameters with token and prof_id
                redirect_params = {'question_id': question_id}
                if prof_id:
                    redirect_params['prof'] = prof_id
                if token:
                    redirect_params['token'] = token
                    
                return redirect(url_for(f'{form_name}.question', **redirect_params))

            # Store the answer in the session
            session[f'{form_name}_answers'][str(question_id)] = int(answer)
            print(f"Answer stored in session: {session[f'{form_name}_answers']}")

            # Get prof and token from form if submitted
            prof_id = request.form.get('prof')
            token = request.form.get('token')
            
            # If last question, go to completion
            if question_id == total_questions:
                print(f"Last question ({question_id}) - preparing to redirect to completion page")
                complete_params = {}
                
                # Ensure we have token and prof_id
                if token:
                    complete_params['token'] = token
                    print(f"Using token from form: {token}")
                elif request.args.get('token'):
                    complete_params['token'] = request.args.get('token')
                    print(f"Using token from args: {request.args.get('token')}")
                
                if prof_id:
                    complete_params['prof'] = prof_id
                    print(f"Using prof_id from form: {prof_id}")
                elif professional_id:
                    complete_params['prof'] = professional_id
                    print(f"Using professional_id: {professional_id}")
                
                print(f"Redirecting to complete page with params: {complete_params}")
                # Save token and prof_id in session as backup
                session['last_form_token'] = complete_params.get('token')
                session['last_prof_id'] = complete_params.get('prof')
                
                # Debug critical values before redirecting
                print(f"CRITICAL DEBUG - Before complete redirect:")
                print(f"Token: {complete_params.get('token')}")
                print(f"Prof ID: {complete_params.get('prof')}")
                print(f"Prof ID from session: {session.get(f'{form_name}_professional_id')}")
                print(f"Form answers in session: {session.get(f'{form_name}_answers')}")
                
                # Ensure we have BOTH token and prof_id before redirecting
                if not (complete_params.get('token') and complete_params.get('prof')):
                    print("WARNING: Missing token or prof_id for complete redirect!")
                    # Try to get them from session if missing from complete_params
                    if not complete_params.get('token') and session.get('last_form_token'):
                        complete_params['token'] = session.get('last_form_token')
                    if not complete_params.get('prof') and session.get(f'{form_name}_professional_id'):
                        complete_params['prof'] = session.get(f'{form_name}_professional_id')
                
                return redirect(url_for(f'{form_name}.complete', **complete_params))
                
            # Prepare redirect parameters for next question
            redirect_params = {'question_id': question_id + 1}
            if prof_id:
                redirect_params['prof'] = prof_id
            if token:
                redirect_params['token'] = token

            # Go to the next question with parameters
            return redirect(url_for(f'{form_name}.question', **redirect_params))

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

    @form_bp.route('/complete', methods=['GET', 'POST'])
    def complete():
        """Handle form completion for the form."""
        # Define total_questions for use in the template and redirect
        total_questions = len(questions_module.QUESTIONS)
        
        # CRITICAL DEBUG INFO
        print("============== COMPLETE ROUTE DEBUG ===============")
        print(f"Request method: {request.method}")
        print(f"Request args: {request.args}")
        print(f"Request form data: {request.form}")
        print(f"Session keys: {list(session.keys())}")
        
        # Check for token and prof parameters from ALL possible sources
        token = request.args.get('token') or request.form.get('token')
        prof_id = request.args.get('prof') or request.form.get('prof')
        
        # Get stored values from session
        session_key = f'{form_name}_professional_id'
        stored_prof_id = session.get(session_key)
        last_token = session.get('last_form_token')
        last_prof_id = session.get('last_prof_id')
        
        print(f"Complete route: token={token}, prof_id={prof_id}")
        print(f"Session data: stored_prof_id={stored_prof_id}, last_token={last_token}, last_prof_id={last_prof_id}")
        
        # Use all available sources for token and prof_id
        token = token or last_token
        prof_id = prof_id or last_prof_id or stored_prof_id
        
        print(f"FINAL token={token}, prof_id={prof_id}")
        
        # Only allow access if we have a valid professional ID (either from URL or session)
        if not (token and prof_id):
            print("Access unauthorized in complete route: Missing token or professional ID")
            flash('Acesso não autorizado. Este questionário só pode ser acessado através de um link enviado por um profissional.', 'error')
            return redirect(url_for('main.home'))
            
        # Use prof_id from all available sources
        professional_id = prof_id
        
        # Check if a user is logged in
        if 'user_id' in session:
            logged_in_user_id = str(session['user_id'])
            # If the logged-in user is the professional who sent the form, don't allow access
            if logged_in_user_id == professional_id:
                flash('Você não pode responder a um formulário que você mesmo enviou. Este link deve ser usado pelo paciente.', 'error')
                return redirect(url_for('main.dashboard'))
        
        # Verify that the token belongs to a valid patient assigned to this professional
        from app.models import Patient
        patient = Patient.query.filter_by(form_token=token, professional_id=professional_id).first()
        if not patient:
            flash('Link inválido. Por favor, use o link enviado pelo seu profissional.', 'error')
            return redirect(url_for('main.home'))
        
        if f'{form_name}_answers' not in session:
            flash('Nenhum questionário foi preenchido.', 'error')
            return redirect(url_for(f'{form_name}.intro', prof=professional_id, token=token))

        answers = session.get(f'{form_name}_answers', {})

        # Validate all questions are answered
        is_valid, error_message = validate_answers(answers, total_questions)
        if not is_valid:
            flash(error_message, 'error')
            return redirect(url_for(f'{form_name}.question', question_id=1))

        # Try to save responses to the database
        # Get token from URL if available
        token = request.args.get('token')
        form_prof_key = f'{form_name}_professional_id'
        professional_id = session.get(form_prof_key) or request.args.get('prof') or session.get('user_id')

        # If we have a token, use it to look up the patient
        from app.models import Patient
        user_identifier = None
        if token and professional_id:
            patient = Patient.query.filter_by(form_token=token, professional_id=professional_id).first()
            if patient and patient.email:
                user_identifier = patient.email
                print(f"Found patient with email: {user_identifier} using token")
            elif patient and patient.name:
                user_identifier = patient.name
                print(f"Found patient with name: {user_identifier} using token")
        
        # No fallback - we must identify the user
        if not user_identifier:
            # Return error if we can't identify the user
            flash('Não foi possível identificar o paciente. Por favor, use o link enviado por email.', 'error')
            return redirect(url_for(f'{form_name}.intro'))
            
        print(f"Professional ID for user response: {professional_id} (from session key: {form_prof_key})")
        success, error = save_response(user_identifier, answers, form_name, professional_id)  # Pass professional_id to save_response

        if not success:
            flash(f'Erro ao salvar respostas: {error}', 'error')
            # When saving fails, keep answers in session and redirect to the last question
            return redirect(url_for(f'{form_name}.question', question_id=total_questions))
            
        # Process responses through scoring module and save form result
        try:
            # Import the scoring module dynamically based on form name
            if form_name == 'form1':
                from app.forms.form1.scoring import process_responses
                from app.forms.utils import save_form_result
                
                # Process responses to get visualization data and scores
                result_data = process_responses(answers)
                
                # Save to FormResult table with the processed data
                # Use the same user_identifier we already determined above
                print(f"Professional ID for form result: {professional_id}")
                save_success, result_id, save_error = save_form_result(
                    user_identifier=user_identifier,
                    form_name=form_name,
                    form_data=answers,
                    result_data=result_data,
                    professional_id=professional_id
                )
                
                if not save_success:
                    print(f"Error saving form result: {save_error}")
                    # We don't flash error here since the responses were already saved successfully
        except Exception as e:
            # Log error but continue - individual responses were already saved
            print(f"Error processing form results: {str(e)}")

        # Clear form answers and professional ID from session after successful form completion
        session.pop(f'{form_name}_answers', None)
        session.pop(f'{form_name}_professional_id', None)  # Clear the professional ID from session
        
        # Extract first name from patient's full name
        first_name = patient.name.split()[0] if patient.name else ""
        
        # Show completion page
        return render_template(f'{form_name}/complete.html', total_questions=total_questions, patient_name=first_name)

    return form_bp
