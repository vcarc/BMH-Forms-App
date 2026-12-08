from flask import render_template, request, redirect, url_for, session, flash, current_app
from markupsafe import Markup
from app.logging_config import UNEXPECTED_ERROR, describe_error
from app.services.form_status_service import FORMS_NOT_CREATED
from app import db
from app.models import Patient, FormResult
from app.blueprints.forms_management import bp
from app.blueprints.forms_management.utils import is_email_configured, get_form_info, send_forms_email
from app.blueprints.auth.utils import sanitize_input, validate_email_format, validate_name_format
from app.services.cache_management_service import CacheManagementService
# SimpleFormStateManager removed - using FormStatusService instead
import json
import secrets
from datetime import datetime

@bp.route('/', methods=['GET', 'POST'])
def index():
    """Handle form selection and sending."""
    if 'user_email' not in session or 'user_id' not in session:
        flash('Por favor, faça login para acessar esta página.', 'error')
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    user_email = session['user_email']
    professional_name = session.get('full_name', '')

    if request.method == 'POST':
        # Get form submission type
        form_type = request.form.get('form_type', 'existing_patient')
        selected_forms = request.form.getlist('forms')
        force_resend = request.form.get('force_resend') == 'true'
        
        # Debug: Print raw form data and form order
        # print(f"DEBUG: Raw form data: {dict(request.form)}")
        # print(f"DEBUG: Selected forms: {selected_forms}, count: {len(selected_forms)}")
        # print(f"DEBUG: Form order received: {selected_forms}")
        # print(f"DEBUG: Force resend: {force_resend}")
        # print(f"DEBUG: Form type: {form_type}")
        
        # Handle both types of patient email sources
        if form_type == 'existing_patient':
            recipient_email_raw = request.form.get('recipient_email', '')
            
            # Validate and sanitize email
            email_validation = validate_email_format(recipient_email_raw)
            if not email_validation['valid']:
                flash(email_validation['message'], 'error')
                return redirect(url_for('forms_management.index'))
            
            recipient_email = email_validation['email']
            
            # Find patient in existing patients
            patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()
            if not patient:
                flash('Paciente não encontrado.', 'error')
                return redirect(url_for('forms_management.index'))
            patient_name = sanitize_input(patient.name, max_length=100)
        else:  # new_patient
            recipient_email_raw = request.form.get('patient_email', '')
            patient_name_raw = request.form.get('patient_name', '')
            
            # Validate and sanitize email
            email_validation = validate_email_format(recipient_email_raw)
            if not email_validation['valid']:
                flash(email_validation['message'], 'error')
                return redirect(url_for('forms_management.index'))
            
            recipient_email = email_validation['email']
            
            # Validate and sanitize patient name
            name_validation = validate_name_format(patient_name_raw)
            if not name_validation['valid']:
                flash(name_validation['message'], 'error')
                return redirect(url_for('forms_management.index'))
            
            patient_name = name_validation['name']
            
            patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()

        # For new patients, create a Patient record BEFORE processing forms
        if form_type == 'new_patient' and not patient:
            try:
                # Create new patient record
                patient = Patient(
                    name=patient_name,
                    email=recipient_email,
                    professional_id=user_id
                )
                db.session.add(patient)
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                current_app.logger.error('Error registering patient: %s', describe_error(e))
                flash('Não foi possível cadastrar o paciente. Tente novamente.', 'error')
                return redirect(url_for('forms_management.index'))

        # Debug: Print patient information after lookup
        # print(f"DEBUG: Patient: {patient_name}, Email: {recipient_email}")
        # print(f"DEBUG: Professional: {professional_name}, ID: {user_id}")

        if not selected_forms or not recipient_email:
            flash('Por favor, selecione pelo menos um formulário e informe um e-mail válido.', 'error')
            return redirect(url_for('forms_management.index'))
            
        # Check if this is a resend from dashboard (clear session if it is)
        from_dashboard = session.pop('from_dashboard', False)

        # Map form IDs to their names and timestamps
        form_info = get_form_info(patient)
        
        # Debug: Print form info
        # print(f"DEBUG: Form info for patient {patient_name}:")
        # for form_id, info in form_info.items():
        #     print(f"DEBUG: {form_id}: {info}")
        
        # Debug: Print patient object directly
        # print(f"DEBUG: Patient object for {patient_name}:")
        # print(f"DEBUG: Patient ID: {patient.id}")
        # print(f"DEBUG: Patient email: {patient.email}")
        # print(f"DEBUG: Patient last_form_sent: {patient.last_form_sent}")
        # print(f"DEBUG: Patient last_form1_sent: {patient.last_form1_sent}")
        # print(f"DEBUG: Patient last_form2_sent: {patient.last_form2_sent}")
        # print(f"DEBUG: Patient last_form3_sent: {patient.last_form3_sent}")
        # print(f"DEBUG: Patient last_form4_sent: {patient.last_form4_sent}")

        # Check which selected forms were previously sent
        previously_sent_forms = []
        new_forms = []
        for form in selected_forms:
            # print(f"DEBUG: Checking form {form}")
            # print(f"DEBUG: Form info for {form}: {form_info.get(form)}")
            
            # Check if there's a FormResult record for this form
            from app.models import FormResult
            form_result = FormResult.query.filter_by(
                user_identifier=patient.email, # Use patient email for consistency
                form_name=form,
                professional_id=user_id
            ).order_by(FormResult.created_at.desc()).first()
            
            if form_result:
                # Consider it previously sent if there's a FormResult record
                previously_sent_forms.append(form)
                # print(f"DEBUG: Added {form} to previously_sent_forms (has FormResult record)")
            else:
                new_forms.append(form)
                # print(f"DEBUG: Added {form} to new_forms (no FormResult record)")
        
        # print(f"DEBUG: Final classification - Previously sent: {previously_sent_forms}, New: {new_forms}")

        # Check if we need to show confirmation page (only if not force resending and forms were previously sent)
        if not force_resend and previously_sent_forms:
            # Store data in session for confirmation page
            session['pending_forms'] = {
                'selected_forms': selected_forms,
                'form_type': form_type,
                'recipient_email': recipient_email,
                'patient_name': patient_name,
                'force_resend': False
            }
            session['submission_token'] = secrets.token_urlsafe(16)
            
            # Debug: Print session data being stored
            # print(f"DEBUG: Storing session data - selected_forms: {selected_forms}")
            # print(f"DEBUG: Session pending_forms: {session['pending_forms']}")
            
            # Create previously sent info for template
            previously_sent_info = []
            new_forms_names = []
            
            # Form display names
            form_names = {
                'form1': 'Escala de Estágios de Mudança',
                'form2': 'Roda da Saúde',
                'form3': 'Rastreamento Metabólico',
                'form4': 'DASS-21'
            }
            
            for form in selected_forms:
                if form in previously_sent_forms:
                    # Get the FormResult record for this form
                    form_result = FormResult.query.filter_by(
                        user_identifier=patient.email, # Use patient email for consistency
                        form_name=form,
                        professional_id=user_id
                    ).order_by(FormResult.created_at.desc()).first()
                    
                    if form_result:
                        # Use the FormResult's created_at timestamp with TimeService
                        from app.services.time_service import TimeService
                        sent_time = TimeService.format_datetime(form_result.created_at, 'datetime')
                        current_status = form_result.submission_status
                        
                        previously_sent_info.append({
                            'name': form_names.get(form, form),
                            'time': sent_time,
                            'timestamp_utc': form_result.created_at.isoformat(),
                            'status': current_status,
                            'timestamp': form_result.created_at  # Add timestamp for sorting
                        })
                else:
                    new_forms_names.append(form_names.get(form, form))
            
            # Sort previously_sent_info by timestamp (chronological order)
            previously_sent_info.sort(key=lambda x: x['timestamp'] if x['timestamp'] else datetime.min)
            
            return render_template('forms_management/form_resend_confirm.html',
                                 patient_name=patient_name,
                                 recipient_email=recipient_email,
                                 previously_sent_info=previously_sent_info,
                                 new_forms_names=new_forms_names,
                                 is_self_evaluation=False)

        # Debug: Print form processing information
        # print(f"DEBUG: Force resend: {force_resend}")
        # print(f"DEBUG: Processing forms: {selected_forms}")
        # print(f"DEBUG: Previously sent: {previously_sent_forms}")
        # print(f"DEBUG: New forms: {new_forms}")

        # Use FormStatusService to create forms for patient
        try:
            from app.services.form_status_service import FormStatusService
            service = FormStatusService()
            success, form_tokens, error = service.create_forms_for_patient(
                patient.id, selected_forms, user_id
            )
            
            if not success:
                db.session.rollback()
                flash(error if error == FORMS_NOT_CREATED else f'Erro ao criar formulários: {error}', 'error')
                return redirect(url_for('forms_management.index'))
                
            # print(f"DEBUG: Created forms using FormStatusService: {selected_forms}")
            # print(f"DEBUG: Tokens generated: {len(form_tokens)} tokens")
        except Exception as e:
            db.session.rollback()
            current_app.logger.error('Error creating forms: %s', describe_error(e))
            flash(FORMS_NOT_CREATED, 'error')
            return redirect(url_for('forms_management.index'))

        # Get form instances with their tokens for email links
        form_links = []
        base_url = request.host_url.rstrip('/')
        
        # Get the most recent form results for this patient
        recent_forms = FormResult.query.filter_by(
            patient_id=patient.id,
            submission_status='pending'
        ).order_by(FormResult.created_at.desc()).limit(len(selected_forms)).all()
        
        # Create links using individual form tokens
        for form_result in recent_forms:
            if form_result.form_name in selected_forms:
                form_links.append(f"{base_url}/{form_result.form_name}?token={form_result.form_token}&prof={user_id}")
            
            # The session data is already stored in the database:
            # - Patient.form_token contains the token
            # - FormResult.professional_id contains the professional_id
            # - FormResult.short_id contains the short_id
            # - FormResult.user_identifier contains the patient email
            # These will be used by the session manager when the user accesses the URL with parameters

        # Send email with form links
        if not send_forms_email(recipient_email, patient_name, selected_forms, form_links, professional_name, user_email):
            flash('Erro ao enviar e-mail. Por favor, tente novamente mais tarde.', 'error')
            return redirect(url_for('forms_management.index'))
        
        try:
            db.session.commit()
            success_message = f'Formulário{"s" if len(selected_forms) > 1 else ""} enviado{"s" if len(selected_forms) > 1 else ""} com sucesso para {Markup(patient_name).unescape()}!'
            # print(f"DEBUG: Success message: {success_message}")
            flash(success_message, 'success')
        except Exception as e:
            db.session.rollback()
            flash('Erro ao registrar envio dos formulários.', 'error')
        
        return redirect(url_for('dashboard.index'))

    # GET request
    # Get existing patients for dropdown
    patients = Patient.query.filter_by(professional_id=session['user_id']).order_by(Patient.name).all()
    
    return render_template('forms_management/form_selection.html', people=patients, js_files=['components/Search'])


# @bp.route('/debug-session')
# def debug_session():
#     """Debug route to check session data"""
#     if 'user_email' not in session:
#         return "Not logged in"
#     
#     debug_info = {
#         'pending_forms': session.get('pending_forms'),
#         'submission_token': session.get('submission_token'),
#         'user_id': session.get('user_id'),
#         'user_email': session.get('user_email')
#     }
#     
#     return f"<pre>{debug_info}</pre>"


@bp.route('/reenviar/<int:result_id>', methods=['POST'])
def reenviar(result_id):
    """Portuguese alias for resend_form"""
    return resend_form(result_id)

@bp.route('/resend-form/<int:result_id>', methods=['POST'])
def resend_form(result_id):
    """Resend cancelled forms to the patient"""
    import secrets
    
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    user_email = session['user_email']
    professional_name = session.get('full_name', '')
    force_resend = request.form.get('force_resend') == 'true'
    
    # Only check submission token if we're actually resending (force_resend is true)
    if force_resend:
        submission_token = request.form.get('submission_token')
        if not submission_token:
            # Generate a new token for direct resends from dashboard
            submission_token = secrets.token_urlsafe(16)
            session['submission_token'] = submission_token
        elif submission_token != session.get('submission_token'):
            flash('Token de submissão inválido ou expirado.', 'error')
            return redirect(url_for('dashboard.index'))
        
        # Clear the submission token to prevent reuse
        session.pop('submission_token', None)
    
    # Check if we're coming from forms selection (with selected_forms) or dashboard (with form_ids)
    selected_forms = request.form.getlist('forms')
    form_ids = request.form.getlist('form_ids')
    
    if selected_forms:
        # Coming from forms selection - we need to create new forms
        recipient_email = request.form.get('recipient_email')
        if not recipient_email:
            flash('Email do paciente não fornecido.', 'error')
            return redirect(url_for('forms_management.index'))
        
        # Get patient
        patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()
        if not patient:
            flash('Paciente não encontrado.', 'error')
            return redirect(url_for('forms_management.index'))
        
        # Use FormStatusService to create forms for patient
        try:
            from app.services.form_status_service import FormStatusService
            service = FormStatusService()
            success, form_tokens, error = service.create_forms_for_patient(
                patient.id, selected_forms, user_id
            )
            
            if not success:
                db.session.rollback()
                flash(error if error == FORMS_NOT_CREATED else f'Erro ao criar formulários: {error}', 'error')
                return redirect(url_for('forms_management.index'))
                
        except Exception as e:
            db.session.rollback()
            current_app.logger.error('Error creating forms: %s', describe_error(e))
            flash(FORMS_NOT_CREATED, 'error')
            return redirect(url_for('forms_management.index'))

        # Get form instances with their tokens for email links
        form_links = []
        base_url = request.host_url.rstrip('/')
        
        # Get the most recent form results for this patient
        recent_forms = FormResult.query.filter_by(
            patient_id=patient.id,
            submission_status='pending'
        ).order_by(FormResult.created_at.desc()).limit(len(selected_forms)).all()
        
        # Create links using individual form tokens
        for form_result in recent_forms:
            if form_result.form_name in selected_forms:
                form_links.append(f"{base_url}/{form_result.form_name}?token={form_result.form_token}&prof={user_id}")

        # Send email with form links
        from app.blueprints.forms_management.utils import send_forms_email
        if not send_forms_email(recipient_email, patient.name, selected_forms, form_links, professional_name, user_email):
            flash('Erro ao enviar e-mail. Por favor, tente novamente mais tarde.', 'error')
            return redirect(url_for('forms_management.index'))
        
        try:
            db.session.commit()
            success_message = f'Formulário{"s" if len(selected_forms) > 1 else ""} enviado{"s" if len(selected_forms) > 1 else ""} com sucesso para {patient.name}!'
            flash(success_message, 'success')
        except Exception as e:
            db.session.rollback()
            flash('Erro ao registrar envio dos formulários.', 'error')
        
        return redirect(url_for('dashboard.index'))
    
    # Coming from dashboard - handle form_ids
    if not form_ids:
        form_ids_raw = request.form.get('form_ids')
        if form_ids_raw:
            if ',' in form_ids_raw:
                form_ids = [int(id.strip()) for id in form_ids_raw.split(',') if id.strip()]
            else:
                form_ids = [int(form_ids_raw)]
        elif result_id and result_id != 0:
            # Legacy support for single form resend via URL parameter
            form_ids = [result_id]
    else:
        # Convert list elements to integers, handling comma-separated strings
        processed_form_ids = []
        for form_id in form_ids:
            if ',' in str(form_id):
                processed_form_ids.extend([int(id.strip()) for id in str(form_id).split(',') if id.strip()])
            else:
                processed_form_ids.append(int(form_id))
        form_ids = processed_form_ids
    
    if not form_ids:
        flash('Nenhum formulário para reenviar.', 'warning')
        return redirect(url_for('dashboard.index'))
    
    # Get the first form result to get patient info
    from app.blueprints.forms.utils import get_form_result
    success, first_result, error = get_form_result(form_ids[0])
    
    if not success:
        flash('Não foi possível carregar as informações do formulário. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao recuperar informações do formulário: {error}', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Check authorization
    if str(user_id) != first_result['professional_id']:
        flash('Você não tem permissão para reenviar estes formulários.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Get patient
    patient_email = first_result['user_identifier']
    patient = Patient.query.filter_by(email=patient_email, professional_id=user_id).first()
    
    if not patient:
        flash('Paciente não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Get cancelled forms in a single query (more efficient than multiple get_form_result calls)
    cancelled_forms = FormResult.query.filter(
        FormResult.id.in_(form_ids),
        FormResult.professional_id == user_id,
        FormResult.submission_status == 'cancelled'
    ).all()
    
    if not cancelled_forms:
        flash('Nenhum formulário cancelado encontrado para reenviar.', 'warning')
        return redirect(url_for('dashboard.index'))
    
    form_names = [form.form_name for form in cancelled_forms]
    
    # Form display names mapping
    form_info = {
        'form1': {'name': 'Escala de Estágios de Mudança'},
        'form2': {'name': 'Roda da Saúde'},
        'form3': {'name': 'Rastreamento Metabólico'},
        'form4': {'name': 'DASS-21'}
    }
    
    # Check if we need to show confirmation page
    if not force_resend:
        # Create previously sent info list for confirmation page
        previously_sent_info = []
        for form_name in form_names:
            # Get the form result to check its status
            form_result = FormResult.query.filter_by(
                user_identifier=patient_email,
                form_name=form_name,
                professional_id=user_id
            ).order_by(FormResult.created_at.desc()).first()
            
            if form_result:
                # Use the FormResult's created_at timestamp with TimeService
                from app.services.time_service import TimeService
                sent_time = TimeService.format_datetime(form_result.created_at, 'datetime')
                current_status = form_result.submission_status
                
                previously_sent_info.append({
                    'name': form_info[form_name]['name'],
                    'timestamp_utc': form_result.created_at.isoformat() + 'Z',
                    'time': sent_time,
                    'status': current_status,
                    'timestamp': form_result.created_at
                })
        
        # Sort previously_sent_info by timestamp (chronological order)
        previously_sent_info.sort(key=lambda x: x['timestamp'] if x['timestamp'] else datetime.min)
        
        # If forms were previously sent, show confirmation page
        if previously_sent_info:
            # Store form IDs in session for the confirmation page
            # IMPORTANT: DO NOT include 'selected_forms' when resending cancelled forms
            # Only include 'form_ids' so the route knows to call resend_cancelled_forms
            session['pending_forms'] = {
                'form_ids': form_ids,
                'form_type': 'resend_cancelled',  # Mark this as a resend operation
                'patient_name': patient.name
            }
            # Mark that we're coming from the dashboard
            session['from_dashboard'] = True
            # Generate a unique token for this submission
            session['submission_token'] = secrets.token_urlsafe(16)
            
            return render_template('forms_management/form_resend_confirm.html',
                                patient_name=patient.name,
                                recipient_email=patient_email,
                                previously_sent_info=previously_sent_info,
                                new_forms_names=[],
                                is_self_evaluation=False)
    
    # Use FormStatusService to resend cancelled forms
    try:
        from app.services.form_status_service import FormStatusService
        
        # Ensure form_ids are integers
        cancelled_form_ids = [int(fid) for fid in form_ids]
        
        if not cancelled_form_ids:
            flash('Nenhum formulário encontrado para reenviar.', 'warning')
            return redirect(url_for('dashboard.index'))
        
        # Resend cancelled forms (service will delete old and create new)
        service = FormStatusService()
        success, result_data, error = service.resend_cancelled_forms(cancelled_form_ids, user_id)
        
        if success:
            form_tokens = result_data['form_tokens']  # List of individual form tokens
            resent_count = result_data['resent_count']
            patient_name = result_data['patient_name']
            patient_email = result_data['patient_email']
            # Get the actual forms that were resent
            resent_forms = result_data['resent_forms']
            # Extract form names from the resent forms
            form_names = [form['form_name'] for form in resent_forms]
        else:
            form_tokens = []
            resent_count = 0
            form_names = []
    
    except Exception as e:
        db.session.rollback()
        success = False
        resent_count = 0
        current_app.logger.error('Error changing forms: %s', describe_error(e))
        error = UNEXPECTED_ERROR
        new_token = None
    
    if not success:
        flash('Não foi possível reenviar os formulários. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao reenviar formulários: {error}', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Generate new form links with individual form tokens
    base_url = request.host_url.rstrip('/')
    new_form_links = []
    
    # Create a mapping of form names to their tokens
    form_token_map = {}
    for form in resent_forms:
        form_token_map[form['form_name']] = form['form_token']
    
    for form_name in form_names:
        if form_name in form_token_map:
            form_token = form_token_map[form_name]
            new_form_links.append(f"{base_url}/{form_name}?token={form_token}&prof={user_id}")
        else:
            # Fallback - this shouldn't happen but just in case
            print(f"Warning: No token found for form {form_name}")
    
    # Send new email with updated links
    from app.blueprints.forms_management.utils import send_forms_email
    if not send_forms_email(patient_email, patient.name, form_names, new_form_links, professional_name, user_email):
        flash('Erro ao enviar e-mail. Por favor, tente novamente mais tarde.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Success message
    if len(form_names) == 1:
        flash(f'O formulário foi reenviado com sucesso! O paciente recebeu um novo link.', 'success')
    else:
        flash(f'Os formulários foram reenviados com sucesso! O paciente recebeu novos links.', 'success')
    
    return redirect(url_for('dashboard.index'))


@bp.route('/cancelar/<int:result_id>', methods=['POST'])
def cancelar(result_id=None):
    """Portuguese alias for cancel_form"""
    return cancel_form(result_id)

@bp.route('/cancel-form/<int:result_id>', methods=['POST'])
def cancel_form(result_id=None):
    """Cancel a pending form or multiple forms"""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    
    # Check if multiple forms are being cancelled (from the date row)
    form_ids_raw = request.form.get('formIds')
    if form_ids_raw:
        # Always split comma-separated form IDs
        form_ids = [int(id.strip()) for id in form_ids_raw.split(',') if id.strip()]
        
        if not form_ids:
            flash('Nenhum formulário para cancelar.', 'warning')
            return redirect(url_for('dashboard.index'))
        
        # Use FormStatusService to cancel forms
        try:
            from app.services.form_status_service import FormStatusService
            service = FormStatusService()
            success, result_data, error = service.cancel_forms(form_ids, user_id)
            
            if success:
                cancelled_count = result_data['cancelled_count']
            else:
                cancelled_count = 0
            
        except Exception as e:
            success = False
            cancelled_count = 0
            current_app.logger.error('Error changing forms: %s', describe_error(e))
            error = UNEXPECTED_ERROR
        
        if success:
            if cancelled_count == 1:
                flash('Link cancelado com sucesso. O paciente não poderá mais acessá-lo.', 'success')
            else:
                flash(f'{cancelled_count} links cancelados com sucesso. Os pacientes não poderão mais acessá-los.', 'success')
        else:
            flash('Não foi possível cancelar os links. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao cancelar links: {error}', 'error')
            
        return redirect(url_for('dashboard.index'))
    
    # If no formIds provided, show warning
    flash('Nenhum formulário especificado para cancelar.', 'warning')
    return redirect(url_for('dashboard.index')) 


