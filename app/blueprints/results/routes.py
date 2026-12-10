from flask import render_template, request, redirect, url_for, flash, session, make_response, jsonify, Response, current_app
from app.logging_config import UNEXPECTED_ERROR, describe_error
from app.models import User, FormResult, Patient, ResultEmailLog
from app.blueprints.results import bp
from app.blueprints.forms.utils import get_form_result, delete_form_result, delete_form_result_by_short_id
from app.blueprints.results.utils import send_result_email_with_pdf, check_result_access, is_internal_request
from app.services.form_status_service import FormStatusService
from app.blueprints.admin.decorators import current_user_is_admin
from app import db
from datetime import datetime
import json
import io
import logging

logger = logging.getLogger(__name__)

@bp.route('/<short_id>/excluir', methods=['POST'])
def delete_result(short_id):
    """Delete a form result"""
    if 'user_id' not in session:
        flash('Usuário não autenticado', 'error')
        return redirect(url_for('dashboard.index'))
    
    user_id = session['user_id']
    is_admin = current_user_is_admin()
    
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
            current_app.logger.error('Error deleting forms: %s', describe_error(e))
            error = UNEXPECTED_ERROR
        
        if success:
            if deleted_info['total_count'] == 1:
                flash('Formulário excluído com sucesso.', 'success')
            else:
                flash(f'{deleted_info["total_count"]} formulários excluídos com sucesso.', 'success')
        else:
            flash('Não foi possível excluir os formulários. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao excluir formulários: {error}', 'error')
            
        return redirect(url_for('dashboard.index'))
    
    # Single form deletion by short_id
    success, deleted_info, error = delete_form_result_by_short_id(short_id, user_id)
    if success:
        flash('Resultado(s) excluído(s) com sucesso', 'success')
    else:
        flash('Não foi possível excluir o resultado. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao excluir: {error}', 'error')
    
    return redirect(url_for('dashboard.index'))


@bp.route('/<short_id>/pdf')
def download_result_pdf(short_id):
    """Download result as PDF"""
    # Get the form result by short_id
    form_result = FormResult.get_by_short_id(short_id)
    
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Check permissions using shared helper function
    is_authorized, is_shared_view, token, share_id = check_result_access(form_result, allow_internal_request=False)
    
    if not is_authorized:
        flash('Por favor, faça login para acessar este resultado.', 'error')
        return redirect(url_for('auth.login'))
    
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
    
    # Use the centralized service to prepare template variables
    from app.services.result_template_service import ResultTemplateService
    
    patient_name, professional_name, is_self_evaluation = ResultTemplateService.get_patient_and_professional_info(result, form_result)
    
    # Note: PDF generation doesn't need the full template processing since it uses Playwright
    # to load the actual result page with print_mode=1, but we keep this for consistency
    form_display_name = ResultTemplateService.get_form_display_name(result['form_name'])
    
    # Check cache first for PDF
    from app.services.cache_management_service import CacheManagementService
    cache_service = CacheManagementService()
    
    cached_pdf = cache_service.get_cached_pdf(short_id)
    if cached_pdf:
        logger.info(f"Serving cached PDF for {short_id}")
        return Response(
            cached_pdf,
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'attachment; filename=resultado_{short_id}.pdf',
                'Cache-Control': 'public, max-age=86400'  # Cache in browser for 1 day
            }
        )
    
    # Generate PDF using Playwright (expensive operation)
    print(f"[PDF DEBUG] Starting PDF generation for form: {result['form_name']}")
    print(f"[PDF DEBUG] Result data keys: {list(result.keys()) if result else 'None'}")
    print(f"[PDF DEBUG] Is self-evaluation: {is_self_evaluation}")
    
    try:
        from app.blueprints.results.pdf_utils import generate_pdf_response_from_url
        # Generate PDF - pass token/share_id if it's a shared view
        pdf_token = None
        pdf_share_id = None
        if is_shared_view:
            if token:
                pdf_token = token
            elif share_id:
                pdf_share_id = share_id
        pdf_response = generate_pdf_response_from_url(short_id, patient_name, form_display_name, token=pdf_token, share_id=pdf_share_id)
        
        # Extract PDF content and cache it
        pdf_content = pdf_response.get_data()
        cache_service.cache_pdf(short_id, pdf_content)
        
        logger.info(f"Generated and cached PDF for {short_id} (self-eval: {is_self_evaluation})")
        return pdf_response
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
    user = db.session.get(User, user_id)
    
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
            
            # Frontend expects confirm_url to redirect user to confirmation page (already-sent message + Reenviar)
            confirm_url = url_for('results.prepare_send_result', short_id=short_id)
            return jsonify({
                'success': False,
                'confirm_resend': True,
                'confirm_url': confirm_url,
                'last_sent': TimeService.format_datetime(last_log.sent_at, 'datetime-full'),
                'form_name': form_display_name
            })
    
    # Get form result data
    from app.blueprints.forms.utils import get_form_result_by_short_id
    success, result, error = get_form_result_by_short_id(short_id)
    
    if not success:
        return jsonify({'success': False, 'error': 'Não foi possível carregar o resultado. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao recuperar resultado: {error}'}), 500
    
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
            attach_pdf=attach_pdf,
            form_result_obj=form_result  # Pass form_result to determine self-evaluation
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
            
            # Set flash message for display after redirect
            flash('O resultado foi enviado com sucesso!', 'success')
            
            return jsonify({'success': True, 'message': 'Email enviado com sucesso'})
        else:
            # Set flash message for error
            flash('Erro ao enviar email. Por favor, tente novamente.', 'error')
            return jsonify({'success': False, 'error': 'Erro ao enviar email'}), 500
    except Exception as e:
        current_app.logger.error('Error sending result email: %s', describe_error(e))
        # Set flash message for error
        flash('Não foi possível enviar o e-mail. Tente novamente.', 'error')
        return jsonify({'success': False, 'error': 'Não foi possível enviar o e-mail. Tente novamente.'}), 500


@bp.route('/<short_id>')
def view_result(short_id):
    """View detailed results for a completed form."""
    # Check for print mode parameter
    is_print_mode = request.args.get('print_mode') == '1'
    
    if is_print_mode:
        print(f"[VIEW RESULT] Print mode detected - Remote addr: {request.remote_addr}")
    
    # Get the form result by short_id
    form_result = FormResult.get_by_short_id(short_id)
    
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Check permissions using shared helper function (allow internal requests for PDF generation)
    is_authorized, is_shared_view, token, share_id = check_result_access(form_result, allow_internal_request=is_print_mode)
    
    if not is_authorized:
        flash('Por favor, faça login para acessar este resultado.', 'error')
        return redirect(url_for('auth.login'))
    
    # Check if this is an internal request (Playwright for PDF generation)
    internal = is_print_mode and is_internal_request()
    
    # Check cache first for completed result
    from app.services.cache_management_service import CacheManagementService
    cache_service = CacheManagementService()
    
    result = cache_service.get_completed_form_result(form_result.id)
    if not result:
        # Fallback to database query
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
    
    # Get user_id for template
    if internal:
        user_id = result.get('professional_id')
    else:
        user_id = session.get('user_id')
        
    # Use the centralized service to prepare template variables
    from app.services.result_template_service import ResultTemplateService
    
    patient_name, professional_name, is_self_evaluation = ResultTemplateService.get_patient_and_professional_info(result, form_result)
    
    template_vars = ResultTemplateService.prepare_template_vars(
        result=result,
        patient_name=patient_name,
        professional_name=professional_name,
        is_shared_view=is_shared_view,
        is_print_mode=is_print_mode,
        include_share_url=not internal,
        user_id=user_id,
        form_result_obj=form_result
    )
    
    # Add is_self_evaluation flag to template vars
    template_vars['is_self_evaluation'] = is_self_evaluation
    
    # Add form_name for template selection
    template_vars['form_name'] = result['form_name']
    
    # Add token/share_id for shared views (needed for PDF download links)
    if is_shared_view:
        template_vars['token'] = token
        template_vars['share_id'] = share_id
    else:
        template_vars['token'] = None
        template_vars['share_id'] = None
    
    # Return the form-specific result template
    return render_template(f'results/{result["form_name"]}/view_result.html', **template_vars)

@bp.route('/regenerate-share-token/<short_id>', methods=['POST'])
def regenerate_share_token(short_id):
    """Regenerate share token for a result"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Usuário não autenticado'}), 401
    
    user_id = session['user_id']
    is_admin = current_user_is_admin()
    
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
        current_app.logger.error('Error regenerating the share token: %s', describe_error(e))
        return jsonify({'success': False, 'error': 'Não foi possível gerar um novo link. Tente novamente.'}), 500

@bp.route('/reenviar')
def reenviar():
    """Portuguese alias for result_resend_confirm"""
    return result_resend_confirm()

@bp.route('/<short_id>/enviar', methods=['GET', 'POST'])
def prepare_send_result(short_id):
    """Prepare to send result email - show confirmation page. GET so confirm_url redirect works."""
    if 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    is_admin = current_user_is_admin()
    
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
        patient = db.session.get(Patient, form_result.patient_id)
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
    form_result = db.session.get(FormResult, result_id)
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Check authorization
    user_id = session['user_id']
    if str(user_id) != form_result.professional_id and not current_user_is_admin():
        flash('Não autorizado.', 'error')
        return redirect(url_for('dashboard.index'))
    
    # Get form name for display
    success, result, error = get_form_result(result_id)
    if not success:
        flash('Não foi possível carregar o resultado. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao recuperar resultado: {error}', 'error')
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
