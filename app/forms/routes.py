from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from .utils import save_response, validate_answers  # Import the updated utils functions
from app import db

def get_required_forms_for_patient(patient):
    """
    Determine which forms are required for a patient.
    
    Args:
        patient (Patient): The patient object
        
    Returns:
        list: List of form names required for this patient
    """
    # Check if patient has specific forms_in_progress already set
    import json
    if patient.forms_in_progress:
        try:
            # Use the forms that were originally selected when the form was sent
            forms = json.loads(patient.forms_in_progress)
            # Ensure we have valid form names
            if forms and all(form in ['form1', 'form2', 'form3', 'form4'] for form in forms):
                return forms
        except json.JSONDecodeError:
            pass
            
    # Default to including all available forms
    return ['form1', 'form2', 'form3', 'form4']

def create_form_blueprint(form_name, questions_module):
    form_bp = Blueprint(form_name, __name__, url_prefix=f'/{form_name}')
    
    @form_bp.route('/view-result/<int:result_id>')
    def view_result(result_id):
        """View detailed results for a completed form."""
        from flask import session, redirect, url_for, flash, render_template
        
        # Check if user is logged in - shared views now use their own route with token
        if 'user_email' not in session or 'user_id' not in session:
            flash('Por favor, faça login para acessar este resultado.', 'error')
            return redirect(url_for('main.login'))
            
        # Verify that the logged-in user has permission to view this result
        user_id = session.get('user_id')
        
        # Get the form result
        from app.forms.utils import get_form_result
        success, result, error = get_form_result(result_id)
        
        if not success:
            flash(f'Erro ao recuperar resultado: {error}', 'error')
            return redirect(url_for('main.dashboard'))
            
        # Check if user has permission to view this result (their own or admin)
        is_admin = session.get('is_admin', False)
        if not is_admin and str(user_id) != result.get('professional_id'):
            flash('Você não tem permissão para acessar este resultado.', 'error')
            return redirect(url_for('main.dashboard'))
            
        # Get the patient information
        from app.models import Patient
        patient = Patient.query.filter_by(email=result['user_identifier']).first()
        
        # Set patient name
        patient_name = patient.name if patient else result['user_identifier']
        
        # Get form-specific template variables based on form name
        # Set form display name based on form type
        if form_name == 'form1':
            form_display_name = 'Escala de Estágios de Mudança'
        elif form_name == 'form2':
            form_display_name = 'Roda da Saúde'
        elif form_name == 'form3':
            form_display_name = 'Rastreamento Metabólico'
        elif form_name == 'form4':
            form_display_name = 'DASS-21'
        else:
            form_display_name = form_name.capitalize()
            
        template_vars = {
            'result': result,
            'patient_name': patient_name,
            'form_name': form_name,
            'form_display_name': form_display_name,
            'form_data': result['form_data'] if result['form_data'] else {}
        }
        
        # Handle form-specific processing
        if form_name == 'form1':
            # Import scoring module and questions for URICA
            from app.forms.form1.questions import QUESTIONS
            from app.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
            
            # Recalculate scores with the latest algorithm
            if result['form_data']:
                latest_result_data = process_responses(result['form_data'])
                score_data = latest_result_data['scores']
                
                # Add form1-specific variables including chart data
                template_vars.update({
                    'questions': QUESTIONS,
                    'score_data': score_data,
                    'subscale_mapping': QUESTION_MAPPING,
                    'omit_questions': OMIT_QUESTIONS,
                    'bar_chart_data': latest_result_data.get('bar_chart', '{}'),
                    'radar_chart_data': latest_result_data.get('radar_chart', '{}')
                })
                
        elif form_name == 'form2':
            # Import questions for Roda da Saúde
            from app.forms.form2.questions import QUESTIONS
            template_vars['questions'] = QUESTIONS
            
        elif form_name == 'form3':
            # Import questions for Rastreamento Metabólico
            from app.forms.form3.questions import QUESTIONS
            template_vars['questions'] = QUESTIONS
            
        elif form_name == 'form4':
            # Import questions for DASS-21
            from app.forms.form4.questions import QUESTIONS
            template_vars['questions'] = QUESTIONS
            
        # Add or generate share URL if user has permission (professional or admin)
        from app.models import FormResult
        import secrets
        
        form_result = FormResult.query.get(result_id)
        if form_result:
            # Check if current user is the professional or an admin
            is_professional = str(user_id) == result.get('professional_id')
            is_admin = session.get('is_admin', False)
            
            # If user has permission, ensure a share token exists
            if is_professional or is_admin:
                # Generate a token if one doesn't exist
                if not form_result.share_token:
                    form_result.share_token = secrets.token_urlsafe(24)
                    db.session.add(form_result)
                    db.session.commit()
                
                # Add share URL to template variables
                from flask import url_for
                share_url = url_for('main.shared_result', token=form_result.share_token, _external=True)
                template_vars['share_url'] = share_url

        # Get patient email if available
        if patient:
            template_vars['patient_email'] = patient.email
            
        # Determine if this is a shared view
        is_shared_view = session.get('is_shared_view', False)
        if is_shared_view:
            session.pop('is_shared_view', None)  # Clear it after using
            template_vars['is_shared_view'] = True
        
        # Return the form-specific result template
        return render_template(f'{form_name}/view_result.html', **template_vars)

    @form_bp.route('/')
    @form_bp.route('/continue')
    def intro():
        """Display the introduction page for the form or redirect to the last question."""
        # Check for token and prof parameters
        token = request.args.get('token')
        prof_id = request.args.get('prof')
        reset_state = request.args.get('reset', 'false') == 'true'
        
        print(f"Accessing intro route for {form_name} with token={token}, prof_id={prof_id}, reset={reset_state}")
        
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
        
        # Clear form answers when coming back from first question to intro
        # This prevents the loop issue when clicking "voltar" on the first question
        if reset_state or request.referrer and '/question/1' in request.referrer:
            answers_key = f'{form_name}_answers'
            if answers_key in session:
                print(f"Clearing form answers in session for {form_name} when returning to intro")
                session.pop(answers_key, None)
        
        # Verify that the token belongs to a valid patient assigned to this professional
        from app.models import Patient
        import json
        patient = Patient.query.filter_by(form_token=token, professional_id=prof_id).first()
        if not patient:
            flash('Link inválido. Por favor, use o link enviado pelo seu profissional.', 'error')
            return redirect(url_for('main.home'))

        # Check if this form was already completed by the patient
        completed_forms = json.loads(patient.forms_completed) if patient.forms_completed else []
        required_forms = get_required_forms_for_patient(patient)
        
        # If form is already completed, check if it's part of an incomplete sequence
        if form_name in completed_forms:
            print(f"Form {form_name} was already completed by patient {patient.id}. Checking sequence state.")
            
            # Check if this form is part of a multi-form sequence
            if len(required_forms) > 1 and form_name in required_forms:
                form_idx = required_forms.index(form_name)
                
                # If there are more forms after this one
                if form_idx < len(required_forms) - 1:
                    next_form = required_forms[form_idx + 1]
                    
                    # Check if next form is not completed yet
                    if next_form not in completed_forms:
                        # Create/update the form sequence in session
                        session['form_sequence'] = required_forms
                        session['current_form_index'] = form_idx
                        
                        # Check if the next form already has some progress
                        next_form_answers_key = f'{next_form}_answers'
                        if next_form_answers_key in session and session[next_form_answers_key]:
                            next_form_answers = session[next_form_answers_key]
                            # Find the highest question answered to continue where user left off
                            highest_question = 0
                            for question_id in next_form_answers.keys():
                                try:
                                    q_id = int(question_id)
                                    if q_id > highest_question:
                                        highest_question = q_id
                                except ValueError:
                                    continue
                            
                            if highest_question > 0:
                                # If user has started the next form, redirect there
                                print(f"Found existing progress for {next_form}. Redirecting to question {highest_question}")
                                return redirect(url_for(f'{next_form}.question', question_id=highest_question, prof=prof_id, token=token))
                        
                        # If no progress on next form, redirect directly to the next form
                        print(f"Form {form_name} is complete but part of an incomplete sequence. Redirecting to next form.")
                        return redirect(url_for(f'{next_form}.intro', prof=prof_id, token=token))
            
            # Try to find any uncompleted form in the required forms
            for next_form in required_forms:
                if next_form not in completed_forms:
                    print(f"Form {form_name} is complete, but found uncompleted form {next_form}. Redirecting there.")
                    session['form_sequence'] = required_forms
                    session['current_form_index'] = required_forms.index(next_form) - 1  # Set to previous form
                    return redirect(url_for(f'{next_form}.intro', prof=prof_id, token=token))
            
            # If not part of a sequence or no more forms to complete, show "already completed" message
            print(f"Form {form_name} is complete and all forms in sequence are complete.")
            flash(f'Você já completou este formulário anteriormente. Não é possível refazê-lo.', 'info')
            return redirect(url_for('main.home'))

        # Initialize the in-progress forms for this patient if not already set
        if not patient.forms_in_progress:
            patient.forms_in_progress = json.dumps(required_forms)
            db.session.add(patient)
            db.session.commit()
        
        # Add this form to in-progress if it's not already there
        in_progress = json.loads(patient.forms_in_progress) if patient.forms_in_progress else []
        if form_name not in in_progress and form_name not in completed_forms:
            in_progress.append(form_name)
            patient.forms_in_progress = json.dumps(in_progress)
            db.session.add(patient)
            db.session.commit()
        
        # Check if form_sequence doesn't exist but needs to be created for this patient
        if 'form_sequence' not in session:
            # Check if this patient has specific forms to complete or just a single form
            if token and prof_id:
                # Check if the current form is in the required forms
                if form_name in required_forms:
                    # Use the full sequence
                    session['form_sequence'] = required_forms
                else:
                    # If not in required forms, this form was sent individually
                    session['form_sequence'] = [form_name]
                
                session['current_form_index'] = required_forms.index(form_name) if form_name in required_forms else 0
                print(f"Created new sequence with order: {session['form_sequence']}, index: {session['current_form_index']}")
            else:
                # Default to just this form if we can't determine what's required
                session['form_sequence'] = [form_name]
                session['current_form_index'] = 0
                print(f"Created single-form sequence for {form_name}")

        # If sequence exists, make sure current form is reflected in current_form_index
        form_sequence = session.get('form_sequence', [])
        if form_name in form_sequence:
            session['current_form_index'] = form_sequence.index(form_name)
            print(f"Updated current_form_index to {session['current_form_index']} for {form_name} in {form_sequence}")
        else:
            # If form not in sequence (unusual case), add it
            form_sequence.append(form_name)
            session['form_sequence'] = form_sequence
            session['current_form_index'] = len(form_sequence) - 1
            print(f"Added {form_name} to sequence as it was missing")
        
        # Debug current sequence state
        print(f"Current form sequence state: {session.get('form_sequence')}, index: {session.get('current_form_index')}")

        # Check if user has started this form already (answers exist in localStorage)
        # This is done client-side since localStorage isn't accessible server-side
        # But we can check if form answers exist in session as a fallback
        if f'{form_name}_answers' in session and session[f'{form_name}_answers']:
            # Find the highest question number answered
            highest_question = 0
            for question_id in session[f'{form_name}_answers'].keys():
                try:
                    q_id = int(question_id)
                    if q_id > highest_question:
                        highest_question = q_id
                except ValueError:
                    continue
            
            if highest_question > 0:
                # If user has started the form, redirect to the last answered question
                # Instead of going to the next unanswered question
                next_question = highest_question
                print(f"Found existing progress for {form_name}. Redirecting to question {next_question}")
                return redirect(url_for(f'{form_name}.question', question_id=next_question, prof=prof_id, token=token))
        
        # Get form styling attributes from questions_module if available
        form_attributes = {
            'title': questions_module.TITLE_TEXT,
            'description': questions_module.INTRODUCTION_TEXT,
            'form_name': form_name,
        }

        # Add optional styling attributes if they exist in the questions module
        if hasattr(questions_module, 'PRIMARY_COLOR'):
            form_attributes['primary_color'] = questions_module.PRIMARY_COLOR
        if hasattr(questions_module, 'HOVER_COLOR'):
            form_attributes['hover_color'] = questions_module.HOVER_COLOR
        if hasattr(questions_module, 'FOCUS_COLOR'):
            form_attributes['focus_color'] = questions_module.FOCUS_COLOR
        if hasattr(questions_module, 'COMPLETION_TIME'):
            form_attributes['completion_time'] = questions_module.COMPLETION_TIME
        
        # If no existing progress, show the intro page
        return render_template(
            'forms/intro.html',
            **form_attributes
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
            
        # Check if this form was already completed by the patient
        import json
        completed_forms = json.loads(patient.forms_completed) if patient.forms_completed else []
        is_completed = form_name in completed_forms
        
        if is_completed:
            # Check if this form is part of a multi-form sequence
            required_forms = get_required_forms_for_patient(patient)
            if len(required_forms) > 1 and form_name in required_forms:
                form_idx = required_forms.index(form_name)
                
                # If there are more forms after this one
                if form_idx < len(required_forms) - 1:
                    next_form = required_forms[form_idx + 1]
                    
                    # Check if next form is not completed yet
                    if next_form not in completed_forms:
                        # Create/update the form sequence in session
                        session['form_sequence'] = required_forms
                        session['current_form_index'] = form_idx
                        
                        # Check if the next form already has some progress
                        next_form_answers_key = f'{next_form}_answers'
                        if next_form_answers_key in session and session[next_form_answers_key]:
                            next_form_answers = session[next_form_answers_key]
                            # Find the highest question answered to continue where user left off
                            highest_question = 0
                            for question_id in next_form_answers.keys():
                                try:
                                    q_id = int(question_id)
                                    if q_id > highest_question:
                                        highest_question = q_id
                                except ValueError:
                                    continue
                            
                            if highest_question > 0:
                                # If user has started the next form, redirect there
                                print(f"Found existing progress for {next_form}. Redirecting to question {highest_question}")
                                return redirect(url_for(f'{next_form}.question', question_id=highest_question, prof=professional_id, token=token))
                        
                        # If no progress on next form, redirect directly to next form
                        print(f"Form {form_name} is complete but part of an incomplete sequence. Redirecting to next form.")
                        return redirect(url_for(f'{next_form}.intro', prof=professional_id, token=token))
            
            # Try to find any uncompleted form in the required forms
            for next_form in required_forms:
                if next_form not in completed_forms:
                    print(f"Form {form_name} is complete, but found uncompleted form {next_form}. Redirecting there.")
                    session['form_sequence'] = required_forms
                    session['current_form_index'] = required_forms.index(next_form) - 1  # Set to previous form
                    return redirect(url_for(f'{next_form}.intro', prof=professional_id, token=token))
            
            # If not part of a sequence or no more forms to complete, show message
            print(f"Form {form_name} was already completed. Redirecting to home.")
            flash(f'Você já completou este formulário anteriormente. Não é possível refazê-lo.', 'info')
            return redirect(url_for('main.home'))
            
        # Check if this is a new token (a new form link)
        if 'last_token' in session and session['last_token'] != token:
            # This is a new token (new form link) - reset everything
            print(f"New token detected in question route. Redirecting to intro page to reset form state.")
            # Redirect to intro page where the reset logic will happen
            return redirect(url_for(f'{form_name}.intro', prof=professional_id, token=token))
        elif 'last_token' not in session:
            # First time seeing any token, store it
            session['last_token'] = token

        # Validate question_id
        if question_id < 1 or question_id > total_questions:
            flash('Invalid question ID.', 'error')
            return redirect(url_for(f'{form_name}.intro', prof=professional_id, token=token))

        # Initialize answers in session if not exists
        if f'{form_name}_answers' not in session:
            session[f'{form_name}_answers'] = {}

        # Check for AJAX sync_answers request
        if request.method == 'POST' and request.form.get('action') == 'sync_answers':
            # This is a background AJAX request to sync localStorage answers with session
            try:
                # Get answers from the request
                import json
                answers_json = request.form.get('answers', '{}')
                answers_dict = json.loads(answers_json)
                
                # Update session with the synced answers
                session[f'{form_name}_answers'] = answers_dict
                print(f"Synced answers from client: {answers_dict}")
                
                # Return success response for AJAX
                return {'success': True}, 200
            except Exception as e:
                print(f"Error syncing answers: {str(e)}")
                # Return error response for AJAX
                return {'error': str(e)}, 400
        
        if request.method == 'POST' and request.form.get('action') != 'sync_answers':
            print(f"Processing POST for question {question_id} of {total_questions}")
            
            # Double-check if form was already completed
            if is_completed:
                flash('Este formulário já foi completado anteriormente. Você não pode modificar suas respostas.', 'warning')
                return redirect(url_for('main.home'))
            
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

        # Get form styling attributes from questions_module if available
        form_attributes = {
            'question_number': question_id,
            'question': questions_module.QUESTIONS[question_id - 1],
            'total_questions': total_questions,
            'current_answer': session.get(f'{form_name}_answers', {}).get(str(question_id)),
            'prev_question': question_id - 1 if question_id > 1 else None,
            'form_name': form_name,
            'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
            'first_question': question_id == 1  # Explicitly flag first question for template
        }

        # Add optional styling attributes if they exist in the questions module
        if hasattr(questions_module, 'PRIMARY_COLOR'):
            form_attributes['primary_color'] = questions_module.PRIMARY_COLOR
        if hasattr(questions_module, 'HOVER_COLOR'):
            form_attributes['hover_color'] = questions_module.HOVER_COLOR
        if hasattr(questions_module, 'FOCUS_COLOR'):
            form_attributes['focus_color'] = questions_module.FOCUS_COLOR
        if hasattr(questions_module, 'SCALE_LEFT'):
            form_attributes['scale_left'] = questions_module.SCALE_LEFT
        if hasattr(questions_module, 'SCALE_RIGHT'):
            form_attributes['scale_right'] = questions_module.SCALE_RIGHT
            
        # For GET request, show the current question
        return render_template(
            'forms/question.html',
            **form_attributes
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
        
        # Get patient's completed forms
        import json
        completed_forms = json.loads(patient.forms_completed) if patient.forms_completed else []
        is_completed = form_name in completed_forms
        
        # Check if this is a new token (a new form link)
        if 'last_token' in session and session['last_token'] != token:
            # This is a new token (new form link) - reset everything
            print(f"New token detected in complete route. Redirecting to intro page to reset form state.")
            # Redirect to intro page where the reset logic will happen
            return redirect(url_for(f'{form_name}.intro', prof=professional_id, token=token))
        elif 'last_token' not in session:
            # First time seeing any token, store it
            session['last_token'] = token
        
        # Get form sequence and current index - critically important for handling page refreshes
        form_sequence = session.get('form_sequence', [])
        current_form_index = session.get('current_form_index', 0)
        
        print(f"Sequence state: sequence={form_sequence}, index={current_form_index}")
        
        # Special case: If accessing the completion page directly after completion
        # This is the ONLY case where we let users see the completion page again
        # (allows users to continue their flow if they refresh the page mid-sequence)
        if is_completed and request.method == 'GET':
            print(f"Detected refresh on completion page. Checking sequence state.")
            
            # First, get the required forms for this patient
            required_forms = get_required_forms_for_patient(patient)
            
            # Check if there's a form sequence in session
            if form_sequence:
                # Only allow returning to the completion page if this form is in the sequence
                if form_name in form_sequence:
                    form_idx = form_sequence.index(form_name)
                    
                    # Find the next uncompleted form in the sequence
                    next_form = None
                    next_form_idx = -1
                    
                    for i in range(form_idx + 1, len(form_sequence)):
                        if form_sequence[i] not in completed_forms:
                            next_form = form_sequence[i]
                            next_form_idx = i
                            break
                    
                    # If we found an uncompleted next form
                    if next_form:
                        # Get display name of next form
                        if next_form == 'form1':
                            next_form_name = 'Escala de Estágios de Mudança'
                        elif next_form == 'form2':
                            next_form_name = 'Roda da Saúde'
                        elif next_form == 'form3':
                            next_form_name = 'Rastreamento Metabólico'
                        elif next_form == 'form4':
                            next_form_name = 'DASS-21'
                        else:
                            next_form_name = next_form.capitalize()
                        
                        # Create URL for next form
                        next_form_url = url_for(f'{next_form}.intro', prof=professional_id, token=token)
                        
                        # Extract first name from patient's full name
                        first_name = patient.name.split()[0] if patient.name else ""
                        
                        # Calculate progress indicators
                        total_forms = len(form_sequence)
                        current_form_number = form_idx + 1
                        progress_text = f"{current_form_number}/{total_forms}"
                        circle_circumference = 166
                        stroke_dashoffset = circle_circumference - (circle_circumference * (current_form_number / total_forms))
                        
                        # Prepare template attributes
                        form_attributes = {
                            'total_questions': total_questions,
                            'patient_name': first_name,
                            'form_name': form_name,
                            'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                            'next_form': next_form,
                            'next_form_url': next_form_url,
                            'next_form_name': next_form_name,
                            'progress_text': progress_text,
                            'total_forms': total_forms,
                            'current_form_number': current_form_number,
                            'stroke_dashoffset': stroke_dashoffset,
                            'is_final_submission': False
                        }
                        
                        # Add optional styling attributes if they exist
                        if hasattr(questions_module, 'PRIMARY_COLOR'):
                            form_attributes['primary_color'] = questions_module.PRIMARY_COLOR
                        if hasattr(questions_module, 'HOVER_COLOR'):
                            form_attributes['hover_color'] = questions_module.HOVER_COLOR
                        if hasattr(questions_module, 'FOCUS_COLOR'):
                            form_attributes['focus_color'] = questions_module.FOCUS_COLOR
                        if hasattr(questions_module, 'THANK_YOU_MESSAGE'):
                            form_attributes['thank_you_message'] = questions_module.THANK_YOU_MESSAGE
                        
                        print(f"Showing completion page with next form button: next_form={next_form}, next_url={next_form_url}")
                        # Update current index to the previous form (to handle navigation correctly)
                        session['current_form_index'] = form_idx
                        return render_template('forms/complete.html', **form_attributes)
            
            # If no form sequence in session, try to reconstruct it
            if len(required_forms) > 1 and form_name in required_forms:
                # Find next uncompleted form
                next_form = None
                form_idx = required_forms.index(form_name)
                
                # Look for uncompleted forms in order
                for i in range(form_idx + 1, len(required_forms)):
                    if required_forms[i] not in completed_forms:
                        next_form = required_forms[i]
                        break
                
                # If we found an uncompleted next form
                if next_form:
                    # Create a form sequence in session
                    session['form_sequence'] = required_forms
                    session['current_form_index'] = form_idx
                    
                    # Get display name of next form
                    if next_form == 'form1':
                        next_form_name = 'Escala de Estágios de Mudança'
                    elif next_form == 'form2':
                        next_form_name = 'Roda da Saúde'
                    elif next_form == 'form3':
                        next_form_name = 'Rastreamento Metabólico'
                    elif next_form == 'form4':
                        next_form_name = 'DASS-21'
                    else:
                        next_form_name = next_form.capitalize()
                    
                    # Create URL for next form
                    next_form_url = url_for(f'{next_form}.intro', prof=professional_id, token=token)
                    
                    # Extract first name from patient's full name
                    first_name = patient.name.split()[0] if patient.name else ""
                    
                    # Calculate progress indicators
                    total_forms = len(required_forms)
                    current_form_number = form_idx + 1
                    progress_text = f"{current_form_number}/{total_forms}"
                    circle_circumference = 166
                    stroke_dashoffset = circle_circumference - (circle_circumference * (current_form_number / total_forms))
                    
                    # Prepare template attributes
                    form_attributes = {
                        'total_questions': total_questions,
                        'patient_name': first_name,
                        'form_name': form_name,
                        'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
                        'next_form': next_form,
                        'next_form_url': next_form_url,
                        'next_form_name': next_form_name,
                        'progress_text': progress_text,
                        'total_forms': total_forms,
                        'current_form_number': current_form_number,
                        'stroke_dashoffset': stroke_dashoffset,
                        'is_final_submission': False
                    }
                    
                    # Add optional styling attributes if they exist
                    if hasattr(questions_module, 'PRIMARY_COLOR'):
                        form_attributes['primary_color'] = questions_module.PRIMARY_COLOR
                    if hasattr(questions_module, 'HOVER_COLOR'):
                        form_attributes['hover_color'] = questions_module.HOVER_COLOR
                    if hasattr(questions_module, 'FOCUS_COLOR'):
                        form_attributes['focus_color'] = questions_module.FOCUS_COLOR
                    if hasattr(questions_module, 'THANK_YOU_MESSAGE'):
                        form_attributes['thank_you_message'] = questions_module.THANK_YOU_MESSAGE
                    
                    print(f"Reconstructed sequence state. Showing completion page with next form button: next_form={next_form}, next_url={next_form_url}")
                    return render_template('forms/complete.html', **form_attributes)
            
            # Check if we can find any uncompleted forms in the required forms
            for next_form in required_forms:
                if next_form not in completed_forms and next_form != form_name:
                    print(f"Form {form_name} is complete, but found uncompleted form {next_form}. Redirecting there.")
                    session['form_sequence'] = required_forms
                    session['current_form_index'] = required_forms.index(next_form) - 1  # Set to previous form
                    return redirect(url_for(f'{next_form}.intro', prof=professional_id, token=token))
            
            # If sequence doesn't exist or no more forms, or form not in sequence, show "already completed"
            print(f"Form {form_name} already completed, not at a valid sequence point")
            flash(f'Você já completou este formulário anteriormente. Não é possível refazê-lo.', 'info')
            return redirect(url_for('main.home'))
        
        # For normal flow (not a refresh case), if form is already completed, show message
        elif is_completed:
            print(f"Form {form_name} was already completed. Redirecting to home.")
            flash(f'Você já completou este formulário anteriormente. Não é possível refazê-lo.', 'info')
            return redirect(url_for('main.home'))
        
        # Check for form answers in session
        if f'{form_name}_answers' not in session:
            # Check if this form is already completed in the database - if so, redirect to the next form
            if form_name in completed_forms:
                # Get required forms and check if this is part of a multi-form sequence
                required_forms = get_required_forms_for_patient(patient)
                is_part_of_sequence = len(required_forms) > 1 and form_name in required_forms
                
                # Check if there are forms after this one to complete
                if is_part_of_sequence:
                    current_form_idx = required_forms.index(form_name)
                    for i in range(current_form_idx + 1, len(required_forms)):
                        next_form = required_forms[i]
                        if next_form not in completed_forms:
                            # Redirect to the next uncompleted form
                            print(f"Form {form_name} already completed, redirecting to next: {next_form}")
                            return redirect(url_for(f'{next_form}.intro', prof=professional_id, token=token))
            
            # If not completed or no next form, show error
            flash('Nenhum questionário foi preenchido.', 'error')
            return redirect(url_for(f'{form_name}.intro', prof=professional_id, token=token))

        answers = session.get(f'{form_name}_answers', {})

        # Validate all questions are answered
        is_valid, error_message = validate_answers(answers, total_questions)
        if not is_valid:
            flash(error_message, 'error')
            return redirect(url_for(f'{form_name}.question', question_id=1))
            
        # Debug info
        print(f"Complete route debug - form_sequence: {form_sequence}, current_form_index: {current_form_index}")
        
        # Lookup the patient's identifier
        user_identifier = None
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
        
        next_form = None
        next_form_url = None
        next_form_name = None
        is_last_form_in_sequence = False
        
        # Check if this is the last form in the sequence or we have no sequence
        if not form_sequence or current_form_index >= len(form_sequence) - 1:
            is_last_form_in_sequence = True
            # Explicitly reset next form variables to None for the last form
            next_form = None
            next_form_url = None
            next_form_name = None
            print("This is the last form in the sequence. Will process final submission.")
        
        # If this is the last form, process all forms and mark them as completed
        all_form_answers = {}
        all_form_results = {}
        
        if is_last_form_in_sequence:
            # Process all forms that have answers in session
            all_forms_to_process = form_sequence if form_sequence else [form_name]
            print(f"Processing final submission for forms: {all_forms_to_process}")
            
            for form_to_process in all_forms_to_process:
                # Check if we have answers for this form
                form_answers_key = f'{form_to_process}_answers'
                if form_answers_key in session and session[form_answers_key]:
                    current_form_answers = session[form_answers_key]
                    all_form_answers[form_to_process] = current_form_answers
                    
                    # Save responses for this form
                    print(f"Saving responses for {form_to_process}")
                    success, error = save_response(user_identifier, current_form_answers, form_to_process, professional_id)
                    
                    if not success:
                        flash(f'Erro ao salvar respostas para {form_to_process}: {error}', 'error')
                        # When saving fails, keep answers in session and redirect to the form
                        return redirect(url_for(f'{form_to_process}.question', question_id=1))
                        
                    # Process responses through scoring module and save form result
                    try:
                        # Import dynamically scoring module based on form name
                        import importlib
                        scoring_module = importlib.import_module(f'app.forms.{form_to_process}.scoring')
                        from app.forms.utils import save_form_result
                        
                        # Process responses to get visualization data and scores
                        result_data = scoring_module.process_responses(current_form_answers)
                        all_form_results[form_to_process] = result_data
                        
                        # Save to FormResult table with the processed data
                        save_success, result_id, save_error = save_form_result(
                            user_identifier=user_identifier,
                            form_name=form_to_process,
                            form_data=current_form_answers,
                            result_data=result_data,
                            professional_id=professional_id,
                            token=token
                        )
                        
                        if not save_success:
                            print(f"Error saving form result for {form_to_process}: {save_error}")
                    except Exception as e:
                        # Log error but continue
                        print(f"Error processing form results for {form_to_process}: {str(e)}")
                    
                    # Mark the form as completed in Patient's record
                    completed_forms = json.loads(patient.forms_completed) if patient.forms_completed else []
                    if form_to_process not in completed_forms:
                        completed_forms.append(form_to_process)
                        patient.forms_completed = json.dumps(completed_forms)
                        
                        # Remove from in_progress
                        in_progress = json.loads(patient.forms_in_progress) if patient.forms_in_progress else []
                        if form_to_process in in_progress:
                            in_progress.remove(form_to_process)
                            patient.forms_in_progress = json.dumps(in_progress)
                        
                        db.session.add(patient)
                        db.session.commit()
                        print(f"Marked {form_to_process} as completed for patient {patient.id}")
                    
                    # Clear this form's answers from session
                    session.pop(form_answers_key, None)
            
            # Now that all forms are processed, clear the sequence data
            if form_sequence:
                session.pop('form_sequence', None)
                session.pop('current_form_index', None)
                
        # If not the last form, just show completion for current form and set up next one
        else:
            # There is a next form in the sequence
            current_form_index += 1
            session['current_form_index'] = current_form_index
            next_form = form_sequence[current_form_index]
            
            # Get the display name of the next form
            if next_form == 'form1':
                next_form_name = 'Escala de Estágios de Mudança'
            elif next_form == 'form2':
                next_form_name = 'Roda da Saúde'
            elif next_form == 'form3':
                next_form_name = 'Rastreamento Metabólico'
            elif next_form == 'form4':
                next_form_name = 'DASS-21'
            else:
                next_form_name = next_form.capitalize()
                
            # Create URL for the next form
            next_form_url = url_for(f'{next_form}.intro', prof=professional_id, token=token)
            print(f"Next form in sequence: {next_form} at index {current_form_index}, URL: {next_form_url}")
            
            # Don't save the current form results - will be done at the end of all forms
            print(f"Not saving results for {form_name} yet - will be saved at final form submission")
            
            # But DO mark the form as completed in database to handle refresh cases correctly
            if form_name not in completed_forms:
                completed_forms.append(form_name)
                patient.forms_completed = json.dumps(completed_forms)
                db.session.add(patient)
                db.session.commit()
                print(f"Marked {form_name} as completed in database for refresh handling")

        # Dynamic progress calculation based on actual form sequence
        # Get the actual form sequence or create a single-item list if none exists
        actual_form_sequence = form_sequence if form_sequence else [form_name]
        
        # Get total forms from the actual sequence length
        total_forms = len(actual_form_sequence)
        
        # For complete page, explicitly force current_form_number to match the form being completed
        # This ensures accurate display on the progress indicator
        if form_name in actual_form_sequence:
            current_form_number = actual_form_sequence.index(form_name) + 1
        else:
            # Fallback for unexpected cases
            current_form_number = 1
            
        # Adjust progress for multi-form sequences
        # This ensures the completion page always shows the correct progress for the just-completed form
        if not is_last_form_in_sequence and form_sequence and 'current_form_index' in session:
            # In the case where we're showing the completion page for a form in a sequence,
            # use the current_form_index from session, not the next one
            form_idx = session.get('current_form_index', 0)
            if form_idx < current_form_index:  # If we haven't yet advanced the index
                current_form_number = form_idx + 1
                print(f"Adjusted progress to show form {current_form_number} of {total_forms}")

        # Calculate text and visual indicators
        progress_text = f"{current_form_number}/{total_forms}"
        progress_percent = (current_form_number / total_forms) * 100
        circle_circumference = 166
        stroke_dashoffset = circle_circumference - (circle_circumference * (current_form_number / total_forms))

        print(f"FINAL PROGRESS VALUES: form={form_name}, number={current_form_number}, total={total_forms}")
        print(f"Progress text will show: {progress_text}")
        print(f"Circle offset: {stroke_dashoffset}")
        print("=============================================================\n\n")
        
        # Make sure we have the token stored in session for comparison with future form links
        if token and 'last_token' not in session:
            session['last_token'] = token
        
        # Extract first name from patient's full name
        first_name = patient.name.split()[0] if patient.name else ""
        
        # Get form styling attributes from questions_module if available
        form_attributes = {
            'total_questions': total_questions,
            'patient_name': first_name,
            'form_name': form_name,
            'title': getattr(questions_module, 'TITLE_TEXT', f'Formulário {form_name.capitalize()}'),
            'next_form': next_form,
            'next_form_url': next_form_url,
            'next_form_name': next_form_name,
            'progress_percent': progress_percent,
            'progress_text': progress_text,
            'total_forms': total_forms,
            'current_form_number': current_form_number,
            'stroke_dashoffset': stroke_dashoffset,
            'is_final_submission': is_last_form_in_sequence
        }

        # Add optional styling attributes if they exist in the questions module
        if hasattr(questions_module, 'PRIMARY_COLOR'):
            form_attributes['primary_color'] = questions_module.PRIMARY_COLOR
        if hasattr(questions_module, 'HOVER_COLOR'):
            form_attributes['hover_color'] = questions_module.HOVER_COLOR
        if hasattr(questions_module, 'FOCUS_COLOR'):
            form_attributes['focus_color'] = questions_module.FOCUS_COLOR
        if hasattr(questions_module, 'THANK_YOU_MESSAGE'):
            form_attributes['thank_you_message'] = questions_module.THANK_YOU_MESSAGE
        
        # Show completion page
        return render_template(
            'forms/complete.html',
            **form_attributes
        )

    return form_bp