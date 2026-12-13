from flask import render_template, redirect, url_for, request, flash, session, current_app, jsonify
from flask_wtf.csrf import generate_csrf
from markupsafe import Markup
from flask_login import login_user, logout_user, current_user, login_required
from werkzeug.security import generate_password_hash, check_password_hash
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
    record_reset_attempt_db,
    check_rate_limit_cooldown,
    format_cooldown_time_message
)
from app.extensions import db
from app.models import User, CVSMember, EmailVerificationToken, PasswordResetToken
from app.services.auth_service import AuthService

@bp.route('/')
def index():
    return redirect(url_for('auth.login'))

@bp.route('/login', methods=['GET', 'POST'])
def login():
    """Login route - thin controller delegating to AuthService"""
    auth_service = AuthService()
    
    # First check if user is already logged in
    if 'user_email' in session:
        return redirect(url_for('home.home'))

    if request.method == 'POST':
        # Get form data
        email_raw = request.form.get('email', '')
        password = sanitize_input(request.form.get('password', ''), max_length=128, allow_html=True)
        recaptcha_token = request.form.get('g-recaptcha-response') or request.form.get('recaptcha_token')
        
        # Authenticate user using service
        result = auth_service.authenticate_user(email_raw, password, recaptcha_token)
        
        # Handle authentication result
        if result['success']:
            user = result['user']
            
            # Check if the user has confirmed their email
            if not user.is_confirmed:
                flash(Markup(
                    'Esta conta ainda não foi confirmada. '
                    'Verifique seu e-mail ou '
                    '<form action="{action}" method="POST" style="display:inline;">'
                    '<input type="hidden" name="email" value="{email}">'
                    '<button type="submit" class="text-blue-600 hover:text-blue-800 font-medium bg-transparent border-0 p-0">'
                    'Reenviar e-mail de confirmação</button></form>.'
                ).format(action=url_for("auth.resend_confirmation"), email=user.email), 'warning')
                return render_template('auth/login.html', prefill_email=user.email)

            # Create session under a new identifier: one known before login (fixation) or captured later is useless.
            session_data = auth_service.create_user_session(user)
            current_app.session_interface.regenerate(session)
            session.permanent = True
            session.update(session_data)
            
            return redirect(url_for('home.home'))
        else:
            # Authentication failed - show error
            if result.get('flash_message'):
                flash(result['flash_message'], result.get('flash_category', 'error'))
            
            # Render template with context from service
            template_context = result.get('template_context', {})
            return render_template('auth/login.html', **template_context)
    
    # GET request - get login page context
    email = sanitize_input(request.args.get('email', ''), max_length=254)
    context = auth_service.get_login_page_context(email)
    return render_template('auth/login.html', **context)

@bp.route('/csrf-token')
def csrf_token():
    """A current token for this session, so a login form left open can still be submitted."""
    response = jsonify(csrf_token=generate_csrf())
    response.headers['Cache-Control'] = 'no-store'
    return response

TERMS_MESSAGE = 'É necessário aceitar os Termos de Uso e a Política de Privacidade.'


def render_registration_form(field=None, message=None):
    """Show the form again after a rejection: CPF, name and email are kept, passwords never are.

    `field` names the rejected input (as in `validation_errors` of the service) so the page can reopen its step; the
    message is rendered in place by the template. Without a field the message is flashed, as before.
    """
    if message and not field:
        flash(message, 'error')
    values = {
        'cpf': request.form.get('cpf', '')[:20],
        'full_name': request.form.get('full_name', '')[:150],
        'email': request.form.get('email', '')[:254],
    }
    return render_template('auth/criar_conta.html', values=values, error_field=field, error_message=message)


@bp.route('/criar-conta', methods=['GET', 'POST'])
def criar_conta():
    """Registration route - thin controller delegating to AuthService"""
    auth_service = AuthService()
    
    if request.method == 'POST':
        # The browser form checks this too, but only the server can enforce it
        if not request.form.get('terms'):
            return render_registration_form('terms', TERMS_MESSAGE)

        # Get form data
        cpf_raw = request.form.get('cpf', '')
        email_raw = request.form.get('email', '')
        password_raw = request.form.get('password', '')
        confirm_password_raw = request.form.get('confirm_password', '')
        full_name_raw = request.form.get('full_name', '')
        is_cvs_member = request.form.get('is_cvs_member') == 'true'
        id_dav_raw = request.form.get('id_dav', '')
        
        # Sanitize inputs
        password = sanitize_input(password_raw, max_length=128, allow_html=True)
        confirm_password = sanitize_input(confirm_password_raw, max_length=128, allow_html=True)
        id_dav = sanitize_input(id_dav_raw, max_length=50) if id_dav_raw else None
        
        # Register user using service
        result = auth_service.register_user(
            email=email_raw,
            password=password,
            confirm_password=confirm_password,
            full_name=full_name_raw,
            cpf=cpf_raw,
            is_cvs_member=is_cvs_member,
            id_dav=id_dav
        )
        
        if result['success']:
            flash('Conta criada com sucesso! Por favor, verifique seu email para confirmar sua conta.', 'success')
            return redirect(url_for('auth.login'))
        else:
            # The service names the rejected field; an error without one (for example a database failure) is flashed
            field = next(iter(result.get('validation_errors') or {}), None)
            return render_registration_form(field, result['error_message'])
    
    return render_template('auth/criar_conta.html')

@bp.route('/verificar-cpf', methods=['POST'])
def verificar_cpf():
    cpf_raw = request.form.get('cpf', '')
    # The validate_cpf function now includes sanitization
    result = validate_cpf(cpf_raw)
    return result

@bp.route('/verificar-nome', methods=['POST'])
def verificar_nome():
    """AJAX endpoint with the name rules of the final submission, so the form can check the name when it is typed."""
    result = validate_name_format(request.form.get('full_name', ''))
    return jsonify({'valid': result['valid'], 'message': result.get('message', '')})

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
    """Email verification route - thin controller delegating to AuthService"""
    auth_service = AuthService()
    
    # Sanitize the token parameter
    clean_token = sanitize_input(token, max_length=100, allow_html=True)
    
    # Verify email using service
    result = auth_service.verify_email(clean_token)
    
    if result['success']:
        # Mark the token as used
        token_record = EmailVerificationToken.query.filter_by(
            token=clean_token,
            is_used=False
        ).first()
        
        if token_record:
            token_record.mark_as_used()
            db.session.commit()
        
        flash('E-mail confirmado com sucesso! Agora você pode fazer login.', 'success')
    else:
        flash(result['error_message'], 'error')
    
    return redirect(url_for('auth.login'))

@bp.route('/reenviar-confirmacao', methods=['POST'])
def resend_confirmation():
    """Resend confirmation email route - thin controller delegating to AuthService"""
    auth_service = AuthService()
    
    # Check if user is logged in via session
    if 'user_id' in session:
        user = db.session.get(User, session['user_id'])
        if user and user.is_confirmed:
            flash('Seu e-mail já foi confirmado.', 'info')
            return redirect(url_for('home.home'))
        email = user.email if user else None
    else:
        # Check if email was provided in form (fallback)
        email_raw = request.form.get('email', '')
        if not email_raw:
            flash('Por favor, faça login primeiro.', 'error')
            return redirect(url_for('auth.login'))
        email = email_raw
    
    # Resend verification email using service
    result = auth_service.resend_verification_email(email)
    
    if result['success']:
        flash('Um novo e-mail de confirmação foi enviado.', 'success')
    else:
        flash(result['error_message'], 'error')
    
    return redirect(url_for('auth.login'))

@bp.route('/esqueci-senha', methods=['GET', 'POST'])
def forgot_password():
    """Password reset request route - thin controller delegating to AuthService"""
    auth_service = AuthService()
    
    if request.method == 'POST':
        email_raw = request.form.get('email', '')
        recaptcha_token = request.form.get('g-recaptcha-response') or request.form.get('recaptcha_token')
        
        # Request password reset using service
        result = auth_service.request_password_reset(email_raw, recaptcha_token)
        
        if result['success']:
            # Show flash messages from service
            # One flash: the page shows each one at the same place. A warning follows the confirmation, never replaces it.
            category, message = 'info', 'Se um usuário com este email existir, um link de redefinição será enviado.'
            for warning_category, warning in result.get('flash_messages', []):
                category, message = warning_category, f'{message} {warning}'
            flash(message, category)
            
            # Render template with context
            template_context = result.get('template_context', {})
            return render_template('auth/forgot_password.html', **template_context)
        else:
            # Show error
            if result.get('flash_message'):
                flash(result['flash_message'], result.get('flash_category', 'error'))
            
            # Render template with context
            template_context = result.get('template_context', {})
            return render_template('auth/forgot_password.html', **template_context)
    
    # GET request - check if user is currently rate limited
    email_raw = request.args.get('email', '')
    email = sanitize_input(email_raw, max_length=254) if email_raw else ''
    
    if email:
        session_rate_limit = get_reset_attempts_db(email)
        is_cooldown, _, remaining_min, remaining_sec = check_rate_limit_cooldown(session_rate_limit)
        if is_cooldown:
            return render_template('auth/forgot_password.html', 
                                 is_rate_limited=True,
                                 remaining_minutes=remaining_min,
                                 remaining_seconds=remaining_sec)
    
    # Check if CAPTCHA should be shown based on current attempts
    session_rate_limit = get_reset_attempts_db(email) if email else {}
    current_attempts = session_rate_limit.get('attempts_count', 0)
    show_captcha = (current_attempts >= 1) and is_recaptcha_configured()
    
    return render_template('auth/forgot_password.html',
                         requires_captcha=show_captcha,
                         captcha_site_key=current_app.config.get('RECAPTCHA_SITE_KEY'))

@bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    """Reset password route - thin controller delegating to AuthService"""
    auth_service = AuthService()
    
    # Sanitize the token parameter
    clean_token = sanitize_input(token, max_length=100, allow_html=True)
    
    if request.method == 'POST':
        password_raw = request.form.get('password', '')
        if password_raw != request.form.get('confirm_password', ''):
            flash('As senhas não coincidem.', 'error')
            return render_template('auth/reset_password.html', token=clean_token)
        password = sanitize_input(password_raw, max_length=128, allow_html=True)
        
        # Reset password using service
        result = auth_service.reset_password(clean_token, password)
        
        if result['success']:
            # Mark the token as used
            from app.services.time_service import TimeService
            active_tokens = PasswordResetToken.query.filter_by(
                user_id=result['user'].id,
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
        else:
            flash(result['error_message'], 'error')
            return render_template('auth/reset_password.html', token=clean_token)
    
    # GET request - validate token first
    is_valid, user = validate_reset_token(clean_token)
    if not is_valid or not user:
        flash('Link de redefinição de senha inválido ou expirado.', 'error')
        return redirect(url_for('auth.login'))
    
    return render_template('auth/reset_password.html', token=clean_token)

@bp.route('/redefinir-senha/<token>', methods=['GET', 'POST'])
def redefinir_senha(token):
    """Portuguese alias for reset_password"""
    return reset_password(token)
