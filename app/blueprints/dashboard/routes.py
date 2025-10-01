from flask import render_template, redirect, url_for, session, request, flash, jsonify
from datetime import datetime, timedelta
from app.blueprints.dashboard import bp
from app.models import User, Patient, FormResult
from app.extensions import db
from app.blueprints.forms.utils import get_user_form_results
from app.services.form_status_service import FormStatusService
import json

# Removed convert_utc_to_local - using TimeService.utc_to_local instead

@bp.route('/')
def index():
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    user = User.query.get(user_id)
    
    if not user:
        flash('Usuário não encontrado.', 'error')
        return redirect(url_for('auth.login'))
    
    # NOTE: Form expiration is now handled automatically by the scheduler every hour
    # No need to check here on every dashboard visit
    
    # Get filter parameters
    patient_id = request.args.get('patient_id')
    form_name = request.args.get('form_name')
    date_range = request.args.get('date_range', 'all')
    status = request.args.get('status')
    
    # Get real patients list from database
    patients = Patient.query.filter_by(professional_id=user_id).all()
    patients_dict = {str(patient.id): patient for patient in patients}
    patients_by_email = {patient.email: patient for patient in patients}
    patients_by_token = {patient.form_token: patient for patient in patients}  # Add token lookup
    
    # Get form results using FormStatusService
    results = []
    service = FormStatusService()
    for patient in patients:
        # Get all forms for this patient
        patient_forms = service.get_patient_forms(patient.id)
        
        # Get FormResult records for this patient
        form_results = FormResult.query.filter_by(
            patient_id=patient.id,
            professional_id=user_id
        ).all()
        
        for form_result in form_results:
            # Apply form name filter
            if form_name and form_result.form_name != form_name:
                continue
                
            # Convert to the format expected by the dashboard
            result = {
                'id': form_result.id,
                'form_name': form_result.form_name,
                'user_identifier': patient.email,  # Use patient email for consistency
                'professional_id': form_result.professional_id,
                'submission_status': form_result.submission_status,
                'created_at': form_result.created_at,
                'form_data': form_result.form_data,
                'result_data': form_result.result_data,
                'short_id': form_result.short_id
            }
            results.append(result)
    
    # Filter rule: when a new pending form is sent, hide older cancelled instances
    # for the same patient and form. This avoids showing both pending and cancelled together.
    if status != 'cancelled':
        latest_pending_by_key = {}
        for r in results:
            if r.get('submission_status') == 'pending':
                key = (r.get('user_identifier'), r.get('form_name'))
                ts = r.get('created_at')
                if ts and (key not in latest_pending_by_key or ts > latest_pending_by_key[key]):
                    latest_pending_by_key[key] = ts
        if latest_pending_by_key:
            results = [
                r for r in results
                if not (
                    r.get('submission_status') == 'cancelled'
                    and (r.get('user_identifier'), r.get('form_name')) in latest_pending_by_key
                    and r.get('created_at')
                    and r.get('created_at') <= latest_pending_by_key[(r.get('user_identifier'), r.get('form_name'))]
                )
            ]
    
    # Apply additional filters
    filtered_results = []
    for result in results:
        # Convert UTC timestamps to local time for proper comparison
        from app.services.time_service import TimeService
        local_created_at = TimeService.utc_to_local(result['created_at'])
        result['created_at'] = local_created_at
        
        # Apply date filter
        include_by_date = True
        if date_range != 'all':
            created_date = local_created_at
            now = TimeService.get_current_local()  # Use local time
            
            if date_range == 'today':
                include_by_date = created_date.date() == now.date()
            elif date_range == 'week':
                include_by_date = created_date >= (now - timedelta(days=7))
            elif date_range == 'month':
                include_by_date = created_date >= (now - timedelta(days=30))
        
        # Apply status filter
        include_by_status = True
        if status:
            # Check for pending forms that have expired (after 24 hours)
            if result.get('submission_status') == 'pending':
                # Check if form link has expired (24 hours)
                patient = patients_by_email.get(result['user_identifier'])
                if patient:
                    # Get the timestamp for when this specific form was sent from FormResult
                    form_sent_timestamp = result.get('created_at')  # Use FormResult.created_at directly
                    
                    # Convert to local time for comparison
                    if form_sent_timestamp:
                        form_sent_timestamp = TimeService.utc_to_local(form_sent_timestamp)
                    
                    # Form expiration is handled automatically by FormResult.check_and_cancel_expired_forms()
                    # No need to manually check here as this is just for display
            
            # Get the status for filtering
            result_status = result.get('submission_status', 'pending')
            
            include_by_status = result_status == status
            
        # Apply patient filter
        include_by_patient = True
        if patient_id:
            # Find patient based on user_identifier (which should be the patient's email)
            patient = patients_by_email.get(result['user_identifier'])
            include_by_patient = patient and str(patient.id) == patient_id
        
        # If passes all filters, add to filtered results
        if include_by_date and include_by_status and include_by_patient:
            # For form1, recalculate scores with the latest algorithm
            if result['form_name'] == 'form1' and result['form_data']:
                try:
                    # Import scoring module for form1
                    from app.blueprints.forms.form1.scoring import process_responses
                    
                    # Recalculate scores with the latest algorithm
                    latest_result_data = process_responses(result['form_data'])
                    result['score_data'] = latest_result_data['scores']
                except Exception as e:
                    # print(f"Error recalculating scores: {str(e)}")
                    # Fallback: result_data is now simple text, not JSON
                    result['score_data'] = None
            else:
                # For other forms or when no form_data, result_data is simple text now
                result['score_data'] = None
            
            # Add form display name
            if result['form_name'] == 'form1':
                result['form_display_name'] = 'Escala de Estágios de Mudança'
            elif result['form_name'] == 'form2':
                result['form_display_name'] = 'Roda da Saúde'
            elif result['form_name'] == 'form3':
                result['form_display_name'] = 'Rastreamento Metabólico'
            elif result['form_name'] == 'form4':
                result['form_display_name'] = 'DASS-21'
            else:
                result['form_display_name'] = result['form_name'].capitalize()
            
            # Get status from the submission_status field
            result['status'] = result.get('submission_status')
            
            # In case submission_status is not set (for older records), determine status
            if not result['status']:
                if result.get('form_data'):  # If we have form data, it's completed
                    result['status'] = 'completed'
                else:
                    result['status'] = 'pending'  # Default to pending if no data
            
            # Handle legacy records where submission_status wasn't set
            if result['status'] not in ['pending', 'completed', 'cancelled', 'expired']:
                result['status'] = 'pending'
                
            # Print debug info
            # print(f"Form {result['id']} status: {result['status']}, submission_status: {result.get('submission_status')}")
                
            # Find patient based on user_identifier (which should be the patient's email)
            patient = patients_by_email.get(result['user_identifier'])
            
            # Set patient name from the found patient record
            # This should always succeed with our new patient_id system
            result['patient_name'] = patient.name if patient else result['user_identifier']
            
            # Add status display text for UI
            if result['status'] == 'completed':
                result['status_display'] = 'Concluído'
            elif result['status'] == 'cancelled':
                result['status_display'] = 'Cancelado'
            elif result['status'] == 'expired':
                result['status_display'] = 'Expirado'
            else:
                result['status_display'] = 'Pendente'
                
            filtered_results.append(result)
    
    # Format patient list for dropdown
    patient_list = [{'id': str(p.id), 'name': p.name} for p in patients]
    
    # Get form types (for filter dropdown)
    form_types = [
        {'name': 'form1', 'display_name': 'Escala de Estágios de Mudança'},
        {'name': 'form2', 'display_name': 'Roda da Saúde'},
        {'name': 'form3', 'display_name': 'Rastreamento Metabólico'},
        {'name': 'form4', 'display_name': 'DASS-21'}
    ]
    
    return render_template(
        'dashboard/dashboard.html',
        results=filtered_results,
        patients=patient_list,
        form_types=form_types,
        selected_patient_id=patient_id,
        selected_form_name=form_name,
        date_range=date_range,
        status=status,
        now=TimeService.get_current_local().replace(tzinfo=None),  # Use local time for template comparison
        js_files=['components/Search', 'components/TabToggle']
    )