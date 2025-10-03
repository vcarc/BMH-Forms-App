from flask import render_template, request, redirect, url_for, flash, session, make_response, jsonify
from app.models import User, FormResult, Patient, ResultEmailLog
from app.blueprints.results import bp
from app.blueprints.forms.utils import get_form_result, delete_form_result, delete_form_result_by_short_id
from app.blueprints.results.utils import send_result_email_with_pdf
from app.services.form_status_service import FormStatusService
from app import db
from datetime import datetime
import json
import io

@bp.route('/<short_id>/excluir', methods=['POST'])
def delete_result(short_id):
    """Delete a form result"""
    if 'user_id' not in session:
        flash('Usuário não autenticado', 'error')
        return redirect(url_for('dashboard.index'))
    
    user_id = session['user_id']
    is_admin = session.get('is_admin', False)
    
    # Check if multiple forms are being deleted (batch delete)
    form_ids_raw = request.form.get('formIds')
    if form_ids_raw:
        # Always split comma-separated form IDs
        form_ids = [int(id.strip()) for id in form_ids_raw.split(',') if id.strip()]
        
        if not form_ids:
            flash('Nenhum formulário para excluir.', 'warning')
            return redirect(url_for('dashboard.index'))
            
        # Use FormStatusService to delete forms
        try:
            service = FormStatusService()
            success, deleted_info, error = service.delete_forms(form_ids, user_id, is_admin)
            
        except Exception as e:
            success = False
            deleted_info = {'total_count': 0}
            error = str(e)
        
        if success:
            if deleted_info['total_count'] == 1:
                flash('Formulário excluído com sucesso.', 'success')
            else:
                flash(f'{deleted_info["total_count"]} formulários excluídos com sucesso.', 'success')
        else:
            flash(f'Erro ao excluir formulários: {error}', 'error')
            
        return redirect(url_for('dashboard.index'))
    
    # Single form deletion by short_id
    success, deleted_info, error = delete_form_result_by_short_id(short_id, user_id)
    if success:
        flash('Resultado(s) excluído(s) com sucesso', 'success')
    else:
        flash(f'Erro ao excluir: {error}', 'error')
    
    return redirect(url_for('dashboard.index'))


@bp.route('/<short_id>/pdf')
def download_result_pdf(short_id):
    """Download result as PDF"""
    if 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    # Get the form result by short_id
    from app.models import FormResult
    form_result = FormResult.get_by_short_id(short_id)
    
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Convert to dictionary format for compatibility
    result = {
        'id': form_result.id,
        'short_id': form_result.short_id,
        'user_identifier': form_result.user_identifier,
        'form_name': form_result.form_name,
        'professional_id': form_result.professional_id,
        'created_at': form_result.created_at,
        'form_data': form_result.get_form_answers(),
        'result_data': form_result.get_result_summary(),
        'submission_status': form_result.submission_status
    }
    
    # Check permissions
    user_id = session['user_id']
    is_admin = session.get('is_admin', False)
    if not is_admin and str(user_id) != result.get('professional_id'):
        flash('Você não tem permissão para acessar este resultado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Get patient info using the new patient_id relationship
    patient = None
    if form_result.patient_id:
        patient = Patient.query.get(form_result.patient_id)
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get form name and display name
    form_name = result['form_name']
    form_display_names = {
        'form1': 'Escala de Estágios de Mudança',
        'form2': 'Roda da Saúde',
        'form3': 'Rastreamento Metabólico',
        'form4': 'DASS-21'
    }
    form_display_name = form_display_names.get(form_name, form_name.capitalize())
    
    # Prepare template variables
    template_vars = {
        'result': result,
        'patient_name': patient_name,
        'form_name': form_name,
        'form_display_name': form_display_name,
        'form_data': result['form_data'] if result['form_data'] else {}
    }
    
    # Handle form-specific processing
    if form_name == 'form1':
        from app.blueprints.forms.form1.questions import QUESTIONS
        from app.blueprints.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
        from app.blueprints.forms.utils import format_readiness_score
        
        if result['form_data']:
            latest_result_data = process_responses(result['form_data'])
            template_vars.update({
                'questions': QUESTIONS,
                'score_data': latest_result_data['scores'],
                'subscale_mapping': QUESTION_MAPPING,
                'omit_questions': OMIT_QUESTIONS,
                'radar_chart_data': latest_result_data.get('radar_chart', '{}'),
                'subscale_means': latest_result_data.get('scores', {}),  # Add missing subscale_means
                'format_readiness_score': format_readiness_score
            })
    elif form_name == 'form2':
        from app.blueprints.forms.form2.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    elif form_name == 'form3':
        from app.blueprints.forms.form3.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    elif form_name == 'form4':
        from app.blueprints.forms.form4.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    
    # Generate PDF using Puppeteer (loads the frontend page with ?print_mode=1)
    print(f"[PDF DEBUG] Starting PDF generation for form: {form_name}")
    print(f"[PDF DEBUG] Result data keys: {list(result.keys()) if result else 'None'}")
    
    try:
        from app.blueprints.results.pdf_utils import generate_pdf_response_from_url
        return generate_pdf_response_from_url(short_id, patient_name, form_display_name)
    except Exception as e:
        print(f"[PDF DEBUG] ERROR in PDF generation: {str(e)}")
        print(f"[PDF DEBUG] Error type: {type(e).__name__}")
        import traceback
        print(f"[PDF DEBUG] Route traceback: {traceback.format_exc()}")
        flash('Erro ao gerar PDF. Por favor, tente novamente.', 'error')
        return redirect(url_for('results.view_result', short_id=short_id))


@bp.route('/<short_id>/enviar-email', methods=['POST'])
def send_result_email(short_id):
    """Send result email to patient"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Usuário não autenticado'}), 401
    
    user_id = session['user_id']
    user = User.query.get(user_id)
    
    if not user:
        return jsonify({'success': False, 'error': 'Usuário não encontrado'}), 404
    
    # Get form data from request
    data = request.json
    email = data.get('email')
    attach_pdf = data.get('attach_pdf', False)
    force_resend = data.get('force_resend', False)
    
    if not email:
        return jsonify({'success': False, 'error': 'Email é obrigatório'}), 400
    
    # Get the form result by short_id
    from app.models import FormResult
    form_result = FormResult.get_by_short_id(short_id)
    
    if not form_result:
        return jsonify({'success': False, 'error': 'Resultado não encontrado'}), 404
    
    # Check permissions
    if str(user_id) != form_result.professional_id and not user.is_admin:
        return jsonify({'success': False, 'error': 'Sem permissão'}), 403
    
    # Store the recipient email
    form_result.recipient_email = email
    db.session.commit()
    
    # Check if this email was sent recently using ResultEmailLog
    if not force_resend:
        last_log = ResultEmailLog.query.filter_by(
            result_id=form_result.id,
            email=email
        ).order_by(ResultEmailLog.sent_at.desc()).first()
        
        if last_log:
            # Get form name for display
            form_name = form_result.form_name
            if form_name == 'form1':
                form_display_name = 'Escala de Estágios de Mudança'
            else:
                form_display_name = form_name.capitalize()
            
            # Import TimeService for consistent formatting
            from app.services.time_service import TimeService
            
            return jsonify({
                'success': False,
                'confirm_resend': True,
                'last_sent': TimeService.format_datetime(last_log.sent_at, 'datetime-full'),
                'form_name': form_display_name
            })
    
    # Get form result data
    from app.blueprints.forms.utils import get_form_result_by_short_id
    success, result, error = get_form_result_by_short_id(short_id)
    
    if not success:
        return jsonify({'success': False, 'error': f'Erro ao recuperar resultado: {error}'}), 500
    
    # If we need to generate a share_id for this result
    if not form_result.share_id:
        form_result.generate_share_id()
        db.session.commit()
    
    # Generate the share URL
    share_url = url_for('shared_results.verify_share', share_id=form_result.share_id, _external=True)
    
    try:
        # Send email with result link using the existing utility function
        from app.blueprints.results.utils import send_result_email_with_pdf
        success = send_result_email_with_pdf(
            recipient_email=email,
            result=result,
            user=user,
            share_url=share_url,
            attach_pdf=attach_pdf
        )
        
        if success:
            # Log the email send in ResultEmailLog
            email_log = ResultEmailLog(
                result_id=form_result.id,
                email=email,
                professional_id=str(user_id)
            )
            db.session.add(email_log)
            db.session.commit()
            
            return jsonify({'success': True, 'message': 'Email enviado com sucesso'})
        else:
            return jsonify({'success': False, 'error': 'Erro ao enviar email'}), 500
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': f'Erro ao enviar email: {str(e)}'}), 500


@bp.route('/<short_id>')
def view_result(short_id):
    """View detailed results for a completed form."""
    from flask import session, redirect, url_for, flash, render_template, request
    
    # Check for print mode parameter
    is_print_mode = request.args.get('print_mode') == '1'
    
    # Allow internal requests from Puppeteer (localhost) for PDF generation
    is_internal_request = request.remote_addr in ['127.0.0.1', 'localhost'] and is_print_mode
    
    if is_print_mode:
        print(f"[VIEW RESULT] Print mode detected - Remote addr: {request.remote_addr}, Internal: {is_internal_request}")
    
    # Check if user is logged in (skip check for internal Puppeteer requests)
    if not is_internal_request and ('user_email' not in session or 'user_id' not in session):
        flash('Por favor, faça login para acessar este resultado.', 'error')
        return redirect(url_for('main.login'))
        
    # Get the form result by short_id
    from app.models import FormResult
    form_result = FormResult.get_by_short_id(short_id)
    
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Convert to dictionary format for compatibility
    result = {
        'id': form_result.id,
        'short_id': form_result.short_id,
        'user_identifier': form_result.user_identifier,
        'form_name': form_result.form_name,
        'professional_id': form_result.professional_id,
        'created_at': form_result.created_at,
        'form_data': form_result.get_form_answers(),
        'result_data': form_result.get_result_summary(),
        'submission_status': form_result.submission_status
    }
    
    # Check permissions (skip for internal Puppeteer requests)
    if not is_internal_request:
        user_id = session.get('user_id')
        is_admin = session.get('is_admin', False)
        if not is_admin and str(user_id) != result.get('professional_id'):
            flash('Você não tem permissão para acessar este resultado.', 'error')
            return redirect(url_for('dashboard.index'))
    else:
        # For internal requests, we still need user_id for later use
        user_id = result.get('professional_id')
        
    # Get the patient information using the new patient_id relationship
    patient = None
    if form_result.patient_id:
        patient = Patient.query.get(form_result.patient_id)
    
    # Set patient name
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get form name for template selection
    form_name = result['form_name']
    
    # Prepare template variables
    template_vars = {
        'result': result,
        'patient_name': patient_name,
        'form_name': form_name,
        'is_shared_view': False,
        'is_print_mode': is_print_mode,
        'token': None,
        'form_data': result['form_data'] or {}  # Add form_data to template variables
    }
    
    # Add form display name
    if form_name == 'form1':
        template_vars['form_display_name'] = 'Escala de Estágios de Mudança'
    elif form_name == 'form2':
        template_vars['form_display_name'] = 'Roda da Saúde'
    elif form_name == 'form3':
        template_vars['form_display_name'] = 'Rastreamento Metabólico'
    elif form_name == 'form4':
        template_vars['form_display_name'] = 'DASS-21'
    else:
        template_vars['form_display_name'] = form_name.capitalize()
    
    # Handle form-specific processing
    if form_name == 'form1':
        from app.blueprints.forms.form1.questions import QUESTIONS
        from app.blueprints.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
        from app.blueprints.forms.utils import format_readiness_score
        
        # Always provide required template variables for form1
        template_vars.update({
            'questions': QUESTIONS,
            'subscale_mapping': QUESTION_MAPPING,
            'omit_questions': OMIT_QUESTIONS,
            'format_readiness_score': format_readiness_score
        })
        
        if result['form_data']:
            latest_result_data = process_responses(result['form_data'])
            template_vars.update({
                'score_data': latest_result_data['scores'],
            })
        else:
            # Provide empty score_data if form_data is missing
            template_vars.update({
                'score_data': None,
            })
    elif form_name == 'form2':
        from app.blueprints.forms.form2.questions import QUESTIONS
        from app.blueprints.forms.form2.scoring import process_responses
        
        # Always provide required template variables for form2
        template_vars.update({
            'questions': QUESTIONS
        })
        
        if result['form_data']:
            print(f"[FORM2 DEBUG] Processing form data: {result['form_data']}")
            latest_result_data = process_responses(result['form_data'])
            print(f"[FORM2 DEBUG] Processed result data: {latest_result_data}")
            template_vars.update({
                'score_data': latest_result_data['scores'],
                'category_chart_data': latest_result_data.get('category_chart', '{}'),
                'gauge_chart_data': latest_result_data.get('gauge_chart', '{}')
            })
        else:
            # Provide empty score_data if form_data is missing
            template_vars.update({
                'score_data': None,
                'category_chart_data': '{}',
                'gauge_chart_data': '{}'
            })
    elif form_name == 'form3':
        from app.blueprints.forms.form3.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    elif form_name == 'form4':
        from app.blueprints.forms.form4.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    
    # Add share URL if user has permission (skip for internal requests)
    if not is_internal_request:
        is_professional = str(user_id) == result.get('professional_id')
        is_admin = session.get('is_admin', False)
    else:
        is_professional = False
        is_admin = False
    
    if is_professional or is_admin:
        if not form_result.share_id:
            form_result.generate_share_id()
            db.session.commit()
        
        share_url = url_for('shared_results.verify_share', share_id=form_result.share_id, _external=True)
        template_vars["share_url"] = share_url
    # Add patient email if available
    if patient:
        template_vars['patient_email'] = patient.email
    
    # Return the form-specific result template
    return render_template(f'results/{form_name}/view_result.html', **template_vars)

@bp.route('/regenerate-share-token/<short_id>', methods=['POST'])
def regenerate_share_token(short_id):
    """Regenerate share token for a result"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Usuário não autenticado'}), 401
    
    user_id = session['user_id']
    is_admin = session.get('is_admin', False)
    
    # Get the form result by short_id
    from app.models import FormResult
    form_result = FormResult.get_by_short_id(short_id)
    
    if not form_result:
        return jsonify({'success': False, 'error': 'Resultado não encontrado'}), 404
    
    # Check permissions
    if not is_admin and str(user_id) != form_result.professional_id:
        return jsonify({'success': False, 'error': 'Sem permissão'}), 403
    
    try:
        # Generate new share_id
        form_result.generate_share_id()
        db.session.commit()
        
        # Generate new share URL
        share_url = url_for('shared_results.verify_share', share_id=form_result.share_id, _external=True)
        
        return jsonify({
            'success': True, 
            'message': 'Token de compartilhamento regenerado com sucesso',
            'share_url': share_url
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'Erro ao regenerar token: {str(e)}'}), 500

@bp.route('/reenviar')
def reenviar():
    """Portuguese alias for result_resend_confirm"""
    return result_resend_confirm()

@bp.route('/<short_id>/enviar', methods=['POST'])
def prepare_send_result(short_id):
    """Prepare to send result email - show confirmation page"""
    if 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    is_admin = session.get('is_admin', False)
    
    # Get the form result by short_id
    from app.models import FormResult
    form_result = FormResult.get_by_short_id(short_id)
    
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Check permissions
    if not is_admin and str(user_id) != form_result.professional_id:
        flash('Você não tem permissão para acessar este resultado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Get patient info using the new patient_id relationship
    patient = None
    if form_result.patient_id:
        patient = Patient.query.get(form_result.patient_id)
    patient_name = patient.name if patient else form_result.user_identifier
    
    # Get form name and display name
    form_name = form_result.form_name
    form_display_names = {
        'form1': 'Escala de Estágios de Mudança',
        'form2': 'Roda da Saúde',
        'form3': 'Rastreamento Metabólico',
        'form4': 'DASS-21'
    }
    form_display_name = form_display_names.get(form_name, form_name.capitalize())
    
    # Check if this email was sent recently using ResultEmailLog
    last_log = None
    if form_result.user_identifier:
        last_log = ResultEmailLog.query.filter_by(
            result_id=form_result.id,
            email=form_result.user_identifier
        ).order_by(ResultEmailLog.sent_at.desc()).first()
    
    # Generate a submission token
    import secrets
    from app.services.time_service import TimeService
    submission_token = secrets.token_urlsafe(16)
    
    # Prepare template variables
    template_vars = {
        'result_id': short_id,
        'patient_name': patient_name,
        'patient_email': form_result.user_identifier,
        'form_name': form_display_name,  # Use display name instead of raw form name
        'form_display_name': form_display_name,
        'created_at': form_result.created_at,
        'last_sent_time': TimeService.format_datetime(last_log.sent_at, 'datetime-full') if last_log else None,
        'last_sent_time_utc': (last_log.sent_at.isoformat() + 'Z') if last_log else None,
        'submission_token': submission_token,
        'attach_pdf': True  # Default to True
    }
    
    return render_template('result_resend_confirm.html', **template_vars)

@bp.route('/reenviar-resultado')
def result_resend_confirm():
    """Show confirmation page for sending/resending result email"""
    from app.models import User, ResultEmailLog
    from app.blueprints.forms.utils import get_form_result
    import secrets
    
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    # Get parameters from session (more secure than URL)
    resend_data = session.get('result_resend_data')
    if not resend_data:
        flash('Link expirado ou inválido.', 'error')
        return redirect(url_for('dashboard.index'))
    
    result_id = resend_data.get('result_id')
    email = resend_data.get('email')
    attach_pdf = resend_data.get('attach_pdf', False)
    
    if not result_id:
        flash('Parâmetros inválidos.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Find the form result
    form_result = FormResult.query.get(result_id)
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Check authorization
    user_id = session['user_id']
    if str(user_id) != form_result.professional_id and not session.get('is_admin'):
        flash('Não autorizado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Get form name for display
    success, result, error = get_form_result(result_id)
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Get proper form name (matching old_routes.py exactly)
    form_name = result['form_name']
    if form_name == 'form1':
        form_name = 'Escala de Estágios de Mudança'
    elif form_name == 'form2':
        form_name = 'Roda da Saúde'
    elif form_name == 'form3':
        form_name = 'Rastreamento Metabólico'
    elif form_name == 'form4':
        form_name = 'DASS-21'
    else:
        form_name = form_name.capitalize()
    
    # Check if this email was sent recently using ResultEmailLog
    last_log = None
    if email:
        last_log = ResultEmailLog.query.filter_by(
            result_id=result_id,
            email=email
        ).order_by(ResultEmailLog.sent_at.desc()).first()
    
    # Generate a submission token
    submission_token = secrets.token_urlsafe(16)
    
    return render_template('result_resend_confirm.html',
                         result_id=result_id,
                         recipient_email=email,
                         form_name=form_name,
                         last_sent_time=last_log.sent_at.strftime('%d/%m/%Y às %H:%M') if last_log else None,
                         last_sent_time_utc=(last_log.sent_at.isoformat() + 'Z') if last_log else None,
                         submission_token=submission_token,
                         attach_pdf=attach_pdf) 
