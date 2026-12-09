from flask import render_template, request, redirect, url_for, flash, session, jsonify
from app.logging_config import UNEXPECTED_ERROR
from app.models import FormResult, Patient, User, OTPCode
from app.blueprints.shared_results import bp
from app.blueprints.shared_results.utils import send_otp_email, generate_otp_code, create_otp_record, validate_otp, claim_otp
from app.services.form_status_service import FormStatusService
from app.services.time_service import TimeService
from app import db, limiter
from datetime import datetime, timedelta, timezone


@bp.route('/verify-share/<share_id>', methods=['GET', 'POST'])
@limiter.limit("10 per minute")  # Limit verification attempts to 10 per minute per IP
def verify_share(share_id):
    """Handle OTP verification for shared results. This route is publicly accessible."""
    form_result = FormResult.query.filter_by(share_id=share_id).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        return redirect(url_for('auth.login'))
    
    # Check if user is logged in and is the professional who sent the form
    if 'user_id' in session:
        user_id = str(session['user_id'])
        if user_id == form_result.professional_id:
            flash('Você não precisa verificar seu email para acessar este resultado. Por favor, acesse o resultado diretamente pelo dashboard.', 'error')
            return redirect(url_for('dashboard.index'))
    
    # If already verified and not expired, redirect to result
    verified_shares = session.get('verified_shares', {})
    if share_id in verified_shares:
        expires_at = datetime.fromisoformat(verified_shares[share_id])
        # Convert to UTC-aware for comparison with TimeService
        expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at > TimeService.get_current_utc():
            return redirect(url_for('shared_results.view_shared_result', share_id=share_id))
        else:
            # Clear expired verification
            del verified_shares[share_id]
            session['verified_shares'] = verified_shares
            flash('Link expirado ou inválido.', 'error')
    
    if request.method == 'POST':
        email = request.form.get('email')
        otp = request.form.get('otp')
        
        if not email or not otp:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': 'Por favor, preencha todos os campos.'}), 400
            flash('Por favor, preencha todos os campos.', 'error')
            return redirect(url_for('shared_results.verify_share', share_id=share_id))
            
        # Validate that the email matches the intended recipient
        if form_result.recipient_email and email.lower() != form_result.recipient_email.lower():
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': 'Email não autorizado para acessar este resultado.'}), 403
            flash('Email não autorizado para acessar este resultado.', 'error')
            return redirect(url_for('shared_results.verify_share', share_id=share_id))
        
        # Validate OTP using utils
        is_valid, result = validate_otp(share_id, email, otp)
        if is_valid and not claim_otp(result):
            # Another request consumed the same code between the check and the claim.
            is_valid, result = False, 'Código inválido ou expirado.'

        if not is_valid:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': result}), 400
            flash(result, 'error')
            return redirect(url_for('shared_results.verify_share', share_id=share_id))
        
        # Store verification in session with 30-minute expiration (timezone-naive for compatibility)
        verified_shares = session.get('verified_shares', {})
        expires_utc = TimeService.get_current_utc() + timedelta(minutes=30)
        # Store as timezone-naive to avoid session serialization issues
        verified_shares[share_id] = expires_utc.replace(tzinfo=None).isoformat()
        session['verified_shares'] = verified_shares
        
        flash('Verificação concluída com sucesso!', 'success')
        # Redirect to view result
        return redirect(url_for('shared_results.view_shared_result', share_id=share_id))
    
    return render_template('shared_results/verify_share.html', share_id=share_id)


@bp.route('/request-otp/<share_id>', methods=['POST'])
@limiter.limit("5 per minute")  # Limit OTP requests to 5 per minute per IP
def request_otp(share_id):
    """Request a new OTP code for result verification"""
    form_result = FormResult.query.filter_by(share_id=share_id).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': 'Link inválido ou expirado.'}), 404
        return redirect(url_for('shared_results.verify_share', share_id=share_id))
    
    email = request.form.get('email')
    if not email:
        flash('Email é obrigatório.', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': 'Email é obrigatório.'}), 400
        return redirect(url_for('shared_results.verify_share', share_id=share_id))
        
    # Validate that the email matches the intended recipient
    if form_result.recipient_email and email.lower() != form_result.recipient_email.lower():
        flash('Email não autorizado para acessar este resultado.', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': 'Email não autorizado para acessar este resultado.'}), 403
        return redirect(url_for('shared_results.verify_share', share_id=share_id))
    
    # Generate new OTP code and create record
    otp = generate_otp_code()
    otp_code = create_otp_record(share_id, email, otp)
    
    # Send OTP email using utils (will automatically get patient name)
    if send_otp_email(email, otp):
        flash('Código enviado com sucesso!', 'success')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': True})
        return redirect(url_for('shared_results.verify_share', share_id=share_id))
    else:
        flash('Erro ao enviar código.', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': 'Erro ao enviar código.'}), 500
        return redirect(url_for('shared_results.verify_share', share_id=share_id))


@bp.route('/view-shared-result/<share_id>')
def view_shared_result(share_id):
    """View a shared result after OTP verification. This route is publicly accessible."""
    # Check for print mode parameter
    is_print_mode = request.args.get('print_mode') == '1'
    
    # Check if share is verified and not expired
    verified_shares = session.get('verified_shares', {})
    if share_id not in verified_shares:
        return redirect(url_for('shared_results.verify_share', share_id=share_id))
    
    expires_at = datetime.fromisoformat(verified_shares[share_id])
    # Convert to UTC-aware for comparison with TimeService
    expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= TimeService.get_current_utc():
        # Clear expired verification
        del verified_shares[share_id]
        session['verified_shares'] = verified_shares
        flash('Link expirado ou inválido.', 'error')
        return redirect(url_for('shared_results.verify_share', share_id=share_id))
    
    form_result = FormResult.query.filter_by(share_id=share_id).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        return redirect(url_for('auth.login'))
    
    # Get form result data
    from app.blueprints.forms.utils import get_form_result
    success, result, error = get_form_result(form_result.id)
    
    if not success:
        flash('Não foi possível carregar o resultado. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('auth.login'))
    
    # Use the centralized service to prepare template variables
    from app.services.result_template_service import ResultTemplateService
    
    patient_name, professional_name, is_self_evaluation = ResultTemplateService.get_patient_and_professional_info(result, form_result)
    
    template_vars = ResultTemplateService.prepare_template_vars(
        result=result,
        patient_name=patient_name,
        professional_name=professional_name,
        is_shared_view=True,
        is_print_mode=is_print_mode,
        include_share_url=False,  # Shared views don't need share URLs
        user_id=None,
        form_result_obj=None
    )
    
    # Add is_self_evaluation flag to template vars
    template_vars['is_self_evaluation'] = is_self_evaluation
    
    # Add share_id for PDF download
    template_vars['share_id'] = share_id
    
    # Return the form-specific result template
    return render_template(f'results/{result["form_name"]}/view_result.html', **template_vars)


@bp.route('/shared-result/<token>')
def shared_result(token):
    """View a result using a share token (no login required) - Legacy support"""
    # Check for print mode parameter
    is_print_mode = request.args.get('print_mode') == '1'
    
    # Find the form result by share token
    form_result = FormResult.query.filter_by(share_token=token).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        return redirect(url_for('auth.login'))
    
    result_id = form_result.id
    
    # Get the form result data
    from app.blueprints.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        flash('Não foi possível carregar o resultado. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('auth.login'))
    
    # Use the centralized service to prepare template variables
    from app.services.result_template_service import ResultTemplateService
    
    patient_name, professional_name, is_self_evaluation = ResultTemplateService.get_patient_and_professional_info(result, form_result)
    
    template_vars = ResultTemplateService.prepare_template_vars(
        result=result,
        patient_name=patient_name,
        professional_name=professional_name,
        is_shared_view=True,
        is_print_mode=is_print_mode,
        include_share_url=False,  # Legacy shared views don't need share URLs
        user_id=None,
        form_result_obj=None
    )
    
    # Add is_self_evaluation flag to template vars
    template_vars['is_self_evaluation'] = is_self_evaluation
    
    # Add legacy-specific variables
    template_vars['token'] = token  # Pass the token to the template for any actions that need it
    template_vars['pdf_download_url'] = url_for('results.download_result_pdf', short_id=result['short_id'], token=token)
    
    # Render the result template directly - no redirect, keep the token in the URL
    return render_template(f'results/{result["form_name"]}/view_result.html', **template_vars) 
