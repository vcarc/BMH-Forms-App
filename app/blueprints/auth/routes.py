from flask import render_template, redirect, url_for, request, flash, session, current_app, jsonify
from flask_login import login_user, logout_user, current_user, login_required
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.urls import url_parse
from datetime import datetime, timedelta
import logging

from app.blueprints.auth import bp
from app.blueprints.auth.utils import (
    validate_cpf,
    validate_password_strength,
    validate_email_format,
    validate_name_format,
    sanitize_input,
    generate_email_verification_token,
    validate_email_verification_token,
    generate_reset_token,
    validate_reset_token,
    send_confirmation_email,
    send_reset_email,
    mask_email,
    verify_recaptcha,
    get_login_attempts_db,
    record_login_attempt_db,
    clear_login_attempts_db,
    is_recaptcha_configured,
    get_reset_attempts_db,
    record_reset_attempt_db
)
from app.extensions import db
from app.models import User, CVSMember, EmailVerificationToken, PasswordResetToken

@bp.route('/')
def index():
    return redirect(url_for('auth.login'))

@bp.route('/login', methods=['GET', 'POST'])
def login():
    # First check if user is already logged in
    if 'user_email' in session:
        return redirect(url_for('home.home'))

    if request.method == 'POST':
        # Sanitize and validate email input
        email_raw = request.form.get('email', '')
        email_validation = validate_email_format(email_raw)
        
        if not email_validation['valid']:
            flash(email_validation['message'], 'error')
            return render_template('auth/login.html', prefill_email=email_raw)
        
        email = email_validation['email']
        
        # Sanitize password (but don't validate strength for login)
        password = sanitize_input(request.form.get('password', ''), max_length=128, allow_html=True)
        
        if not password:
            flash('Senha é obrigatória.', 'error')
            return render_template('auth/login.html', prefill_email=email)

        # CRITICAL: Check password FIRST before rate limiting
        # This ensures legitimate users with correct passwords can always login,
        # even if they're in cooldown (they may have been unblocked or cooldown expired)
        user = User.query.filter_by(email=email).first()
        password_correct = user and user.check_password(password)
        
        # Get rate limiting info
        login_rate_limit = get_login_attempts_db(email)
        current_attempts = login_rate_limit['attempts_count']
        free_attempts = login_rate_limit['free_attempts']
        requires_captcha = login_rate_limit['requires_captcha']
        
        # Get reCAPTCHA token (but don't verify yet - we'll check password first)
        recaptcha_token = request.form.get('g-recaptcha-response') or request.form.get('recaptcha_token')
        
        # If password is correct, allow login immediately (bypass cooldown)
        # This is the key fix: correct password = always allow, regardless of cooldown
        
        # Handle based on password result
        if password_correct:
            # CORRECT PASSWORD - Use reCAPTCHA score for risk assessment, not hard blocking
            # This ensures legitimate users can always login with correct credentials
            if requires_captcha:
                recaptcha_valid, recaptcha_score, error_msg = verify_recaptcha(recaptcha_token, 'login')
                
                # Log reCAPTCHA score for security monitoring (but don't block)
                if recaptcha_score is not None:
                    if recaptcha_score < 0.3:
                        # Very low score - log for security monitoring
                        current_app.logger.warning(
                            f"Very low reCAPTCHA score for successful login: {mask_email(email)} "
                            f"(score: {recaptcha_score:.2f}) - Consider requiring additional verification"
                        )
                    elif recaptcha_score < 0.5:
                        # Low score - log for monitoring
                        current_app.logger.info(
                            f"Low reCAPTCHA score for successful login: {mask_email(email)} "
                            f"(score: {recaptcha_score:.2f})"
                        )
                    else:
                        # Good score
                        current_app.logger.info(
                            f"Successful login with good reCAPTCHA score: {mask_email(email)} "
                            f"(score: {recaptcha_score:.2f})"
                        )
                
                # If reCAPTCHA token is missing or invalid, log but don't block
                if not recaptcha_valid:
                    current_app.logger.warning(
                        f"reCAPTCHA verification failed for successful login: {mask_email(email)} "
                        f"(error: {error_msg}) - Allowing login but logging for security"
                    )
            
            # Always allow login with correct password (reCAPTCHA is just for risk assessment)
            clear_login_attempts_db(email)
            
            # Check if the user has confirmed their email
            if not user.is_confirmed:
                flash((
                    'Esta conta ainda não foi confirmada. '
                    'Verifique seu e-mail ou '
                    '<form action="' + url_for("auth.resend_confirmation") + '" method="POST" style="display:inline;">'
                    f'<input type="hidden" name="email" value="{email}">'
                    '<button type="submit" class="text-blue-600 hover:text-blue-800 font-medium bg-transparent border-0 p-0">'
                    'Reenviar e-mail de confirmação</button></form>.'
                ), 'warning')
                return render_template('auth/login.html', prefill_email=email)

            session.permanent = True
            session['user_email'] = email
            session['user_id'] = user.id
            session['is_cvs_member'] = user.is_cvs_member
            session['is_admin'] = user.is_admin
            session['full_name'] = user.full_name
            return redirect(url_for('home.home'))
        else:
            # WRONG PASSWORD - Check cooldown and reCAPTCHA
            # Only block wrong passwords if in cooldown or reCAPTCHA fails
            
            # Check if user is in cooldown (only for wrong passwords)
            if login_rate_limit['is_in_cooldown']:
                # User is in cooldown - show time remaining
                remaining_min = login_rate_limit['remaining_minutes']
                remaining_sec = login_rate_limit['remaining_seconds']
                
                if remaining_min > 0:
                    time_msg = f"{remaining_min} minuto{'s' if remaining_min != 1 else ''}"
                    if remaining_sec > 0:
                        time_msg += f" e {remaining_sec} segundo{'s' if remaining_sec != 1 else ''}"
                else:
                    time_msg = f"{remaining_sec} segundo{'s' if remaining_sec != 1 else ''}"
                
                flash(f'Muitas tentativas. Aguarde {time_msg} antes de tentar novamente.', 'warning')
                
                return render_template('auth/login.html', 
                                     is_rate_limited=True,
                                     remaining_minutes=remaining_min,
                                     remaining_seconds=remaining_sec,
                                     prefill_email=email)
            
            # Not in cooldown, but wrong password - use reCAPTCHA to help block bots
            if requires_captcha:
                recaptcha_valid, recaptcha_score, error_msg = verify_recaptcha(recaptcha_token, 'login')
                
                # Block if reCAPTCHA verification fails (missing token or API error)
                if not recaptcha_valid:
                    record_login_attempt_db(email)
                    current_app.logger.warning(
                        f"Login blocked: wrong password + reCAPTCHA failed: {mask_email(email)} "
                        f"(error: {error_msg})"
                    )
                    flash('Falha na verificação de segurança. Tente novamente.', 'error')
                    return render_template('auth/login.html',
                                         requires_captcha=True,
                                         captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'),
                                         prefill_email=email)
                
                # If reCAPTCHA passed but score is very low, also block (likely bot)
                if recaptcha_score is not None and recaptcha_score < 0.3:
                    record_login_attempt_db(email)
                    current_app.logger.warning(
                        f"Login blocked: wrong password + very low reCAPTCHA score: {mask_email(email)} "
                        f"(score: {recaptcha_score:.2f})"
                    )
                    flash('Falha na verificação de segurança. Tente novamente.', 'error')
                    return render_template('auth/login.html',
                                         requires_captcha=True,
                                         captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'),
                                         prefill_email=email)
            
            # Normal failed login (wrong password, reCAPTCHA OK or not required)
            # FAILED LOGIN - Record attempt first, then show messaging based on updated count
            record_login_attempt_db(email)
            
            # Get updated attempt information after recording
            updated_rate_limit = get_login_attempts_db(email)
            current_attempts = updated_rate_limit['attempts_count']
            remaining_free = free_attempts - current_attempts
            
            # Check if user is now in cooldown after this attempt
            if updated_rate_limit['is_in_cooldown']:
                # User has exceeded free attempts and is now in cooldown
                remaining_min = updated_rate_limit['remaining_minutes']
                remaining_sec = updated_rate_limit['remaining_seconds']
                
                if remaining_min > 0:
                    time_msg = f"{remaining_min} minuto{'s' if remaining_min != 1 else ''}"
                    if remaining_sec > 0:
                        time_msg += f" e {remaining_sec} segundo{'s' if remaining_sec != 1 else ''}"
                else:
                    time_msg = f"{remaining_sec} segundo{'s' if remaining_sec != 1 else ''}"
                
                flash(f'E-mail ou senha inválidos. Conta bloqueada por {time_msg}. <a href="' + url_for('auth.forgot_password') + '?email=' + email + '" class="hover:underline">Esqueceu sua senha?</a> ou <a href="' + url_for('auth.criar_conta') + '" class="hover:underline">Crie sua conta.</a>', 'error')
                
                return render_template('auth/login.html', 
                                     is_rate_limited=True,
                                     remaining_minutes=remaining_min,
                                     remaining_seconds=remaining_sec,
                                     prefill_email=email)
            
            # Calculate user-facing remaining attempts (total of 4 attempts expected)
            total_expected_attempts = 4
            user_remaining = total_expected_attempts - current_attempts
            
            if current_attempts <= free_attempts:
                # Still within free attempts - show progressive messaging
                if remaining_free > 0:
                    # Show remaining attempts without forgot password link for first attempt only  
                    if current_attempts == 1:
                        flash(f'E-mail ou senha inválidos. Restam {remaining_free} tentativa{"s" if remaining_free != 1 else ""}. <a href="' + url_for('auth.forgot_password') + '?email=' + email + '" class="hover:underline">Esqueceu sua senha?</a> ou <a href="' + url_for('auth.criar_conta') + '" class="hover:underline">Crie sua conta.</a>', 'error')
                    else:
                        # From 2nd attempt onwards, show forgot password link
                        flash(f'E-mail ou senha inválidos. Restam {remaining_free} tentativa{"s" if remaining_free != 1 else ""}. <a href="' + url_for('auth.forgot_password') + '?email=' + email + '" class="hover:underline">Esqueceu sua senha?</a> ou <a href="' + url_for('auth.criar_conta') + '" class="hover:underline">Crie sua conta.</a>', 'error')
                else:
                    # Last free attempt was just used (attempt 2) - show "1 tentativa" message
                    flash('E-mail ou senha inválidos. Restam 1 tentativa. <a href="' + url_for('auth.forgot_password') + '?email=' + email + '" class="hover:underline">Esqueceu sua senha?</a> ou <a href="' + url_for('auth.criar_conta') + '" class="hover:underline">Crie sua conta.</a>', 'error')
            else:
                # Exceeded free attempts - mention timing and prominent forgot password
                flash(f'E-mail ou senha inválidos. Restam {user_remaining} tentativa{"s" if user_remaining != 1 else ""}. <a href="' + url_for('auth.forgot_password') + '?email=' + email + '" class="hover:underline">Esqueceu sua senha?</a> ou <a href="' + url_for('auth.criar_conta') + '" class="hover:underline">Crie sua conta.</a>', 'error')
            
            # Check if CAPTCHA will be required for next attempt
            next_requires_captcha = updated_rate_limit.get('requires_captcha', False)
            
            return render_template('auth/login.html',
                                 prefill_email=email,
                                 requires_captcha=next_requires_captcha,
                                 captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'))
    
    # GET request - check if user has active rate limiting
    email = sanitize_input(request.args.get('email', ''), max_length=254)
    if email:
        login_rate_limit = get_login_attempts_db(email)
        if login_rate_limit['is_in_cooldown']:
            return render_template('auth/login.html',
                                 is_rate_limited=True,
                                 remaining_minutes=login_rate_limit['remaining_minutes'],
                                 remaining_seconds=login_rate_limit['remaining_seconds'],
                                 prefill_email=email)
        
        # Check if CAPTCHA should be shown
        requires_captcha = login_rate_limit['requires_captcha']
        if requires_captcha:
            return render_template('auth/login.html',
                                 prefill_email=email,
                                 requires_captcha=True,
                                 captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'))
    
    return render_template('auth/login.html', prefill_email=email)

@bp.route('/criar-conta', methods=['GET', 'POST'])
def criar_conta():
    if request.method == 'POST':
        # Get and sanitize form data
        cpf_raw = request.form.get('cpf', '')
        email_raw = request.form.get('email', '')
        password_raw = request.form.get('password', '')
        confirm_password_raw = request.form.get('confirm_password', '')
        full_name_raw = request.form.get('full_name', '')
        is_cvs_member = request.form.get('is_cvs_member') == 'true'
        id_dav_raw = request.form.get('id_dav', '')
        
        # Validate and sanitize inputs
        email_validation = validate_email_format(email_raw)
        if not email_validation['valid']:
            flash(email_validation['message'], 'error')
            return redirect(url_for('auth.criar_conta'))
        email = email_validation['email']
        
        name_validation = validate_name_format(full_name_raw)
        if not name_validation['valid']:
            flash(name_validation['message'], 'error')
            return redirect(url_for('auth.criar_conta'))
        full_name = name_validation['name']
        
        # Sanitize other inputs
        password = sanitize_input(password_raw, max_length=128, allow_html=True)
        confirm_password = sanitize_input(confirm_password_raw, max_length=128, allow_html=True)
        id_dav = sanitize_input(id_dav_raw, max_length=50) if id_dav_raw else None
        
        # Validate password strength
        password_validation = validate_password_strength(password)
        if not password_validation['valid']:
            flash(password_validation['message'], 'error')
            return redirect(url_for('auth.criar_conta'))
        
        # Check password confirmation
        if password != confirm_password:
            flash('As senhas não coincidem.', 'error')
            return redirect(url_for('auth.criar_conta'))
        
        # Validate CPF
        cpf_validation = validate_cpf(cpf_raw)
        if not cpf_validation['valid']:
            flash(cpf_validation['message'], 'error')
            return redirect(url_for('auth.criar_conta'))
        
        cpf = cpf_validation['cpf']
        
        # The validate_cpf function already handled all the validation logic
        # We should trust its result and use the information it provides
        user_exists = cpf_validation.get('user_exists', False)
        is_member = cpf_validation.get('is_member', False)
        
        # Get the existing user if they exist (validate_cpf already verified they can proceed)
        existing_user = User.query.filter_by(cpf=cpf).first() if user_exists else None
        
        # Check if member exists in CVS database  
        member = CVSMember.query.filter_by(cpf=cpf).first()
        
        # Check if email already exists
        existing_email = User.query.filter_by(email=email).first()
        if existing_email and existing_email.cpf != cpf:
            flash('Um usuário com este email já existe.', 'error')
            return redirect(url_for('auth.criar_conta'))
        
        try:
            if existing_user:
                # Update existing pre-registered user
                user = existing_user
                user.email = email
                user.full_name = full_name or (member.full_name if member else user.full_name)
                user.is_cvs_member = bool(member and member.id_dav)
                user.set_password(password)
            else:
                # Create new user
                user = User(
                    cpf=cpf,
                    email=email,
                    full_name=full_name or (member.full_name if member else ''),
                    is_cvs_member=bool(member and member.id_dav),
                    is_preregistered=True  # Mark as pre-registered since they're in CVS
                )
                user.set_password(password)
                db.session.add(user)
            
            # Generate confirmation token
            token = generate_email_verification_token(user)
            
            # Commit changes
            db.session.commit()
            
            # Send confirmation email
            send_confirmation_email(user, token)
            
            # Show success message
            flash('Conta criada com sucesso! Por favor, verifique seu email para confirmar sua conta.', 'success')
            return redirect(url_for('auth.login'))
            
        except Exception as e:
            db.session.rollback()
            flash('Erro ao criar conta. Por favor, tente novamente.', 'error')
            print(f"Error creating account: {str(e)}")
            return redirect(url_for('auth.criar_conta'))
    
    return render_template('auth/criar_conta.html')

@bp.route('/verificar-cpf', methods=['POST'])
def verificar_cpf():
    cpf_raw = request.form.get('cpf', '')
    # The validate_cpf function now includes sanitization
    result = validate_cpf(cpf_raw)
    return result

@bp.route('/verificar-senha', methods=['POST'])
def verificar_senha():
    password_raw = request.form.get('password', '')
    # Sanitize password but allow all characters (don't escape HTML for password validation)
    password = sanitize_input(password_raw, max_length=128, allow_html=True)
    result = validate_password_strength(password)
    return result

@bp.route('/verificar-email', methods=['POST'])
def verificar_email():
    """AJAX endpoint to check if email already exists"""
    email_raw = request.form.get('email', '')
    
    # Validate email format
    email_validation = validate_email_format(email_raw)
    if not email_validation['valid']:
        return jsonify({
            'valid': False,
            'message': email_validation['message'],
            'email_exists': False
        })
    
    email = email_validation['email']
    
    # Check if email already exists
    existing_user = User.query.filter_by(email=email).first()
    
    if existing_user:
        # Check if user has password (is fully registered)
        if existing_user.password_hash:
            return jsonify({
                'valid': False,
                'message': 'Um usuário com este email já existe.',
                'email_exists': True,
                'login_url': url_for('auth.login', prefill_email=email)
            })
        else:
            # User exists but has no password (pre-registered user)
            # Allow them to complete registration
            return jsonify({
                'valid': True,
                'message': 'Email disponível para completar registro.',
                'email_exists': True,
                'is_preregistered': True
            })
    
    return jsonify({
        'valid': True,
        'message': 'Email disponível.',
        'email_exists': False
    })

@bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('auth.login'))

@bp.route('/confirmar-email/<token>')
def confirm_email(token):
    # Sanitize the token parameter
    clean_token = sanitize_input(token, max_length=100, allow_html=True)
    
    # Validate the email verification token using new architecture
    is_valid, user = validate_email_verification_token(clean_token)
    
    if not is_valid or not user:
        flash('Link de confirmação inválido ou expirado.', 'error')
        return redirect(url_for('auth.login'))
    
    # Mark user as confirmed
    user.is_confirmed = True
    
    # Mark the token as used
    token_record = EmailVerificationToken.query.filter_by(
        token=clean_token,
        is_used=False
    ).first()
    
    if token_record:
        token_record.mark_as_used()
    
    db.session.commit()
    
    flash('E-mail confirmado com sucesso! Agora você pode fazer login.', 'success')
    return redirect(url_for('auth.login'))

@bp.route('/reenviar-confirmacao', methods=['POST'])
def resend_confirmation():
    # Check if user is logged in via session
    if 'user_id' in session:
        user = db.session.get(User, session['user_id'])
    else:
        # Check if email was provided in form (fallback)
        email_raw = request.form.get('email', '')
        if email_raw:
            email_validation = validate_email_format(email_raw)
            if email_validation['valid']:
                user = User.query.filter_by(email=email_validation['email']).first()
            else:
                flash('E-mail inválido.', 'error')
                return redirect(url_for('auth.login'))
        else:
            flash('Por favor, faça login primeiro.', 'error')
            return redirect(url_for('auth.login'))
    
    if not user:
        flash('Usuário não encontrado.', 'error')
        return redirect(url_for('auth.login'))
    
    if user.is_confirmed:
        flash('Seu e-mail já foi confirmado.', 'info')
        return redirect(url_for('home.home'))
    
    # Generate new confirmation token
    token = generate_email_verification_token(user)
    
    # Send confirmation email
    if send_confirmation_email(user, token):
        flash('Um novo e-mail de confirmação foi enviado.', 'success')
    else:
        flash('Erro ao enviar e-mail de confirmação. Por favor, tente novamente.', 'error')
    
    return redirect(url_for('auth.login'))

@bp.route('/esqueci-senha', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email_raw = request.form.get('email', '')
        
        # Validate and sanitize email input
        email_validation = validate_email_format(email_raw)
        if not email_validation['valid']:
            flash(email_validation['message'], 'error')
            return render_template('auth/forgot_password.html')
        
        email = email_validation['email']
        
        # SECURITY: Always check rate limiting first, regardless of user existence
        session_rate_limit = get_reset_attempts_db(email)
        
        if session_rate_limit['is_in_cooldown']:
            # User is blocked - calculate remaining time
            remaining_min = session_rate_limit['remaining_minutes']
            remaining_sec = session_rate_limit['remaining_seconds']
            delay_minutes = session_rate_limit['delay_minutes']
            
            if remaining_min > 0:
                time_msg = f"{remaining_min} minuto{'s' if remaining_min != 1 else ''}"
                if remaining_sec > 0:
                    time_msg += f" e {remaining_sec} segundo{'s' if remaining_sec != 1 else ''}"
            else:
                time_msg = f"{remaining_sec} segundo{'s' if remaining_sec != 1 else ''}"
            
            flash(f'Muitas tentativas. Aguarde {time_msg} antes de tentar novamente.', 'warning')
            
            # Pass the cooldown info to template for form disabling
            return render_template('auth/forgot_password.html', 
                                 is_rate_limited=True,
                                 remaining_minutes=remaining_min,
                                 remaining_seconds=remaining_sec)
        
        # Check current attempt count and show progressive warnings
        current_attempts = session_rate_limit['attempts_count']
        next_delay = session_rate_limit.get('next_delay_minutes', 1)
        
        # reCAPTCHA verification for attempts 2+ (progressive protection)
        # Only require CAPTCHA if it's actually configured
        requires_captcha = (current_attempts >= 1) and is_recaptcha_configured()
        
        if requires_captcha:
            recaptcha_token = request.form.get('g-recaptcha-response') or request.form.get('recaptcha_token')
            is_valid, score, error_msg = verify_recaptcha(recaptcha_token, 'forgot_password')
            
            if not is_valid:
                # CAPTCHA failed - show generic message without revealing details
                current_app.logger.warning(f"reCAPTCHA failed for {mask_email(email)}: {error_msg}")
                flash('Falha na verificação de segurança. Tente novamente.', 'error')
                return render_template('auth/forgot_password.html', 
                                     requires_captcha=True,
                                     captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'))
        
        # Show progressive warning messages based on what the NEXT delay will be
        next_attempt_number = current_attempts + 1  # This will be the new count after recording
        if current_attempts == 0:  # This will be attempt #1 - no warning
            pass
        elif current_attempts == 1:  # This will be attempt #2 - warn about 3 minute delay
            flash(f'Atenção: Após esta tentativa, você precisará aguardar 3 minutos.', 'info')
        elif current_attempts == 2:  # This will be attempt #3 - warn about 10 minute delay  
            flash(f'Última tentativa antes do bloqueio de 10 minutos!', 'warning')
        
        # Record the attempt in session (for rate limiting)
        record_reset_attempt_db(email)
        
        # Get updated attempt information after recording for CAPTCHA calculation
        updated_session_rate_limit = get_reset_attempts_db(email)
        
        # Now check if user exists and send email if appropriate
        user = User.query.filter_by(email=email).first()
        
        # Only send reset email to users who have:
        # 1. Completed registration (have password_hash)  
        # 2. Confirmed their email
        if user and user.password_hash and user.is_confirmed:
            # Generate reset token using the old working method (stored in User model)
            token = generate_reset_token(user)
            # Send reset email (don't check if it succeeds - for security)
            send_reset_email(user, token)
        
        # Always use the same generic response message for security
        flash('Se um usuário com este email existir, um link de redefinição será enviado.', 'info')
        
        # Check if we need to show CAPTCHA for next attempt (use updated count)
        next_requires_captcha = updated_session_rate_limit.get('requires_captcha', False)
        
        return render_template('auth/forgot_password.html',
                             requires_captcha=next_requires_captcha,
                             captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'))
    
    # GET request - check if user is currently rate limited
    if request.method == 'GET':
        # Only show form disable if user is actively blocked
        email_raw = request.args.get('email', '')
        email = sanitize_input(email_raw, max_length=254) if email_raw else ''
        
        if email:
            session_rate_limit = get_reset_attempts_db(email)
            if session_rate_limit['is_in_cooldown']:
                return render_template('auth/forgot_password.html', 
                                     is_rate_limited=True,
                                     remaining_minutes=session_rate_limit['remaining_minutes'],
                                     remaining_seconds=session_rate_limit['remaining_seconds'])
        
        # Check if CAPTCHA should be shown based on current attempts
        current_attempts = session_rate_limit.get('attempts_count', 0) if email else 0
        show_captcha = (current_attempts >= 1) and is_recaptcha_configured()  # Only require if configured
        
        return render_template('auth/forgot_password.html',
                             requires_captcha=show_captcha,
                             captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'))
    
    return render_template('auth/forgot_password.html')

@bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    """Reset password using the new PasswordResetToken architecture"""
    # Sanitize the token parameter
    clean_token = sanitize_input(token, max_length=100, allow_html=True)
    
    # Validate the password reset token using new architecture
    is_valid, user = validate_reset_token(clean_token)
    
    if not is_valid or not user:
        flash('Link de redefinição de senha inválido ou expirado.', 'error')
        return redirect(url_for('auth.login'))
    
    if request.method == 'POST':
        password_raw = request.form.get('password', '')
        
        # Sanitize password input
        password = sanitize_input(password_raw, max_length=128, allow_html=True)
        
        # Validate password strength
        password_result = validate_password_strength(password)
        if not password_result['valid']:
            flash(password_result['message'], 'error')
            return render_template('auth/reset_password.html', token=clean_token)
        
        try:
            # Update password
            user.set_password(password)
            
            # Mark the token as used
            from app.services.time_service import TimeService
            active_tokens = PasswordResetToken.query.filter_by(
                user_id=user.id,
                is_used=False
            ).filter(
                PasswordResetToken.expires_at > TimeService.get_current_utc()
            ).all()
            
            # Mark all active tokens for this user as used (security measure)
            for token_record in active_tokens:
                if check_password_hash(token_record.token_hash, clean_token):
                    token_record.mark_as_used()
                    break
            
            db.session.commit()
            
            flash('Senha atualizada com sucesso! Agora você pode fazer login.', 'success')
            return redirect(url_for('auth.login'))
            
        except Exception as e:
            db.session.rollback()
            flash('Erro ao atualizar senha. Por favor, tente novamente.', 'error')
            print(f"Error resetting password: {str(e)}")
            return render_template('auth/reset_password.html', token=clean_token)
    
    return render_template('auth/reset_password.html', token=clean_token)

@bp.route('/redefinir-senha/<token>', methods=['GET', 'POST'])
def redefinir_senha(token):
    """Portuguese alias for reset_password"""
    return reset_password(token)
