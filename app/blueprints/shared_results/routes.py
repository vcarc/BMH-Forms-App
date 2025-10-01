from flask import render_template, request, redirect, url_for, flash, session, jsonify
from app.models import FormResult, Patient, User, OTPCode
from app.blueprints.shared_results import bp
from app.blueprints.shared_results.utils import send_otp_email, generate_otp_code, create_otp_record, validate_otp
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
        
        if not is_valid:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': result}), 400
            flash(result, 'error')
            return redirect(url_for('shared_results.verify_share', share_id=share_id))
        
        otp_code = result
        
        # Mark OTP as used
        otp_code.is_used = True
        db.session.commit()
        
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
    if expires_at < TimeService.get_current_utc():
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
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('auth.login'))
    
    # Get patient information using the new patient_id relationship
    patient = None
    if form_result.patient_id:
        patient = Patient.query.get(form_result.patient_id)
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get professional information
    professional = User.query.get(result['professional_id']) if result['professional_id'] else None
    professional_name = professional.full_name if professional else "Não especificado"
    
    # Determine which template to use based on form type
    if result['form_name'] == 'form1':
        from app.blueprints.forms.form1.questions import QUESTIONS
        from app.blueprints.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
        from app.blueprints.forms.utils import format_readiness_score
        
        form_display_name = 'Escala de Estágios de Mudança'
        
        # Process responses with latest scoring algorithm
        form_data = result['form_data']
        latest_result_data = process_responses(form_data)
        
        return render_template(
            'results/form1/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name=form_display_name,
            questions=QUESTIONS,
            score_data=latest_result_data['scores'],
            form_data=form_data,
            subscale_mapping=QUESTION_MAPPING,
            omit_questions=OMIT_QUESTIONS,
            radar_chart_data=latest_result_data['radar_chart'],
            format_readiness_score=format_readiness_score,
            is_shared_view=True,
            is_print_mode=is_print_mode
        )
    elif result['form_name'] == 'form2':
        from app.blueprints.forms.form2.questions import QUESTIONS
        return render_template(
            'results/form2/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name='Roda da Saúde',
            questions=QUESTIONS,
            form_data=result['form_data'],
            is_shared_view=True,
            is_print_mode=is_print_mode
        )
    elif result['form_name'] == 'form3':
        from app.blueprints.forms.form3.questions import QUESTIONS
        return render_template(
            'results/form3/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name='Rastreamento Metabólico',
            questions=QUESTIONS,
            form_data=result['form_data'],
            is_shared_view=True,
            is_print_mode=is_print_mode
        )
    elif result['form_name'] == 'form4':
        from app.blueprints.forms.form4.questions import QUESTIONS
        return render_template(
            'results/form4/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name='DASS-21',
            questions=QUESTIONS,
            form_data=result['form_data'],
            is_shared_view=True,
            is_print_mode=is_print_mode
        )
    else:
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name=result['form_name'].capitalize(),
            form_data=result['form_data'],
            is_shared_view=True,
            is_print_mode=is_print_mode
        )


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
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('auth.login'))
    
    # Find the patient associated with this result using the new patient_id relationship
    patient = None
    if form_result.patient_id:
        patient = Patient.query.get(form_result.patient_id)
    
    # With our new patient_id system, this should always succeed
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get professional name
    professional = User.query.get(result['professional_id']) if result['professional_id'] else None
    professional_name = professional.full_name if professional else "Não especificado"
    
    # Determine form-specific data and templates based on form type
    form_name = result['form_name']
    template_vars = {
        'result': result,
        'patient_name': patient_name,
        'professional_name': professional_name,
        'is_shared_view': True,
        'is_print_mode': is_print_mode,
        'form_data': result['form_data'] if result['form_data'] else {},
        'token': token  # Pass the token to the template for any actions that need it
    }
    
    # Set form display name based on form type
    if form_name == 'form1':
        template_vars['form_display_name'] = 'Escala de Estágios de Mudança'
        
        # Special handling for form1 (URICA) with charts and data processing
        # Import scoring module and questions for URICA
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
        
        # Recalculate scores with the latest algorithm
        if result['form_data']:
            latest_result_data = process_responses(result['form_data'])
            template_vars.update({
                'score_data': latest_result_data.get('scores', {}),
                'radar_chart_data': latest_result_data.get('radar_chart', '{}'),
            })
        else:
            # Provide empty score_data if form_data is missing
            template_vars.update({
                'score_data': None,
                'radar_chart_data': '{}',
            })
            
    elif form_name == 'form2':
        template_vars['form_display_name'] = 'Roda da Saúde'
        
        # Import questions for Roda da Saúde
        from app.blueprints.forms.form2.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
        
    elif form_name == 'form3':
        template_vars['form_display_name'] = 'Rastreamento Metabólico'
        
        # Import questions for Rastreamento Metabólico
        from app.blueprints.forms.form3.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
        
    elif form_name == 'form4':
        template_vars['form_display_name'] = 'DASS-21'
        
        # Import questions for DASS-21
        from app.blueprints.forms.form4.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    
    else:
        template_vars['form_display_name'] = form_name.capitalize()
    
    # Update PDF download URL to include token (use short_id from result)
    template_vars['pdf_download_url'] = url_for('results.download_result_pdf', short_id=result['short_id'], token=token)
    
    # Render the result template directly - no redirect, keep the token in the URL
    return render_template(f'results/{form_name}/view_result.html', **template_vars) 
