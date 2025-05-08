# app/routes.py
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify, current_app
import requests
import boto3
import os
import pandas as pd
import secrets
import re
from botocore.exceptions import ClientError
from config import Config
from app.models import User, CVSMember, Patient, FormResult, ResultEmailLog, OTPCode
from app import db
from app.extensions import limiter  # Import limiter from extensions module
from urllib.parse import urljoin
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from functools import wraps
from datetime import datetime, timedelta
from app.forms.utils import save_response, validate_answers
import json
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formataddr
import smtplib
import logging
import random
import importlib

main = Blueprint('main', __name__)

# Function to update CVS members from a CSV file
def update_cvs_members(file_path=None, df=None):
    """
    Update CVS members from a CSV or Excel file, or a pandas DataFrame.
    """
    try:
        # Option 1: Using a local file path
        if file_path and not df:
            if file_path.endswith('.csv'):
                # Try different encodings and delimiters
                df = None
                encodings_to_try = ['utf-8', 'latin1', 'iso-8859-1', 'cp1252']
                last_error = None
                
                for encoding in encodings_to_try:
                    try:
                        # Try to detect delimiter automatically - handles both comma and semicolon
                        with open(file_path, 'r', encoding=encoding) as f:
                            first_line = f.readline()
                            # Check if semicolon is more common than comma
                            delimiter = ';' if first_line.count(';') > first_line.count(',') else ','
                        
                        df = pd.read_csv(file_path, delimiter=delimiter, encoding=encoding)
                        break  # If successful, exit the loop
                    except UnicodeDecodeError:
                        continue  # Try the next encoding
                    except Exception as e:
                        last_error = str(e)
                        continue
                
                if df is None:
                    return {"error": "Arquivo inválido. Verifique o formato."}
                
            elif file_path.endswith(('.xlsx', '.xls')):
                try:
                    # Use engine='openpyxl' for .xlsx files and engine='xlrd' for .xls files
                    engine = 'openpyxl' if file_path.endswith('.xlsx') else 'xlrd'
                    df = pd.read_excel(file_path, engine=engine)
                except Exception as e:
                    return {"error": "Arquivo inválido. Verifique o formato."}
            else:
                return {"error": "Formato de arquivo não suportado."}
        # Option 2: Using an already loaded DataFrame
        elif df is not None:
            # DataFrame is already provided, no need to load from file
            pass
        else:
            return {"error": "Arquivo não encontrado."}
        
        # Required column names (case-insensitive lookup)
        required_columns = ['CPF', 'Nome do Profissional', 'ID DAV']
        
        # Normalize column names for case-insensitive comparison
        df.columns = [col.strip() for col in df.columns]
        column_mapping = {col.lower(): col for col in df.columns}
        
        # Try to find required columns (case-insensitive)
        cpf_column = next((column_mapping[req.lower()] for req in ['cpf', 'CPF'] if req.lower() in column_mapping), None)
        name_column = next((column_mapping[req.lower()] for req in ['nome do profissional', 'nome'] if req.lower() in column_mapping), None)
        id_dav_column = next((column_mapping[req.lower()] for req in ['id dav', 'id_dav', 'iddav'] if req.lower() in column_mapping), None)
        
        missing_columns = []
        if not cpf_column:
            missing_columns.append('CPF')
        if not name_column:
            missing_columns.append('Nome do Profissional')
        if not id_dav_column:
            missing_columns.append('ID DAV')
        
        if missing_columns:
            return {"error": "Arquivo não corresponde ao template. Baixe o template atualizado."}
        
        # Process the dataframe
        result = {
            "updated": 0, 
            "added": 0, 
            "skipped": 0,
            "updated_records": [],
            "skipped_records": []
        }
        
        for index, row in df.iterrows():
            # Skip rows with empty CPF
            cpf_value = row.get(cpf_column)
            if pd.isna(cpf_value) or not str(cpf_value).strip():
                record_info = f"Linha {index+2}: CPF em branco"
                result["skipped_records"].append(record_info)
                result["skipped"] += 1
                continue
                
            # Format CPF
            cpf_str = str(cpf_value)
            cpf = ''.join(filter(str.isdigit, cpf_str))
            
            # Skip invalid CPFs
            if len(cpf) != 11:
                record_info = f"Linha {index+2}: CPF inválido"
                result["skipped_records"].append(record_info)
                result["skipped"] += 1
                continue
                
            # Format CPF for storage
            formatted_cpf = f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
            
            # Get values from the row
            name_value = str(row.get(name_column, "")) if not pd.isna(row.get(name_column)) else ""
            id_dav_value = str(row.get(id_dav_column, "")) if not pd.isna(row.get(id_dav_column)) else ""
            
            # Check if member exists
            existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
            
            if existing_member:
                # Skip existing members - no updates allowed
                record_info = f"Linha {index+2}: CPF já cadastrado"
                result["skipped_records"].append(record_info)
                result["skipped"] += 1
            else:
                # Create new member
                new_member = CVSMember(
                    cpf=formatted_cpf,
                    full_name=name_value,
                    id_dav=id_dav_value
                )
                db.session.add(new_member)
                result["added"] += 1
        
        db.session.commit()
        return result
    
    except Exception as e:
        db.session.rollback()
        return {"error": "Erro ao processar arquivo. Verifique o formato."}

# Function to validate CPF format and check if exists in database
def validate_cpf(cpf):
    """
    Validate CPF format and check if it exists in our database.
    Also check if a user already exists with this CPF.
    """
    # Clean and format CPF
    clean_cpf = ''.join(filter(str.isdigit, str(cpf)))
    
    # Basic validation (length check)
    if len(clean_cpf) != 11:
        return {'valid': False, 'message': 'CPF inválido. Deve conter 11 dígitos.'}
    
    # Format for database lookup
    formatted_cpf = f"{clean_cpf[:3]}.{clean_cpf[3:6]}.{clean_cpf[6:9]}-{clean_cpf[9:]}"
    
    # Check if user already exists with this CPF
    existing_user = User.query.filter_by(cpf=formatted_cpf).first()
    
    # Check if exists in CVSMember database
    member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
    
    # Create result object
    result = {
        'valid': True,
        'cpf': formatted_cpf,
        'user_exists': bool(existing_user),
        'is_member': bool(member and member.id_dav)  # Only consider as CVS member if has ID DAV
    }
    
    # Add CVS member details if available
    if member:
        result['full_name'] = member.full_name
        result['id_dav'] = member.id_dav
    
    return result

def validate_password_strength(password):
    """
    Validate password strength against common security requirements
    Returns a dict with 'valid' (bool) and 'message' (str) keys
    """
    # Password length check
    if len(password) < 8:
        return {
            'valid': False, 
            'message': 'A senha deve ter pelo menos 8 caracteres.'
        }
    
    # Check for uppercase letters
    if not re.search(r'[A-Z]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos uma letra maiúscula.'
        }
    
    # Check for lowercase letters
    if not re.search(r'[a-z]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos uma letra minúscula.'
        }
    
    # Check for numbers
    if not re.search(r'[0-9]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos um número.'
        }
    
    # Check for special characters
    if not re.search(r'[!@#$%^&*(),.?":{}|<>]', password):
        return {
            'valid': False, 
            'message': 'A senha deve conter pelo menos um caractere especial (!@#$%^&*(),.?":{}|<>).'
        }
    
    # Password is strong
    return {
        'valid': True, 
        'message': 'Senha forte.'
    }

# Helper functions for email verification
def generate_confirmation_token(user):
    """Generate a unique token for email confirmation"""
    token = secrets.token_urlsafe(32)
    user.confirmation_token = token
    user.token_expiration = datetime.utcnow() + timedelta(hours=24)  # Token valid for 24 hours
    db.session.commit()
    return token

def generate_reset_token(user):
    """Generate a unique token for password reset without requiring database fields"""
    token = secrets.token_urlsafe(32)
    # Store the token in a session dictionary with user ID and expiration
    reset_info = {
        'user_id': user.id,
        'token': token,
        'expiration': (datetime.utcnow() + timedelta(hours=2)).isoformat()
    }
    
    # Initialize the session dict if it doesn't exist
    if 'reset_tokens' not in session:
        session['reset_tokens'] = {}
    
    # Store this reset token
    session['reset_tokens'][token] = reset_info
    return token

def mask_email(email):
    """Mask email for privacy in format: a****@g****.com"""
    if not email or '@' not in email:
        return "****@****.***"
    
    # Split email at '@'
    local_part, domain = email.split('@', 1)
    
    # Mask the local part
    if len(local_part) <= 1:
        masked_local = local_part[0] + "*" if local_part else "*"
    else:
        masked_local = local_part[0] + "*" * (len(local_part) - 1)
    
    # Split domain at '.'
    domain_parts = domain.split('.')
    
    # Mask the domain part before the TLD
    if len(domain_parts) >= 2:
        domain_name = domain_parts[0]
        if len(domain_name) <= 1:
            masked_domain = domain_name[0] + "*" if domain_name else "*"
        else:
            masked_domain = domain_name[0] + "*" * (len(domain_name) - 1)
        
        # Keep the TLD visible
        tld = "." + ".".join(domain_parts[1:])
        
        return f"{masked_local}@{masked_domain}{tld}"
    else:
        # If no TLD, just mask everything after @
        return f"{masked_local}@{'*' * len(domain)}"

def send_confirmation_email(user, token):
    """Send an email with confirmation link to the user"""
    # First check if email is configured
    if not is_email_configured():
        logging.error("Email is not configured properly. Cannot send confirmation email.")
        return False
        
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    import logging
    
    confirm_url = url_for('main.confirm_email', token=token, _external=True)
    
    # Extract first name from full name
    first_name = user.full_name.split()[0] if user.full_name else "Usuário"
    
    try:
        # Log email configuration for debugging
        logging.info(f"Sending confirmation email to {user.email}")
        logging.info(f"MAIL_SERVER: {Config.MAIL_SERVER}")
        logging.info(f"MAIL_PORT: {Config.MAIL_PORT}")
        logging.info(f"MAIL_USERNAME exists: {bool(Config.MAIL_USERNAME)}")
        logging.info(f"MAIL_DEFAULT_SENDER: {Config.MAIL_DEFAULT_SENDER}")
        
        # Create the email content with properly formatted From header
        from email.utils import formataddr
        msg = MIMEMultipart()
        msg['From'] = formataddr(("360BMH", Config.MAIL_DEFAULT_SENDER))
        msg['To'] = user.email
        msg['Subject'] = 'Confirme sua conta'
        
        # Email body with HTML for better formatting
        email_body = f"""
         <html>
         <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
            <div style="">
                <h2 style="color: #333333;">Confirmação de Conta</h2>
                <p>Olá {first_name},</p>
                <p>Bem-vindo(a) ao Monitoramento de Saúde do programa 360BMH.</p>
                <p>Para confirmar sua conta, clique no botão abaixo:</p>
                <p style="text-align: left;">
                    <a href="{confirm_url}" style="display: inline-block; background-color: #eee651; color: #333333; padding: 12px 24px; text-decoration: none; border-radius: 4px; font-weight: bold;">
                        Confirmar Conta
                    </a>
                </p>
                <p><strong>Atenção:</strong> Este link é válido por 24 horas.</p>
                <hr style="border: none; border-top: 1px solid #eee;">
                <p style="font-size: 12px; color: #666;">
                    Atenciosamente,<br>
                    Equipe 360BMH / Casa dos Insights
                </p>
              </div>
        </body>
        </html>
        """
        
        # Add both HTML and plain text versions for better compatibility
        part1 = MIMEText(email_body, 'html')
       
        
        msg.attach(part1)
       
        
        # Connect to the SMTP server
        logging.info(f"Connecting to SMTP server: {Config.MAIL_SERVER}:{Config.MAIL_PORT}")
        server = smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT)
        server.starttls()  # Enable security
        
        # Login with credentials
        logging.info("Attempting SMTP login")
        server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
        
        # Send the email
        logging.info(f"Sending email to {user.email}")
        server.send_message(msg)
        server.quit()
        
        logging.info(f"Confirmation email sent successfully to {user.email}")
        print(f"Confirmation email sent to {user.email}")
        return True
    except Exception as e:
        logging.error(f"Error sending confirmation email: {str(e)}")
        print(f"Error sending confirmation email: {str(e)}")
        return False

def is_email_configured():
    """Check if email configuration is properly set up"""
    return bool(Config.MAIL_SERVER and Config.MAIL_PORT and Config.MAIL_USERNAME and Config.MAIL_PASSWORD)

def send_reset_email(user, token):
    """Send an email with password reset link to the user"""
    # First check if email is configured
    if not is_email_configured():
        logging.error("Email is not configured properly. Cannot send password reset email.")
        return False
        
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    import logging
    
    reset_url = url_for('main.reset_password', token=token, _external=True)
    
    # Extract first name from full name
    first_name = user.full_name.split()[0] if user.full_name else "Usuário"
    
    try:
        # Log email configuration for debugging
        logging.info(f"Sending password reset email to {user.email}")
        logging.info(f"MAIL_SERVER: {Config.MAIL_SERVER}")
        logging.info(f"MAIL_PORT: {Config.MAIL_PORT}")
        logging.info(f"MAIL_USERNAME exists: {bool(Config.MAIL_USERNAME)}")
        logging.info(f"MAIL_DEFAULT_SENDER: {Config.MAIL_DEFAULT_SENDER}")
        
        # Create the email content with properly formatted From header
        from email.utils import formataddr
        msg = MIMEMultipart()
        msg['From'] = formataddr(("360BMH", Config.MAIL_DEFAULT_SENDER))
        msg['To'] = user.email
        msg['Subject'] = 'Recuperação de Senha'
        

        # Email body with HTML for better formatting
        email_body = f"""
        <html>
        <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
            <div style="">
                <h2 style="color: #333333;">Recuperação de Senha</h2>
                <p>Olá {first_name},</p>
                <p>Recebemos uma solicitação para redefinir sua senha.</p>
                <p>Para criar uma nova senha, clique no botão abaixo:</p>
                <p style="text-align: left;">
                    <a href="{reset_url}" style="display: inline-block; background-color: #eee651; color: #333333; padding: 12px 24px; text-decoration: none; border-radius: 4px; font-weight: bold;">
                        Redefinir Senha
                    </a>
                </p>
                <p><strong>Atenção:</strong> Este link é válido por 24 horas.</p>
                <p>Se você não solicitou a redefinição de senha, ignore este e-mail e sua senha permanecerá a mesma.</p>
                <hr style="border: none; border-top: 1px solid #eee;">
                <p style="font-size: 12px; color: #666;">
                    Atenciosamente,<br>
                    Equipe 360BMH / Casa dos Insights
                </p>
            </div>
        </body>
        </html>
        """

        # Add both HTML and plain text versions for better compatibility
        part1 = MIMEText(email_body, 'html')
        msg.attach(part1)
        
                
        # Connect to the SMTP server
        logging.info(f"Connecting to SMTP server: {Config.MAIL_SERVER}:{Config.MAIL_PORT}")
        server = smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT)
        server.starttls()  # Enable security
        
        # Login with credentials
        logging.info("Attempting SMTP login")
        server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
        
        # Send the email
        logging.info(f"Sending email to {user.email}")
        server.send_message(msg)
        server.quit()
        
        logging.info(f"Password reset email sent successfully to {user.email}")
        print(f"Password reset email sent to {user.email}")
        return True
    except Exception as e:
        logging.error(f"Error sending password reset email: {str(e)}")
        print(f"Error sending password reset email: {str(e)}")
        return False

# Create a decorator for admin routes
def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_email' not in session:
            flash('Por favor, faça login para acessar esta página.', 'error')
            return redirect(url_for('main.login'))
            
        # Get the user from database
        user = User.query.filter_by(email=session['user_email']).first()
        
        if not user or not user.is_admin:
            flash('Você não tem permissão para acessar esta página.', 'error')
            return redirect(url_for('main.home'))
            
        return f(*args, **kwargs)
    return decorated_function


@main.route('/', methods=['GET', 'POST'])
def login():
    # First check if user is already logged in
    if 'user_email' in session:
        return redirect(url_for('main.home'))

    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')

        # Find the user by email
        user = User.query.filter_by(email=email).first()
        
        if user and user.check_password(password):
            # Check if the user has confirmed their email
            if not user.is_confirmed:
                flash((
                    'Esta conta ainda não foi confirmada. '
                    'Verifique seu e-mail ou '
                    '<form action="' + url_for("main.resend_confirmation") + '" method="POST" style="display:inline;">'
                    f'<input type="hidden" name="email" value="{email}">'
                    '<button type="submit" class="text-blue-600 hover:text-blue-800 font-medium bg-transparent border-0 p-0">'
                    'Reenviar e-mail de confirmação</button></form>.'
                ), 'warning')
                return render_template('login.html')
 
                
            session.permanent = True
            session['user_email'] = email
            session['user_id'] = user.id
            session['is_cvs_member'] = user.is_cvs_member
            session['is_admin'] = user.is_admin
            session['full_name'] = user.full_name
            return redirect(url_for('main.home'))
        else:
            flash('E-mail ou senha inválidos.', 'error')
    
    return render_template('login.html')

@main.route('/home')
def home():
    """Display the home page."""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    return render_template('home.html')

@main.route('/send-forms', methods=['GET', 'POST'])
def send_forms():
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    user_id = session['user_id']
    user_email = session['user_email']
    professional_name = session.get('full_name', '')

    if request.method == 'POST':
        # Get form submission type
        form_type = request.form.get('form_type', 'existing_patient')
        selected_forms = request.form.getlist('forms')
        force_resend = request.form.get('force_resend') == 'true'
        
        # Handle both types of patient email sources
        if form_type == 'existing_patient':
            recipient_email = request.form.get('recipient_email')
            # Find patient in existing patients
            patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()
            if not patient:
                flash('Paciente não encontrado.', 'error')
                return redirect(url_for('main.send_forms'))
            patient_name = patient.name
        else:  # new_patient
            recipient_email = request.form.get('patient_email')
            patient_name = request.form.get('patient_name', '')
            patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()

        if not selected_forms or not recipient_email:
            flash('Por favor, selecione pelo menos um formulário e informe um e-mail válido.', 'error')
            return redirect(url_for('main.send_forms'))
            
        # Check if this is a resend from dashboard (clear session if it is)
        from_dashboard = session.pop('from_dashboard', False)

        # Map form IDs to their names and timestamps
        form_info = {
            'form1': {'name': 'Escala de Estágios de Mudança', 'timestamp': patient.last_form1_sent if patient else None},
            'form2': {'name': 'Roda da Saúde', 'timestamp': patient.last_form2_sent if patient else None},
            'form3': {'name': 'Rastreamento Metabólico', 'timestamp': patient.last_form3_sent if patient else None},
            'form4': {'name': 'DASS-21', 'timestamp': patient.last_form4_sent if patient else None}
        }

        # Check which selected forms were previously sent
        previously_sent_forms = []
        new_forms = []
        for form in selected_forms:
            if form in form_info and form_info[form]['timestamp'] is not None:
                # Check if there's an actual form result in the database
                form_result = FormResult.query.filter_by(
                    user_identifier=recipient_email,
                    form_name=form,
                    professional_id=user_id
                ).order_by(FormResult.created_at.desc()).first()
                
                if form_result:  # Only consider it previously sent if there's an actual result
                    previously_sent_forms.append(form)
                else:
                    # If no form result exists but timestamp does, clear the timestamp
                    if form == 'form1':
                        patient.last_form1_sent = None
                    elif form == 'form2':
                        patient.last_form2_sent = None
                    elif form == 'form3':
                        patient.last_form3_sent = None
                    elif form == 'form4':
                        patient.last_form4_sent = None
                    new_forms.append(form)
            else:
                new_forms.append(form)

        # Commit any timestamp updates
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            print(f"Error updating form timestamps: {str(e)}")

        # If any form was previously sent and not forcing resend, show confirmation
        if previously_sent_forms and not force_resend:
            # Store form data in session for the confirmation page
            session['pending_forms'] = {
                'selected_forms': selected_forms,
                'form_type': form_type,
                'patient_name': patient_name
            }
            # Generate a unique token for this submission
            session['submission_token'] = secrets.token_urlsafe(16)
            
            # Create messages about previously sent forms
            previously_sent_info = []
            for form in previously_sent_forms:
                sent_time = form_info[form]['timestamp'].strftime('%d/%m/%Y às %H:%M')
                # Get the form result to check its status
                form_result = FormResult.query.filter_by(
                    user_identifier=recipient_email,
                    form_name=form,
                    professional_id=user_id
                ).order_by(FormResult.created_at.desc()).first()
                
                previously_sent_info.append({
                    'name': form_info[form]['name'],
                    'time': sent_time,
                    'status': form_result.submission_status if form_result else 'pending'
                })
            
            # Get names of new forms if any
            new_forms_names = [form_info[form]['name'] for form in new_forms]
            
            return render_template('form_resend_confirm.html',
                                 patient_name=patient_name,
                                 recipient_email=recipient_email,
                                 previously_sent_info=previously_sent_info,
                                 new_forms_names=new_forms_names)

        # For new patients, create a Patient record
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
                flash(f'Erro ao registrar paciente: {str(e)}', 'error')
                return redirect(url_for('main.send_forms'))

        # Generate token for form access
        patient_token = secrets.token_urlsafe(16)
        
        # Reset patient's form state
        patient.form_token = patient_token
        patient.forms_completed = json.dumps([])  # Reset completed forms
        patient.forms_in_progress = json.dumps(selected_forms)  # Store selected forms in order
        patient.all_forms_completed = False
        patient.last_form_sent = datetime.utcnow()
        
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            flash('Erro ao atualizar estado dos formulários.', 'error')
            return redirect(url_for('main.send_forms'))

        # Generate form link
        base_url = request.host_url.rstrip('/')
        # Create links for all forms in sequence
        form_links = []
        for form in selected_forms:
            form_links.append(f"{base_url}/{form}?prof={user_id}&token={patient_token}")

        try:
            # Get patient's first name for personalized greeting
            patient_first_name = patient_name.split()[0] if patient_name else "Paciente"
            
            # Check if email is configured
            if not is_email_configured():
                flash('Configuração de e-mail incompleta. Entre em contato com o administrador.', 'error')
                return redirect(url_for('main.send_forms'))
            
            # Create email content
            msg = MIMEMultipart()
            msg['From'] = formataddr(("360BMH", Config.MAIL_DEFAULT_SENDER))
            msg['To'] = recipient_email
            msg['Subject'] = 'Formulários para preenchimento - BMH'
            
            # Create email body with form information
            form_names = {
                'form1': 'Escala de Estágios de Mudança',
                'form2': 'Roda da Saúde',
                'form3': 'Rastreamento Metabólico',
                'form4': 'DASS-21'
            }
            
            forms_list = "\n".join(f"- {form_names.get(form, form)}" for form in selected_forms)
            
            html_content = f"""
            <html>
            <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
                <div style="">
                    <h2 style="color: #333333;">Formulários para preenchimento</h2>
                    <p>Olá {patient_first_name},</p>
                    <p>Você recebeu formulários para preenchimento da sua avaliação.</p>
                    <p>Por favor, acesse o link abaixo para completar cada formulário:</p>
                    <div style="margin-top: 20px;">
                    <div style="margin-bottom: 15px;">
                        <a href="{form_links[0]}" style="display: inline-block; background-color: #eee651; color: #333333; padding: 12px 24px; text-decoration: none; border-radius: 4px; font-weight: bold;">
                            Responder aos formulários
                        </a>
                    </div>
                    <div style="font-size: 14px; color: #555555; margin-top: 8px; margin-bottom: 20px;">
                        Os seguintes formulários serão apresentados em sequência: {forms_list}
                    </div>
                    </div>
                    <p>Obrigado pela sua participação!</p>
                    <hr style="border: none; border-top: 1px solid #eee;">
                    <p style="font-size: 12px; color: #666;">
                        Atenciosamente,<br>
                        {professional_name}
                    </p>
                </div>
            </body>
            </html>
            """
            
            # Only use HTML email
            msg.attach(MIMEText(html_content, 'html'))
            
            # Connect to the SMTP server
            print(f"Connecting to SMTP server: {Config.MAIL_SERVER}:{Config.MAIL_PORT}")
            server = smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT)
            server.starttls()  # Enable security
            
            # Login with credentials
            print(f"Attempting SMTP login with username: {Config.MAIL_USERNAME}")
            server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
            
            # Send the email
            print(f"Sending email to {recipient_email}")
            server.send_message(msg)
            server.quit()
            
            print(f"Email sent successfully to {recipient_email}")
            
            # Update the last_form_sent timestamp
            if patient:
                current_time = datetime.utcnow()
                patient.last_form_sent = current_time
                # Update individual form timestamps
                for form in selected_forms:
                    if form == 'form1':
                        patient.last_form1_sent = current_time
                    elif form == 'form2':
                        patient.last_form2_sent = current_time
                    elif form == 'form3':
                        patient.last_form3_sent = current_time
                    elif form == 'form4':
                        patient.last_form4_sent = current_time
                    
                    # Check if a FormResult already exists for this form/patient combination
                    existing_result = FormResult.query.filter_by(
                        user_identifier=patient.email,
                        form_name=form,
                        professional_id=user_id
                    ).first()
                    
                    # If no existing result, create a pending FormResult
                    if not existing_result:
                        # Create empty FormResult with pending status
                        form_result = FormResult(
                            user_identifier=patient.email,
                            form_name=form,
                            professional_id=user_id,
                            created_at=current_time,
                            submission_status='pending'
                        )
                        db.session.add(form_result)
                    else:
                        # Update timestamp for existing result and reset status to pending
                        existing_result.created_at = current_time
                        existing_result.submission_status = 'pending'
                        # Clear previous data if resending a form that was completed
                        if existing_result.form_data:
                            existing_result.form_data = None
                            existing_result.result_data = None
                
                db.session.commit()
                print(f"Forms sent, timestamps updated for forms: {', '.join(selected_forms)}")
            
            # Use more specific language about the forms
            if force_resend:
                if len(selected_forms) == 1:
                    flash('O formulário foi reenviado com sucesso!', 'success')
                else:
                    flash('Os formulários foram reenviados com sucesso!', 'success')
            else:
                if len(selected_forms) == 1:
                    flash('O formulário foi enviado com sucesso!', 'success')
                else:
                    flash('Os formulários foram enviados com sucesso!', 'success')
                
        except Exception as e:
            flash(f'Erro ao enviar e-mail: {str(e)}', 'error')
            print(f"Error sending email: {str(e)}")
        
        # If this was a resend from dashboard, redirect back to dashboard
        if from_dashboard:
            return redirect(url_for('main.dashboard'))

    # Get list of existing patients for this professional
    people = []
    try:
        # Get patients from database
        patients = Patient.query.filter_by(professional_id=user_id).all()
        
        for patient in patients:
            people.append({
                "name": patient.name,
                "email": patient.email
            })
            
    except Exception as e:
        flash(f'Erro ao buscar lista de pacientes: {str(e)}', 'error')

    return render_template('form_selection.html', people=people)

@main.route('/dashboard')
def dashboard():
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    user_id = session['user_id']
    user = User.query.get(user_id)
    
    if not user:
        flash('Usuário não encontrado.', 'error')
        return redirect(url_for('main.login'))
    
    # Automatically check and cancel expired forms, and delete old cancelled forms
    # This ensures forms are cancelled and deleted at the DB level, not just in the frontend
    cancelled_count, deleted_count = FormResult.check_and_cancel_expired_forms()
    if cancelled_count > 0 or deleted_count > 0:
        print(f"Dashboard: Cancelled {cancelled_count} expired forms, deleted {deleted_count} old cancelled forms")
    
    # Get filter parameters
    patient_id = request.args.get('patient_id')
    form_name = request.args.get('form_name')
    date_range = request.args.get('date_range', 'all')
    status = request.args.get('status')
    
    # Get form results based on filters
    from app.forms.utils import get_user_form_results
    
    # Get results - query as a professional (forms sent by this user)
    success, results, error = get_user_form_results(user_id, form_name, is_professional=True)
    
    if not success:
        flash(f'Erro ao buscar resultados: {error}', 'error')
        results = []
    
    # Get real patients list from database
    patients = Patient.query.filter_by(professional_id=user_id).all()
    patients_dict = {str(patient.id): patient for patient in patients}
    patients_by_email = {patient.email: patient for patient in patients}
    
    # Apply additional filters
    filtered_results = []
    for result in results:
        # Apply date filter
        include_by_date = True
        if date_range != 'all':
            created_date = result['created_at']
            now = datetime.utcnow()
            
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
                    # Get the timestamp for when this specific form was sent
                    form_sent_timestamp = None
                    if result['form_name'] == 'form1':
                        form_sent_timestamp = patient.last_form1_sent
                    elif result['form_name'] == 'form2':
                        form_sent_timestamp = patient.last_form2_sent
                    elif result['form_name'] == 'form3':
                        form_sent_timestamp = patient.last_form3_sent
                    elif result['form_name'] == 'form4':
                        form_sent_timestamp = patient.last_form4_sent
                    
                    # If we have a timestamp and it's older than 24 hours, update to cancelled
                    if form_sent_timestamp and (datetime.utcnow() - form_sent_timestamp).total_seconds() > 86400:  # 24 hours in seconds
                        # Update the database record's status
                        form_result = FormResult.query.get(result['id'])
                        if form_result and form_result.submission_status == 'pending':
                            form_result.submission_status = 'cancelled'
                            try:
                                db.session.commit()
                            except Exception as e:
                                db.session.rollback()
                                print(f"Error updating form status to cancelled: {str(e)}")
                        
                        # Update the result for display
                        result['submission_status'] = 'cancelled'
            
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
                    from app.forms.form1.scoring import process_responses
                    
                    # Recalculate scores with the latest algorithm
                    latest_result_data = process_responses(result['form_data'])
                    result['score_data'] = latest_result_data['scores']
                except Exception as e:
                    print(f"Error recalculating scores: {str(e)}")
                    # Fallback to stored scores if recalculation fails
                    if result['result_data'] and 'scores' in result['result_data']:
                        result['score_data'] = result['result_data']['scores']
            elif result['form_name'] == 'form1' and result['result_data'] and 'scores' in result['result_data']:
                # Fallback if no form_data is available
                result['score_data'] = result['result_data']['scores']
            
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
                    
                    # Check if form link has expired (24 hours)
                    patient = patients_by_email.get(result['user_identifier'])
                    if patient:
                        # Get the timestamp for when this specific form was sent
                        form_sent_timestamp = None
                        if result['form_name'] == 'form1':
                            form_sent_timestamp = patient.last_form1_sent
                        elif result['form_name'] == 'form2':
                            form_sent_timestamp = patient.last_form2_sent
                        elif result['form_name'] == 'form3':
                            form_sent_timestamp = patient.last_form3_sent
                        elif result['form_name'] == 'form4':
                            form_sent_timestamp = patient.last_form4_sent
                        
                        # If we have a timestamp and it's older than 24 hours, mark as cancelled
                        if form_sent_timestamp and (datetime.utcnow() - form_sent_timestamp).total_seconds() > 86400:  # 24 hours in seconds
                            result['status'] = 'cancelled'
            
            # Handle legacy records where submission_status wasn't set
            if result['status'] not in ['pending', 'completed', 'cancelled']:
                result['status'] = 'pending'
                
            # Print debug info
            print(f"Form {result['id']} status: {result['status']}, submission_status: {result.get('submission_status')}")
                
            # Find patient based on user_identifier (which should be the patient's email)
            patient = patients_by_email.get(result['user_identifier'])
            
            # Set patient name from the found patient record
            # This should always succeed with our token system
            result['patient_name'] = patient.name if patient else result['user_identifier']
            
            # Add status display text for UI
            if result['status'] == 'completed':
                result['status_display'] = 'Concluído'
            elif result['status'] == 'cancelled':
                result['status_display'] = 'Cancelado'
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
        'dashboard.html',
        results=filtered_results,
        patients=patient_list,
        form_types=form_types,
        selected_patient_id=patient_id,
        selected_form_name=form_name,
        date_range=date_range,
        status=status,
        now=datetime.utcnow().replace(tzinfo=None)  # Ensure UTC timestamp without timezone info
    )
    
# Function to generate a secure token for sharing
def generate_share_token():
    """Generate a unique token for sharing results"""
    return secrets.token_urlsafe(24)

@main.route('/view-result/<int:result_id>')
def view_result(result_id):
    """Redirect to form-specific view result page"""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    # Get the form result to determine which form it belongs to
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Redirect to the appropriate form's view_result route
    form_name = result['form_name']
    return redirect(url_for(f'{form_name}.view_result', result_id=result_id))

@main.route('/shared-result/<token>')
def shared_result(token):
    """View a result using a share token (no login required)"""
    # Find the form result by share token
    form_result = FormResult.query.filter_by(share_token=token).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        return redirect(url_for('main.login'))
    
    result_id = form_result.id
    
    # Get the form result data
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('main.login'))
    
    # Find the patient associated with this result
    patient = Patient.query.filter_by(email=result['user_identifier']).first()
    
    # With our token system, this should always succeed
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get professional name
    from app.models import User
    professional = User.query.get(result['professional_id']) if result['professional_id'] else None
    professional_name = professional.full_name if professional else "Não especificado"
    
    # Determine form-specific data and templates based on form type
    form_name = result['form_name']
    template_vars = {
        'result': result,
        'patient_name': patient_name,
        'professional_name': professional_name,
        'is_shared_view': True,
        'form_data': result['form_data'] if result['form_data'] else {},
        'token': token  # Pass the token to the template for any actions that need it
    }
    
    # Set form display name based on form type
    if form_name == 'form1':
        template_vars['form_display_name'] = 'Escala de Estágios de Mudança'
        
        # Special handling for form1 (URICA) with charts and data processing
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
        template_vars['form_display_name'] = 'Roda da Saúde'
        
        # Import questions for Roda da Saúde
        from app.forms.form2.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
        
    elif form_name == 'form3':
        template_vars['form_display_name'] = 'Rastreamento Metabólico'
        
        # Import questions for Rastreamento Metabólico
        from app.forms.form3.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
        
    elif form_name == 'form4':
        template_vars['form_display_name'] = 'DASS-21'
        
        # Import questions for DASS-21
        from app.forms.form4.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    
    else:
        template_vars['form_display_name'] = form_name.capitalize()
    
    # Update PDF download URL to include token
    template_vars['pdf_download_url'] = url_for('main.download_result_pdf', result_id=result_id, token=token)
    
    # Render the result template directly - no redirect, keep the token in the URL
    return render_template(f'{form_name}/view_result.html', **template_vars)

@main.route('/send-result-email', methods=['POST'])
def send_result_email():
    """Send result link via email to patient"""
    if 'user_email' not in session or 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Não autenticado'}), 401
    
    user_id = session['user_id']
    user = User.query.get(user_id)
    
    if not user:
        return jsonify({'success': False, 'error': 'Usuário não encontrado'}), 404
    
    data = request.json
    result_id = data.get('result_id')
    email = data.get('email')
    message = data.get('message', '')
    attach_pdf = data.get('attach_pdf', False)
    force_resend = data.get('force_resend', False)
    
    if not result_id or not email:
        return jsonify({'success': False, 'error': 'Parâmetros inválidos'}), 400
    
    # Find the form result
    form_result = FormResult.query.get(result_id)
    
    if not form_result:
        return jsonify({'success': False, 'error': 'Resultado não encontrado'}), 404
    
    # Check if user is authorized
    if str(user_id) != form_result.professional_id and not user.is_admin:
        return jsonify({'success': False, 'error': 'Não autorizado'}), 403
    
    # Store the recipient email
    form_result.recipient_email = email
    db.session.commit()
    
    # Check if this email was sent recently using ResultEmailLog
    if not force_resend:
        last_log = ResultEmailLog.query.filter_by(
            result_id=result_id,
            email=email
        ).order_by(ResultEmailLog.sent_at.desc()).first()
        
        if last_log:
            # Get form name for display
            from app.forms.utils import get_form_result
            success, result, error = get_form_result(result_id)
            if success:
                form_name = result['form_name']
                if form_name == 'form1':
                    form_name = 'Escala de Estágios de Mudança'
                else:
                    form_name = form_name.capitalize()
                
                # Generate confirmation URL with necessary data
                confirm_url = url_for('main.result_resend_confirm', 
                                    result_id=result_id,
                                    email=email,
                                    attach_pdf=attach_pdf)
                
                return jsonify({
                    'success': False,
                    'confirm_resend': True,
                    'confirm_url': confirm_url,
                    'last_sent': last_log.sent_at.strftime('%d/%m/%Y às %H:%M'),
                    'form_name': form_name
                })
    
    # Get patient information and form result data
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        return jsonify({'success': False, 'error': f'Erro ao recuperar resultado: {error}'}), 500
    
    # If we need to generate a share_id for this result
    if not form_result.share_id:
        form_result.generate_share_id()
        db.session.commit()
    
    # Generate the share URL
    share_url = url_for('main.verify_share', share_id=form_result.share_id, _external=True)
    
    try:
        # Send email with result link
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart
        from flask import current_app
        from email.utils import formataddr
        import json
        
        # Create message
        msg = MIMEMultipart()
        msg['From'] = formataddr(("360BMH", current_app.config['MAIL_DEFAULT_SENDER']))
        msg['To'] = email
        msg['Subject'] = f'Resultado do Formulário: {result["form_name"]}'
        
        # Find the patient associated with this result
        patient = Patient.query.filter_by(email=result['user_identifier']).first()
        patient_name = patient.name if patient else result['user_identifier']
        
        # If form1, get the form display name
        if result['form_name'] == 'form1':
            form_display_name = 'Escala de Estágios de Mudança'
        else:
            form_display_name = result['form_name'].capitalize()
        
        # Build email HTML content
        html_content = f"""
        <html>
        <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
            <div style="">
                <h2 style="color: #333333;">Resultados do Formulário</h2>
                <p>Olá,</p>
                <p>O profissional {user.full_name} está compartilhando os resultados de seu formulário com você.</p>
                
                <p>Clique no botão abaixo para visualizar seus resultados:</p>
                
                <div style="margin-bottom: 15px;">
                    <a href="{share_url}" style="display: inline-block; background-color: #eee651; color: #333333; padding: 12px 24px; text-decoration: none; border-radius: 4px; font-weight: bold;">
                        Ver Resultados
                    </a>
                </div>
                
                <p>Se o botão não funcionar, copie e cole este link no seu navegador:</p>
                <p>{share_url}</p>
                
                <hr style="border: none; border-top: 1px solid #eee;">
                <p style="font-size: 12px; color: #666;">
                    Atenciosamente,<br>
                    {user.full_name}
                </p>
            </div>
        </body>
        </html>
        """
        
        msg.attach(MIMEText(html_content, 'html'))
        
        # Generate and attach PDF if requested
        if attach_pdf:
            print(f"PDF attachment requested for form {result['form_name']}")
            try:
                # Get professional name from User model
                professional = User.query.get(result['professional_id']) if result['professional_id'] else None
                professional_name = professional.full_name if professional else "Não especificado"
                print(f"Professional name: {professional_name}")
                
                # Initialize font configuration at the start
                from weasyprint import HTML
                import io
                from email.mime.application import MIMEApplication
                import plotly.graph_objects as go
                import os
                from weasyprint.text.fonts import FontConfiguration
                
                # Initialize font configuration
                font_config = FontConfiguration()
                
                # Generate PDF content based on form type
                if result['form_name'] == 'form1':
                    print("Generating PDF for form1")
                    # Import questions and scoring module for form1
                    from app.forms.form1.questions import QUESTIONS
                    from app.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
                    
                    # Dynamic recalculation with the latest scoring algorithm
                    form_data = result['form_data']
                    latest_result_data = process_responses(form_data)
                    
                    # Use the latest calculated results
                    score_data = latest_result_data['scores']
                    bar_chart_data = latest_result_data['bar_chart']
                    radar_chart_data = latest_result_data['radar_chart']
                    
                    print("Generating charts...")
                    # Create static directory if it doesn't exist
                    os.makedirs('app/static/tmp', exist_ok=True)
                    
                    # Generate bar chart image
                    bar_chart_data = json.loads(bar_chart_data)
                    bar_fig = go.Figure()
                    
                    # Add background colored regions for stages
                    bar_fig.add_shape(
                        type="rect", x0=0, x1=8, y0=-0.5, y1=1.5,
                        fillcolor="rgba(254, 226, 226, 0.5)", line=dict(width=0), layer="below"
                    )
                    bar_fig.add_shape(
                        type="rect", x0=8, x1=11, y0=-0.5, y1=1.5,
                        fillcolor="rgba(254, 249, 195, 0.5)", line=dict(width=0), layer="below"
                    )
                    bar_fig.add_shape(
                        type="rect", x0=11, x1=14, y0=-0.5, y1=1.5,
                        fillcolor="rgba(219, 234, 254, 0.5)", line=dict(width=0), layer="below"
                    )
                    
                    # Add the bar for readiness score
                    bar_fig.add_trace(go.Bar(
                        x=[template_vars['score_data']['readiness_score']],
                        y=["Prontidão"],
                        orientation='h',
                        marker=dict(color='royalblue'),
                        width=0.6,
                    ))
                    
                    # Add stage indicators - vertical lines
                    bar_fig.add_shape(type="line", x0=8, y0=-0.5, x1=8, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
                    bar_fig.add_shape(type="line", x0=11, y0=-0.5, x1=11, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
                    bar_fig.add_shape(type="line", x0=14, y0=-0.5, x1=14, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
                    
                    # Update layout for bar chart
                    bar_fig.update_layout(
                        xaxis=dict(range=[0, 14], dtick=1),
                        yaxis=dict(title=""),
                        height=300, width=650,
                        margin=dict(l=50, r=50, t=50, b=50),
                        paper_bgcolor='white',
                        plot_bgcolor='white',
                    )
                    
                    # Save bar chart image using base64 encoding
                    import base64
                    bar_img_bytes = bar_fig.to_image(format="png", width=650, height=300, scale=2)
                    bar_chart_url = f"data:image/png;base64,{base64.b64encode(bar_img_bytes).decode('utf-8')}"
                    print("Bar chart encoded as data URL")
                    
                    # Generate radar chart
                    radar_fig = go.Figure()
                    
                    # Define categories for the radar chart
                    categories = list(radar_chart_data.keys())
                    values = list(radar_chart_data.values())
                    
                    radar_fig.add_trace(go.Scatterpolar(
                        r=values,
                        theta=categories,
                        fill='toself',
                        marker_color='#eee651'
                    ))
                    
                    radar_fig.update_layout(
                        polar=dict(
                            radialaxis=dict(
                                visible=True,
                                range=[0, 35]
                            )
                        ),
                        showlegend=False,
                        title='Perfil de Estágios',
                        paper_bgcolor='white',
                        plot_bgcolor='white',
                        font=dict(family='Arial', size=12, color='#333333')
                    )
                    
                    # Save radar chart using base64 encoding
                    radar_img_bytes = radar_fig.to_image(format="png", width=650, height=300, scale=2)
                    radar_chart_url = f"data:image/png;base64,{base64.b64encode(radar_img_bytes).decode('utf-8')}"
                    print("Radar chart encoded as data URL")
                    
                    print("Rendering PDF template...")
                    # Render PDF template with chart images
                    template_name = f"{result['form_name']}/view_result_pdf.html"
                    html = render_template(
                        template_name,
                        result=result,
                        patient_name=patient_name,
                        professional_name=professional_name,
                        form_display_name=form_display_name,
                        questions=QUESTIONS,
                        score_data=score_data,
                        form_data=result['form_data'],
                        subscale_mapping=QUESTION_MAPPING,
                        omit_questions=OMIT_QUESTIONS,
                        pdf_download=True,
                        bar_chart_img=bar_chart_url,
                        radar_chart_img=radar_chart_url
                    )
                    print("Template rendered successfully")
                else:
                    print(f"Generating PDF for form {result['form_name']}")
                    # Get form-specific questions based on form type
                    questions = []
                    if result['form_name'] == 'form2':
                        from app.forms.form2.questions import QUESTIONS
                        questions = QUESTIONS
                    elif result['form_name'] == 'form3':
                        from app.forms.form3.questions import QUESTIONS
                        questions = QUESTIONS
                    elif result['form_name'] == 'form4':
                        from app.forms.form4.questions import QUESTIONS
                        questions = QUESTIONS

                    # Generic view for non-URICA forms using base template
                    html = render_template(
                        'base_view_result_pdf.html',
                        result=result,
                        patient_name=patient_name,
                        professional_name=professional_name,
                        form_display_name=form_display_name,
                        form_data=result['form_data'],
                        questions=questions,
                        pdf_download=True,
                        now=datetime.now()
                    )
                
                # Generate PDF in memory
                pdf_buffer = io.BytesIO()
                HTML(string=html).write_pdf(
                    pdf_buffer,
                    font_config=font_config,
                    presentational_hints=True
                )
                pdf_buffer.seek(0)
                
                # Attach PDF to email
                pdf_attachment = MIMEApplication(pdf_buffer.getvalue(), _subtype="pdf")
                pdf_attachment.add_header('Content-Disposition', 'attachment', 
                                        filename=f"resultado_{form_display_name}_{patient_name}.pdf")
                msg.attach(pdf_attachment)
                
                # Clean up temp files
                if 'bar_img_path' in locals() and os.path.exists(bar_img_path):
                    os.remove(bar_img_path)
                if 'radar_img_path' in locals() and os.path.exists(radar_img_path):
                    os.remove(radar_img_path)
                
                print(f"PDF successfully generated and attached to email")
                
            except Exception as e:
                print(f"Error generating and attaching PDF: {str(e)}")
                # Continue sending the email even if PDF attachment fails
        
        # Connect to SMTP server and send
        with smtplib.SMTP(current_app.config['MAIL_SERVER'], current_app.config['MAIL_PORT']) as server:
            if current_app.config['MAIL_USE_TLS']:
                server.starttls()
            
            # Login if credentials are provided
            if current_app.config['MAIL_USERNAME'] and current_app.config['MAIL_PASSWORD']:
                server.login(current_app.config['MAIL_USERNAME'], current_app.config['MAIL_PASSWORD'])
            
            server.send_message(msg)
        
        # Update patient email if it was empty before
        if patient and not patient.email:
            patient.email = email
                
        # Log the email send in ResultEmailLog
        email_log = ResultEmailLog(
            result_id=result_id,
            email=email,
            professional_id=str(user_id)
        )
        db.session.add(email_log)
        db.session.commit()
        
        flash('O resultado foi reenviado com sucesso!', 'success')
        return jsonify({'success': True})
    
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@main.route('/regenerate-share-token/<int:result_id>', methods=['POST'])
def regenerate_share_token(result_id):
    """Regenerate a share token for a result (requires login)"""
    if 'user_email' not in session or 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Not authenticated'}), 401
    
    user_id = session['user_id']
    user = User.query.get(user_id)
    
    if not user:
        return jsonify({'success': False, 'error': 'User not found'}), 404
    
    # Find the form result
    form_result = FormResult.query.get(result_id)
    
    if not form_result:
        return jsonify({'success': False, 'error': 'Result not found'}), 404
    
    # Check if user is authorized
    if str(user_id) != form_result.professional_id and not user.is_admin:
        return jsonify({'success': False, 'error': 'Not authorized'}), 403
    
    # Generate a new token
    form_result.share_token = generate_share_token()
    db.session.commit()
    
    # Generate the new share URL
    share_url = url_for('main.shared_result', token=form_result.share_token, _external=True)
    
    return jsonify({
        'success': True, 
        'share_url': share_url
    })

@main.route('/delete-result/<int:result_id>', methods=['POST'])
def delete_result(result_id):
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    user_id = session['user_id']
    
    # Import the function to delete a form result
    from app.forms.utils import delete_form_result
    import json
    
    # Check if we're deleting multiple forms
    form_ids_json = request.form.get('form_ids')
    if form_ids_json:
        try:
            # Parse the JSON array of form IDs
            form_ids = json.loads(form_ids_json)
            success, error = delete_form_result(result_id, user_id, form_ids=form_ids)
            
            if success:
                if len(form_ids) > 1:
                    flash('Os resultados foram excluídos com sucesso.', 'success')
                else:
                    flash('O resultado foi excluído com sucesso.', 'success')
            else:
                flash(f'Erro ao excluir resultados: {error}', 'error')
        except json.JSONDecodeError as e:
            flash(f'Erro ao processar IDs dos formulários: {str(e)}', 'error')
    else:
        # Single form deletion
        success, error = delete_form_result(result_id, user_id)
        
        if success:
            flash('O resultado foi excluído com sucesso.', 'success')
        else:
            flash(f'Erro ao excluir resultado: {error}', 'error')
    
    return redirect(url_for('main.dashboard'))

@main.route('/criar-conta', methods=['GET', 'POST'])
def criar_conta():
    if request.method == 'POST':
        # Get form data
        cpf = request.form.get('cpf')
        email = request.form.get('email')
        full_name = request.form.get('full_name')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        is_cvs_member = request.form.get('is_cvs_member') == 'true'
        id_dav = request.form.get('id_dav')
        
        # Format CPF
        clean_cpf = ''.join(filter(str.isdigit, cpf))
        formatted_cpf = f"{clean_cpf[:3]}.{clean_cpf[3:6]}.{clean_cpf[6:9]}-{clean_cpf[9:]}"
        
        # Check if member exists in CVS database
        member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
        
        if not member:
            flash('CPF não encontrado em nossa base. Apenas usuários previamente cadastrados podem criar conta.', 'error')
            return redirect(url_for('main.criar_conta'))
        
        # Get validation results for other checks
        cpf_validation = validate_cpf(formatted_cpf)
        
        # Check if user already exists
        existing_user = User.query.filter_by(cpf=formatted_cpf).first()
        if existing_user:
            flash('Um usuário com este CPF já existe.', 'error')
            return redirect(url_for('main.criar_conta'))
        
        # Check if email already exists
        existing_email = User.query.filter_by(email=email).first()
        if existing_email:
            flash('Um usuário com este email já existe.', 'error')
            return redirect(url_for('main.criar_conta'))
        
        # Create new user
        new_user = User(
            cpf=formatted_cpf,
            email=email,
            full_name=full_name or cpf_validation.get('full_name', ''),
            is_cvs_member=is_cvs_member
        )
        
        # Set password
        new_user.set_password(password)
        
        # Generate confirmation token
        token = generate_confirmation_token(new_user)
        
        try:
            # Add user to database
            db.session.add(new_user)
            db.session.commit()
            
            # Send confirmation email
            send_confirmation_email(new_user, token)
            
            # Show success message
            flash('Conta criada com sucesso! Por favor, verifique seu email para confirmar sua conta.', 'success')
            return redirect(url_for('main.login'))
        except Exception as e:
            db.session.rollback()
            flash('Erro ao criar conta. Por favor, tente novamente.', 'error')
            print(f"Error creating account: {str(e)}")
            return redirect(url_for('main.criar_conta'))
    
    return render_template('criar_conta.html')

@main.route('/verificar-cpf', methods=['POST'])
def verificar_cpf():
    """Validate CPF format and check if it exists in our database."""
    cpf = request.form.get('cpf')
    if not cpf:
        return jsonify({'valid': False, 'message': 'CPF é obrigatório'})
    
    result = validate_cpf(cpf)
    return jsonify(result)

@main.route('/verificar-senha', methods=['POST'])
def verificar_senha():
    """API endpoint to check password strength"""
    data = request.get_json()
    password = data.get('password', '')
    
    result = validate_password_strength(password)
    return jsonify(result)


@main.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('main.login'))
    
@main.route('/confirmar-email/<token>')
def confirm_email(token):
    """Confirm a user's email with the provided token"""
    # Find user with this token
    user = User.query.filter_by(confirmation_token=token).first()
    
    if not user:
        flash('Link de confirmação inválido.', 'error')
        return redirect(url_for('main.login'))
        
    # Check if token is expired
    if user.token_expiration < datetime.utcnow():
        flash('O link de confirmação expirou. Solicite um novo.', 'error')
        return redirect(url_for('main.login'))
        
    # Confirm user
    user.is_confirmed = True
    user.confirmation_token = None
    user.token_expiration = None
    db.session.commit()
    
    flash('Sua conta foi confirmada com sucesso! Agora você pode fazer login.', 'success')
    return redirect(url_for('main.login'))
    
@main.route('/reenviar-confirmacao', methods=['POST'])
def resend_confirmation():
    """Resend confirmation email to the user"""
    email = request.form.get('email')
    if not email:
        flash('E-mail não informado.', 'error')
        return redirect(url_for('main.login'))
        
    user = User.query.filter_by(email=email).first()
    if not user:
        flash('Usuário não encontrado.', 'error')
        return redirect(url_for('main.login'))
        
    if user.is_confirmed:
        flash('Esta conta já está confirmada.', 'info')
        return redirect(url_for('main.login'))
        
    # Generate new token and send email
    token = generate_confirmation_token(user)
    if send_confirmation_email(user, token):
        flash('Um novo e-mail de confirmação foi enviado.', 'success')
    else:
        flash('Não foi possível enviar o e-mail de confirmação. Tente novamente mais tarde.', 'error')
        
    return redirect(url_for('main.login'))


@main.route('/esqueci-senha', methods=['GET', 'POST'])
def forgot_password():
    """Handle password reset requests"""
    if request.method == 'POST':
        # First check if email is properly configured
        if not is_email_configured():
            flash('O serviço de e-mail está temporariamente indisponível. Por favor, contate o administrador.', 'error')
            return redirect(url_for('main.forgot_password'))
            
        email = request.form.get('email')
        
        if not email:
            flash('Por favor, forneça seu e-mail.', 'error')
            return redirect(url_for('main.forgot_password'))
        
        # Find user by email
        user = User.query.filter_by(email=email).first()
        
        if user:
            # Generate a token for the reset
            token = generate_confirmation_token(user)
            
            # Try to send email
            if send_reset_email(user, token):
                masked_email = mask_email(user.email)
                flash(f'Um e-mail com instruções para redefinir sua senha foi enviado para {masked_email}.', 'success')
            else:
                flash('Não foi possível enviar o e-mail de redefinição. Tente novamente mais tarde.', 'error')
        else:
            # Don't reveal if a user exists or not for security reasons
            flash('Se um usuário com este e-mail existir, um link de redefinição de senha será enviado.', 'info')
        
        return redirect(url_for('main.login'))
    
    # GET request - show the form
    # Check if email is configured and add warning if not
    if not is_email_configured():
        flash('O serviço de e-mail está temporariamente indisponível. Por favor, contate o administrador.', 'warning')
        
    return render_template('forgot_password.html')


@main.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    """Reset password page using the stored token in user record"""
    # Find user with this token
    user = User.query.filter_by(confirmation_token=token).first()
    
    if not user:
        flash('Link de redefinição de senha inválido ou expirado.', 'error')
        return redirect(url_for('main.login'))
        
    # Check if token is expired
    if user.token_expiration < datetime.utcnow():
        flash('O link de redefinição de senha expirou. Solicite um novo.', 'error')
        return redirect(url_for('main.login'))
    
    if request.method == 'POST':
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        
        # Validate password
        if not password or len(password) < 8:
            flash('A senha deve ter pelo menos 8 caracteres.', 'error')
            return render_template('reset_password.html', token=token)
        
        # Check if passwords match
        if password != confirm_password:
            flash('As senhas não coincidem.', 'error')
            return render_template('reset_password.html', token=token)
        
        # Validate password strength
        password_validation = validate_password_strength(password)
        if not password_validation['valid']:
            flash(password_validation['message'], 'error')
            return render_template('reset_password.html', token=token)
        
        # Set new password
        user.set_password(password)
        
        # Clear the token
        user.confirmation_token = None
        user.token_expiration = None
        db.session.commit()
        
        flash('Sua senha foi alterada com sucesso. Agora você pode fazer login com sua nova senha.', 'success')
        return redirect(url_for('main.login'))
    
    # GET request - show the form
    return render_template('reset_password.html', token=token)

# Admin test route for email
@main.route('/admin/test-email', methods=['GET', 'POST'])
@admin_required
def admin_test_email():
    """Admin endpoint to test email configuration"""
    if request.method == 'POST':
        test_email = request.form.get('email')
        if not test_email:
            flash('Por favor, forneça um endereço de e-mail.', 'error')
            return redirect(url_for('main.admin_test_email'))
        
        # Check if using custom settings
        use_custom = request.form.get('use_custom') == 'true'
        
        # Configuration to use
        mail_server = Config.MAIL_SERVER
        mail_port = Config.MAIL_PORT
        mail_use_tls = Config.MAIL_USE_TLS
        mail_username = Config.MAIL_USERNAME
        mail_password = Config.MAIL_PASSWORD
        mail_sender = Config.MAIL_DEFAULT_SENDER
        
        # If using custom settings, get them from the form
        if use_custom:
            custom_server = request.form.get('custom_mail_server')
            custom_port = request.form.get('custom_mail_port')
            custom_use_tls = request.form.get('custom_mail_use_tls')
            custom_username = request.form.get('custom_mail_username')
            custom_password = request.form.get('custom_mail_password')
            custom_sender = request.form.get('custom_mail_sender')
            
            # Only override values that were provided
            if custom_server:
                mail_server = custom_server
            if custom_port:
                mail_port = int(custom_port)
            if custom_use_tls:
                mail_use_tls = custom_use_tls.lower() == 'true'
            if custom_username:
                mail_username = custom_username
            if custom_password:
                mail_password = custom_password
            if custom_sender:
                mail_sender = custom_sender
        
        # Check if essential configuration is provided
        if not (mail_server and mail_port and mail_username and mail_password):
            if use_custom:
                flash('A configuração personalizada de email está incompleta. Preencha todos os campos obrigatórios.', 'error')
            else:
                flash('A configuração de email está incompleta. Verifique as variáveis de ambiente ou use configurações personalizadas.', 'error')
            return redirect(url_for('main.admin_test_email'))
            
        try:
            import smtplib
            from email.mime.text import MIMEText
            from email.mime.multipart import MIMEMultipart
            import logging
            
            # Log email configuration for debugging
            logging.info(f"Sending test email to {test_email}")
            logging.info(f"MAIL_SERVER: {mail_server}")
            logging.info(f"MAIL_PORT: {mail_port}")
            logging.info(f"MAIL_USE_TLS: {mail_use_tls}")
            logging.info(f"MAIL_USERNAME exists: {bool(mail_username)}")
            logging.info(f"MAIL_PASSWORD exists: {bool(mail_password)}")
            logging.info(f"MAIL_SENDER: {mail_sender}")
            
            # Get custom subject if provided
            subject = request.form.get('teste_assunto') or 'BMH - Teste de Email'
            
            # Create the email content with properly formatted From header
            from email.utils import formataddr
            msg = MIMEMultipart()
            msg['From'] = formataddr(("BMH 360º", mail_sender))
            msg['To'] = test_email
            msg['Subject'] = subject
            
            # Email body with custom configuration details if used
            config_info = ""
            if use_custom:
                config_info = f" (usando configuração personalizada: {mail_server}:{mail_port})"
            
            # Email body - using the original simple format
            email_body = f"""
            <html>
           
            <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
                <h2>Teste de Email</h2>
                <p>Este é um email de teste enviado em {datetime.utcnow().strftime('%d/%m/%Y %H:%M:%S')} UTC{config_info}.</p>
                <p>Se você está recebendo este email, a configuração de email está funcionando corretamente.</p>
            </body>
            </html>
            """
            
            # Add both HTML and plain text versions
            part1 = MIMEText(email_body, 'html')
            
            msg.attach(part1)
            
            
            # Connect to the SMTP server
            logging.info(f"Connecting to SMTP server: {mail_server}:{mail_port}")
            server = smtplib.SMTP(mail_server, mail_port)
            
            # Enable TLS if configured
            if mail_use_tls:
                server.starttls()
            
            # Login with credentials
            logging.info("Attempting SMTP login")
            server.login(mail_username, mail_password)
            
            # Send the email
            logging.info(f"Sending email to {test_email}")
            server.send_message(msg)
            server.quit()
            
            logging.info(f"Test email sent successfully to {test_email}")
            
            if use_custom:
                flash(f'Email de teste enviado com sucesso para {test_email} usando configurações personalizadas!', 'success')
            else:
                flash(f'Email de teste enviado com sucesso para {test_email}!', 'success')
            
        except Exception as e:
            flash(f'Erro ao enviar email de teste: {str(e)}', 'error')
            logging.error(f"Error sending test email: {str(e)}")
            
        return redirect(url_for('main.admin_test_email'))
    
    return render_template('admin/test_email.html', config=Config)

# Admin routes for CVS database management
@main.route('/admin/database-manager', methods=['GET'])
@admin_required
def admin_cvs_database():
    # Get a list of all CVS members for display
    cvs_members = CVSMember.query.order_by(CVSMember.full_name).all()
    
    # Get a list of all registered users
    users = User.query.filter(User.is_cvs_member == False).order_by(User.full_name).all()
    
    # Create a list of registered users (BMH members) who are not in CVS
    registered_users = []
    for user in users:
        # Check if the user already exists in CVSMember table
        if not CVSMember.query.filter_by(cpf=user.cpf).first():
            # Convert User to a structure similar to CVSMember for template compatibility
            registered_user = {
                'id': f"user_{user.id}",  # Prefix with 'user_' to distinguish from CVSMember ids
                'id_dav': None,
                'cpf': user.cpf,
                'full_name': user.full_name,
                'email': user.email,  # Keep as None if no email
                'is_registered': user.password_hash is not None,  # Only registered if they have a password
                'is_admin': user.is_admin
            }
            registered_users.append(registered_user)
    
    # Convert CVS members to dictionaries with proper registration status
    cvs_members_list = []
    for cvs_member in cvs_members:
        user = User.query.filter_by(cpf=cvs_member.cpf).first()
        cvs_member_dict = {
            'id': cvs_member.id,
            'id_dav': cvs_member.id_dav,
            'cpf': cvs_member.cpf,
            'full_name': cvs_member.full_name,
            'is_registered': user is not None and user.password_hash is not None,  # Only registered if they have a password
            'is_cvs': True,
            'is_admin': user.is_admin if user else False,
            'email': user.email if user else None  # Keep as None if no user or no email
        }
        cvs_members_list.append(cvs_member_dict)
    
    # Combine both lists for the "All Members" tab
    all_members = []
    
    # Add registered users first
    for user in User.query.order_by(User.full_name).all():
        cvs_member = CVSMember.query.filter_by(cpf=user.cpf).first()
        member_dict = {
            'id': f"user_{user.id}" if not cvs_member else str(cvs_member.id),
            'id_dav': cvs_member.id_dav if cvs_member else None,
            'cpf': user.cpf,
            'full_name': user.full_name,
            'email': user.email,  # Keep as None if no email
            'is_registered': user.password_hash is not None,
            'is_cvs': bool(cvs_member and cvs_member.id_dav),
            'is_admin': user.is_admin
        }
        all_members.append(member_dict)
    
    # Add CVS members that don't have user accounts
    for cvs_member in cvs_members:
        user = User.query.filter_by(cpf=cvs_member.cpf).first()
        if not user:
            member_dict = {
                'id': cvs_member.id,
                'id_dav': cvs_member.id_dav,
                'cpf': cvs_member.cpf,
                'full_name': cvs_member.full_name,
                'email': None,  # No email for CVS members without user accounts
                'is_registered': False,
                'is_cvs': True,
                'is_admin': False
            }
            all_members.append(member_dict)
    
    # Sort the combined list by full_name
    all_members.sort(key=lambda x: x['full_name'].lower())
    
    # Get counts
    cvs_members_count = len(cvs_members)
    registered_users_count = len(registered_users)
    total_count = len(all_members)
    
    # Get import results from session if available, then remove from session
    import_results = session.pop('import_results', None)
    
    return render_template('admin/cvs_database.html', 
                           cvs_members=cvs_members,
                           registered_users=registered_users,
                           all_members=all_members,
                           total_count=total_count,
                           cvs_members_count=cvs_members_count,
                           registered_users_count=registered_users_count,
                           import_results=import_results)

@main.route('/admin/upload-csv', methods=['POST'])
@admin_required
def admin_upload_csv():
    # Check if a file was uploaded
    if 'csv_file' not in request.files:
        flash('Nenhum arquivo foi enviado.', 'error')
        return redirect(url_for('main.admin_data_import'))
        
    file = request.files['csv_file']
    
    # Check if the file is empty
    if file.filename == '':
        flash('Nenhum arquivo foi selecionado.', 'error')
        return redirect(url_for('main.admin_data_import'))
        
    # Check if the file is a supported format
    if not (file.filename.endswith('.csv') or file.filename.endswith('.xlsx') or file.filename.endswith('.xls')):
        flash('Por favor, envie um arquivo CSV ou Excel (.xlsx, .xls).', 'error')
        return redirect(url_for('main.admin_data_import'))
    
    try:
        # Save the file temporarily
        import tempfile
        import os
        
        temp_dir = tempfile.mkdtemp()
        temp_path = os.path.join(temp_dir, secure_filename(file.filename))
        file.save(temp_path)
        
        # Process the file
        result = update_cvs_members(file_path=temp_path)
        
        # Clean up the temporary file
        os.remove(temp_path)
        os.rmdir(temp_dir)
        
        if "error" in result:
            flash(result["error"], 'error')
            return redirect(url_for('main.admin_data_import'))
            
        # Store results in session for display
        session['import_results'] = {
            'summary': {
                'added': result.get('added', 0),
                'skipped': result.get('skipped', 0),
                'total': result.get('added', 0) + result.get('skipped', 0)
            },
            'skipped_records': result.get('skipped_records', []),
            'timestamp': datetime.now().strftime('%d/%m/%Y %H:%M:%S')
        }
        
        # Show success message
        if result.get('added', 0) > 0:
            flash(f'{result["added"]} registros foram importados com sucesso.', 'success')
        else:
            flash('Nenhum registro novo foi importado.', 'warning')
            
    except Exception as e:
        flash(f'Erro ao processar o arquivo: {str(e)}', 'error')
        
    return redirect(url_for('main.admin_data_import'))

@main.route('/admin/download-template', methods=['GET'])
@admin_required
def admin_download_template():
    """Generate and download a CSV template file"""
    try:
        from io import StringIO
        import csv
        
        # Create a CSV file in memory
        csv_data = StringIO()
        writer = csv.writer(csv_data)
        
        # Write the header row
        writer.writerow(['ID DAV', 'CPF', 'Nome do Profissional'])
        
        # Write a sample row
        writer.writerow(['c391fec2-2415-4810-a8ff-4e2a03de6113', '123.456.789-00', 'Nome Sobrenome'])
        
        # Prepare the response
        from flask import Response
        response = Response(
            csv_data.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': 'attachment; filename=template_cvs_members.csv'}
        )
        
        return response
    except Exception as e:
        flash(f'Erro ao gerar o template: {str(e)}', 'error')
        return redirect(url_for('main.admin_data_import'))

@main.route('/admin/delete-member/<member_id>', methods=['POST'])
@admin_required
def admin_delete_member(member_id):
    """Delete a user from the database (could be a CVSMember or a User)"""
    success = False
    message = ''
    
    # First check if the ID is prefixed with "user_" (for system users)
    if str(member_id).startswith("user_"):
        # Extract the numeric part
        try:
            user_id = int(member_id.replace("user_", ""))
            user = User.query.get_or_404(user_id)
            user_name = user.full_name  # Store name before deletion
            
            db.session.delete(user)
            db.session.commit()
            success = True
            message = f'Usuário {user_name} excluído com sucesso!'
        except Exception as e:
            db.session.rollback()
            message = f'Erro ao excluir usuário: {str(e)}'
    else:
        # Regular CVS member
        try:
            member_id_int = int(member_id)
            member = CVSMember.query.get_or_404(member_id_int)
            member_name = member.full_name  # Store name before deletion
            
            db.session.delete(member)
            db.session.commit()
            success = True
            message = f'Usuário {member_name} excluído com sucesso!'
        except Exception as e:
            db.session.rollback()
            message = f'Erro ao excluir usuário: {str(e)}'
    
    # Check if it's an AJAX request
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'success': success, 'message': message})
    
    # For regular requests, flash the message and redirect
    flash(message, 'success' if success else 'error')
    return redirect(url_for('main.admin_cvs_database'))

@main.route('/admin/delete-all-members', methods=['POST'])
@admin_required
def admin_delete_all_members():
    """Delete all non-admin users from the database"""
    try:
        # Get total count before deletion
        count = CVSMember.query.count()
        
        # Delete all CVS members
        CVSMember.query.delete()
        db.session.commit()
        
        flash(f'Todos os usuários pré registrados ({count}) foram excluídos com sucesso.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao excluir usuários: {str(e)}', 'error')
        
    return redirect(url_for('main.admin_cvs_database'))

@main.route('/download-result-pdf/<int:result_id>')
def download_result_pdf(result_id):
    """Generate and download a PDF version of the form result"""
    # Import required models
    from app.models import User, FormResult, Patient
    
    # Get the form result
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Get the form result for verification
    form_result = FormResult.query.get(result_id)
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('main.login'))
    
    # For authenticated users, check authorization
    if 'user_email' in session and 'user_id' in session:
        user_id = session['user_id']
        user = User.query.get(user_id)
        
        if not user:
            flash('Usuário não encontrado.', 'error')
            return redirect(url_for('main.login'))
        
        # Check if user is authorized to view this result
        if str(user_id) != result['professional_id'] and not user.is_admin and not form_result.share_token:
            flash('Você não tem permissão para acessar este resultado', 'error')
            return redirect(url_for('main.dashboard'))
    else:
        # For unauthenticated users, check for token or OTP verification
        token = request.args.get('token')
        
        # First check for share_id in verified_shares session
        verified_shares = session.get('verified_shares', {})
        if form_result.share_id in verified_shares:
            expires_at = datetime.fromisoformat(verified_shares[form_result.share_id])
            if expires_at < datetime.utcnow():
                flash('Sessão expirada. Por favor, verifique novamente.', 'error')
                return redirect(url_for('main.verify_share', share_id=form_result.share_id))
        # Then check for token if no valid OTP verification
        elif not token or not form_result or form_result.share_token != token:
            flash('Acesso não autorizado. Por favor, use o link compartilhado completo.', 'error')
            return redirect(url_for('main.login'))
    
    # Find the patient associated with this result
    patient = Patient.query.filter_by(email=result['user_identifier']).first()
    
    # With our token system, this should always succeed
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get professional name
    from app.models import User
    professional = User.query.get(result['professional_id']) if result['professional_id'] else None
    professional_name = professional.full_name if professional else "Não especificado"
    
    # Common template variables for all form types
    template_vars = {
        'result': result,
        'patient_name': patient_name,
        'professional_name': professional_name,
        'form_data': result['form_data'],
        'pdf_download': True,
        'now': datetime.now()
    }
    
    # Form-specific handling
    if result['form_name'] == 'form1':
        template_vars['form_display_name'] = 'Escala de Estágios de Mudança'
        
        # Import questions and scoring module for form1
        from app.forms.form1.questions import QUESTIONS
        from app.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
        
        # Dynamic recalculation with the latest scoring algorithm
        if result['form_data']:
            try:
                latest_result_data = process_responses(result['form_data'])
                
                # Add form1-specific variables
                template_vars['questions'] = QUESTIONS
                template_vars['score_data'] = latest_result_data['scores']
                template_vars['subscale_mapping'] = QUESTION_MAPPING
                template_vars['omit_questions'] = OMIT_QUESTIONS
                
                # Store chart data for later image generation
                bar_chart_data_json = latest_result_data['bar_chart']
                radar_chart_data_json = latest_result_data['radar_chart']
            except Exception as e:
                print(f"Error processing form1 data: {str(e)}")
    
    elif result['form_name'] == 'form2':
        template_vars['form_display_name'] = 'Roda da Saúde'
        
        # Import questions for form2
        from app.forms.form2.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    
    elif result['form_name'] == 'form3':
        template_vars['form_display_name'] = 'Rastreamento Metabólico'
        
        # Import questions for form3
        from app.forms.form3.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    
    elif result['form_name'] == 'form4':
        template_vars['form_display_name'] = 'DASS-21'
        
        # Import questions for form4
        from app.forms.form4.questions import QUESTIONS
        template_vars['questions'] = QUESTIONS
    
    else:
        # For other forms (future implementation)
        template_vars['form_display_name'] = result['form_name'].capitalize()
        template_vars['questions'] = []  # This would need to be populated based on the form type
    
    # Render the template with appropriate variables
    html = render_template(f'{result["form_name"]}/view_result_pdf.html', **template_vars)
    
    # Try different PDF generation libraries
    import io
    from flask import make_response
    
    # First try WeasyPrint (best quality but has more dependencies)
    try:
        from weasyprint import HTML
        from weasyprint.text.fonts import FontConfiguration
        
        print("Using WeasyPrint for PDF generation")
        
        # Generate chart images for form1 if needed
        if result['form_name'] == 'form1' and 'bar_chart_data_json' in locals():
            try:
                # Set up image generation for charts
                import plotly.graph_objects as go
                import os
                import json
                
                # Create static directory if it doesn't exist
                os.makedirs('app/static/tmp', exist_ok=True)
                
                # Generate bar chart image
                bar_chart_data = json.loads(bar_chart_data_json)
                bar_fig = go.Figure()
                
                # Add background colored regions for stages
                bar_fig.add_shape(
                    type="rect", x0=0, x1=8, y0=-0.5, y1=1.5,
                    fillcolor="rgba(254, 226, 226, 0.5)", line=dict(width=0), layer="below"
                )
                bar_fig.add_shape(
                    type="rect", x0=8, x1=11, y0=-0.5, y1=1.5,
                    fillcolor="rgba(254, 249, 195, 0.5)", line=dict(width=0), layer="below"
                )
                bar_fig.add_shape(
                    type="rect", x0=11, x1=14, y0=-0.5, y1=1.5,
                    fillcolor="rgba(219, 234, 254, 0.5)", line=dict(width=0), layer="below"
                )
                
                # Add the bar for readiness score
                bar_fig.add_trace(go.Bar(
                    x=[template_vars['score_data']['readiness_score']],
                    y=["Prontidão"],
                    orientation='h',
                    marker=dict(color='royalblue'),
                    width=0.6,
                ))
                
                # Add stage indicators - vertical lines
                bar_fig.add_shape(type="line", x0=8, y0=-0.5, x1=8, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
                bar_fig.add_shape(type="line", x0=11, y0=-0.5, x1=11, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
                bar_fig.add_shape(type="line", x0=14, y0=-0.5, x1=14, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
                
                # Update layout for bar chart
                bar_fig.update_layout(
                    # Remove title
                    xaxis=dict(range=[0, 14], dtick=1),
                    yaxis=dict(title=""),
                    height=300, width=650,
                    margin=dict(l=50, r=50, t=50, b=50),
                    paper_bgcolor='white',
                    plot_bgcolor='white',
                )
                
                # Save bar chart image
                bar_img_filename = f'bar_chart_{result_id}.png'
                bar_img_path = f'app/static/tmp/{bar_img_filename}'
                
                # Always use data URLs for WeasyPrint compatibility
                import base64
                bar_img_bytes = bar_fig.to_image(format="png", width=650, height=300, scale=2)
                bar_chart_url = f"data:image/png;base64,{base64.b64encode(bar_img_bytes).decode('utf-8')}"
                print("Bar chart encoded as data URL")
                
                # Generate radar chart
                radar_fig = go.Figure()
                
                # Define categories for the radar chart
                categories = ["Pré-Contemplação", "Contemplação", "Ação", "Manutenção"]
                values = [
                    template_vars['score_data']["subscale_means"]["precontemplation"],
                    template_vars['score_data']["subscale_means"]["contemplation"],
                    template_vars['score_data']["subscale_means"]["action"],
                    template_vars['score_data']["subscale_means"]["maintenance"]
                ]
                
                # Add radar chart trace
                radar_fig.add_trace(go.Scatterpolar(
                    r=values,
                    theta=categories,
                    fill='toself',
                    name='Subscale Scores',
                    line_color='royalblue'
                ))
                
                # Update layout for radar chart
                radar_fig.update_layout(
                    # Remove title
                    polar=dict(
                        radialaxis=dict(
                            visible=True,
                            range=[0, 5]
                        ),
                    ),
                    showlegend=False,
                    height=400, width=550,
                    margin=dict(l=80, r=80, t=50, b=50),
                    paper_bgcolor='white',
                )
                
                # Add annotations for better label positioning
                radar_fig.add_annotation(text="Pré-Contemplação", x=0.5, y=1.09, showarrow=False, xref="paper", yref="paper")
                radar_fig.add_annotation(text="Contemplação", x=0.89, y=0.5, showarrow=False, xref="paper", yref="paper")
                radar_fig.add_annotation(text="Ação", x=0.5, y=-0.088, showarrow=False, xref="paper", yref="paper")
                radar_fig.add_annotation(text="Manutenção", x=0.135, y=0.5, showarrow=False, xref="paper", yref="paper")
                
                # Hide the original axis labels
                radar_fig.update_polars(angularaxis_showticklabels=False)
                
                # Save radar chart image - always use data URLs
                radar_img_bytes = radar_fig.to_image(format="png", width=550, height=400, scale=2)
                radar_chart_url = f"data:image/png;base64,{base64.b64encode(radar_img_bytes).decode('utf-8')}"
                print("Radar chart encoded as data URL")
                
                # Render template with chart images
                html = render_template(
                    'view_result_pdf.html',
                    **template_vars,
                    bar_chart_img=bar_chart_url,
                    radar_chart_img=radar_chart_url
                )
                
                print(f"Successfully generated chart images as data URLs")
            except Exception as e:
                print(f"Error generating chart images: {str(e)}")
                # Keep using the HTML without chart images
        
        # Enhanced options for WeasyPrint
        font_config = FontConfiguration()
        
        # Generate PDF in memory with improved options
        pdf_file = io.BytesIO()
        HTML(string=html).write_pdf(
            pdf_file,
            font_config=font_config,
            presentational_hints=True
        )
        pdf_file.seek(0)
        
        # Create response
        response = make_response(pdf_file.getvalue())
        response.headers['Content-Type'] = 'application/pdf'
        response.headers['Content-Disposition'] = f'attachment; filename="resultado_{result_id}_{patient_name}.pdf"'
        
        # Clean up any temporary images
        try:
            if 'bar_img_path' in locals() and os.path.exists(bar_img_path):
                os.remove(bar_img_path)
            if 'radar_img_path' in locals() and os.path.exists(radar_img_path):
                os.remove(radar_img_path)
        except Exception as e:
            print(f"Error cleaning up temp files: {str(e)}")
        
        return response
    except ImportError:
        print("WeasyPrint not available, trying pdfkit")
        # If WeasyPrint fails, try pdfkit (requires wkhtmltopdf)
        try:
            import pdfkit
            import tempfile
            
            # Save HTML to temp file
            with tempfile.NamedTemporaryFile(suffix='.html', delete=False) as temp_html:
                temp_html.write(html.encode('utf-8'))
                temp_html_path = temp_html.name
            
            # Create temp PDF file
            with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as temp_pdf:
                temp_pdf_path = temp_pdf.name
            
            # Enhanced configuration for pdfkit to render JavaScript
            options = {
                'page-size': 'A4',
                'encoding': 'UTF-8',
                'no-outline': None,
                'quiet': '',
                'javascript-delay': 1000,  # Wait 1 second for JS to execute
                'enable-javascript': True,
                'enable-local-file-access': True,
                'print-media-type': True,
                'enable-plugins': True
            }
            
            # Generate PDF
            pdfkit.from_file(temp_html_path, temp_pdf_path, options=options)
            
            # Read PDF file
            with open(temp_pdf_path, 'rb') as pdf_file:
                pdf_data = pdf_file.read()
            
            # Clean up temp files
            import os
            os.unlink(temp_html_path)
            os.unlink(temp_pdf_path)
            
            # Create response
            response = make_response(pdf_data)
            response.headers['Content-Type'] = 'application/pdf'
            response.headers['Content-Disposition'] = f'attachment; filename="resultado_{result_id}_{patient_name}.pdf"'
            
            return response
        except Exception as e:
            print(f"PDF generation error (pdfkit): {str(e)}")
            # User-friendly error message
            flash('Não foi possível gerar o PDF. Por favor, tente novamente mais tarde ou entre em contato com o suporte.', 'error')
            return redirect(url_for(f'{form_name}.view_result', result_id=result_id))
    except Exception as e:
        print(f"PDF generation error (WeasyPrint): {str(e)}")
        flash('Não foi possível gerar o PDF. Por favor, tente novamente mais tarde ou entre em contato com o suporte.', 'error')
        return redirect(url_for(f'{form_name}.view_result', result_id=result_id))
@main.route('/admin/add-member', methods=['POST'])
@admin_required
def admin_add_member():
    """Add a new non-registered user, who can optionally be a CVS member."""
    try:
        # Get form data
        full_name = request.form.get('full_name')
        cpf = request.form.get('cpf')
        email = request.form.get('email')
        id_dav = request.form.get('id_dav')
        is_admin = request.form.get('is_admin') == 'on'  # Checkbox value will be 'on' when checked
        is_cvs_member = request.form.get('is_cvs_member') == 'on'  # Checkbox value will be 'on' when checked
        
        # Validate CPF
        cpf_validation = validate_cpf(cpf)
        if not cpf_validation['valid']:
            flash('CPF inválido. Por favor, verifique o formato.', 'error')
            return redirect(url_for('main.admin_cvs_database'))
        
        # Check if member with this CPF already exists in either table
        existing_member = CVSMember.query.filter_by(cpf=cpf_validation['cpf']).first()
        existing_user = User.query.filter_by(cpf=cpf_validation['cpf']).first()
        
        if existing_member or existing_user:
            flash(f'Um usuário com o CPF {cpf_validation["cpf"]} já existe na base de dados.', 'error')
            return redirect(url_for('main.admin_cvs_database'))
        
        # Create new CVS member only if is_cvs_member is True
        if is_cvs_member:
            new_member = CVSMember(
                full_name=full_name,
                cpf=cpf_validation['cpf'],
                id_dav=id_dav
            )
            db.session.add(new_member)
        
        # Always create a User entry - email is optional
        new_user = User(
            full_name=full_name,
            cpf=cpf_validation['cpf'],
            email=email,  # This can be None
            is_cvs_member=is_cvs_member,
            is_admin=is_admin,
            password_hash=None  # Explicitly set to None to indicate not registered
        )
        db.session.add(new_user)
        
        db.session.commit()
        
        member_status = []
        if is_cvs_member:
            member_status.append("membro do CVS")
        if is_admin:
            member_status.append("administrador")
        if not member_status:
            member_status.append("Pré Registrado")
            
        status_text = " e ".join(member_status)
        flash(f'Usuário {full_name} adicionado como {status_text} com sucesso!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao adicionar usuário: {str(e)}', 'error')
        print(f"Error: {str(e)}")
    
    return redirect(url_for('main.admin_cvs_database'))

@main.route('/admin/edit-member', methods=['POST'])
@admin_required
def admin_edit_member():
    try:
        member_id = request.form.get('member_id')
        full_name = request.form.get('full_name')
        cpf = request.form.get('cpf')
        email = request.form.get('email')
        id_dav = request.form.get('id_dav')
        is_admin = request.form.get('is_admin') == 'on'  # Checkbox value will be 'on' when checked
        is_cvs_member = request.form.get('is_cvs_member') == 'on'  # Checkbox value will be 'on' when checked
        
        # Validate CPF
        cpf_validation = validate_cpf(cpf)
        if not cpf_validation['valid']:
            flash('CPF inválido. Por favor, verifique o formato.', 'error')
            return redirect(url_for('main.admin_cvs_database'))
        
        # Clean CPF format
        formatted_cpf = cpf_validation['cpf']
        
        # Check if we're editing a User or a CVSMember
        if str(member_id).startswith("user_"):
            # Extract the numeric part
            user_id = int(str(member_id).replace("user_", ""))
            user = User.query.get(user_id)
            if not user:
                flash('Usuário não encontrado.', 'error')
                return redirect(url_for('main.admin_cvs_database'))
            
            # Check if another user with this CPF already exists (if CPF was changed)
            if user.cpf != formatted_cpf:
                existing_user = User.query.filter_by(cpf=formatted_cpf).first()
                if existing_user and existing_user.id != user_id:
                    flash(f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.', 'error')
                    return redirect(url_for('main.admin_cvs_database'))
            
            # Update user data
            user.full_name = full_name
            user.cpf = formatted_cpf
            user.email = email if email else user.email  # Don't remove existing email
            user.is_admin = is_admin  # Update admin status
            user.is_cvs_member = is_cvs_member  # Update CVS member status
            
            # Handle CVS member status
            cvs_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
            if is_cvs_member:
                if not cvs_member:
                    # Create new CVS member entry
                    cvs_member = CVSMember(
                        full_name=full_name,
                        cpf=formatted_cpf,
                        id_dav=id_dav
                    )
                    db.session.add(cvs_member)
                else:
                    # Update existing CVS member
                    cvs_member.full_name = full_name
                    cvs_member.id_dav = id_dav
            elif cvs_member and not is_cvs_member:
                # Remove CVS member entry if exists and user is no longer a CVS member
                db.session.delete(cvs_member)
            
            db.session.commit()
            
            status_changes = []
            if is_cvs_member != user.is_cvs_member and id_dav:  # Only count as status change if ID DAV is provided
                status_changes.append("status CVS atualizado")
            if is_admin != user.is_admin:
                status_changes.append("privilégios de administrador atualizados")
            
            if status_changes:
                flash(f'Usuário {full_name} atualizado com sucesso! ({", ".join(status_changes)})', 'success')
            else:
                flash(f'Dados do usuário {full_name} atualizados com sucesso!', 'success')
        else:
            # Regular CVSMember
            member = CVSMember.query.get(member_id)
            if not member:
                flash('Usuário não encontrado.', 'error')
                return redirect(url_for('main.admin_cvs_database'))
            
            # Check if another member with this CPF already exists (if CPF was changed)
            if member.cpf != formatted_cpf:
                existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
                if existing_member and existing_member.id != int(member_id):
                    flash(f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.', 'error')
                    return redirect(url_for('main.admin_cvs_database'))
            
            # Update member data
            member.full_name = full_name
            member.cpf = formatted_cpf
            member.id_dav = id_dav if is_cvs_member else None
            
            # For CVS members, we need to check if they have a User account to update admin status
            user = User.query.filter_by(cpf=formatted_cpf).first()
            if user:
                user.is_admin = is_admin
                user.is_cvs_member = is_cvs_member
                user.email = email if email else user.email  # Update email if provided
            elif email:  # If no user exists but email is provided, create a new user
                new_user = User(
                    full_name=full_name,
                    cpf=formatted_cpf,
                    email=email,
                    is_admin=is_admin,
                    is_cvs_member=is_cvs_member
                )
                db.session.add(new_user)
            
            # If no longer a CVS member, remove the CVS member entry
            if not is_cvs_member:
                db.session.delete(member)
            
            db.session.commit()
            
            status_changes = []
            if is_cvs_member != bool(member.id_dav) and id_dav:  # Only count as status change if ID DAV is provided
                status_changes.append("status CVS atualizado")
            if user and is_admin != user.is_admin:
                status_changes.append("privilégios de administrador atualizados")
            
            if status_changes:
                flash(f'Usuário {full_name} atualizado com sucesso! ({", ".join(status_changes)})', 'success')
            else:
                flash(f'Dados do usuário {full_name} atualizados com sucesso!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao atualizar usuário: {str(e)}', 'error')
        print(f"Error: {str(e)}")
    
    return redirect(url_for('main.admin_cvs_database'))

@main.route('/cancel-form/<int:result_id>', methods=['POST'])
def cancel_form(result_id=None):
    """Cancel a pending form or multiple forms"""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    user_id = session['user_id']
    
    # Check if multiple forms are being cancelled (from the date row)
    form_ids_json = request.form.get('formIds')
    if form_ids_json:
        try:
            # Parse the JSON array of form IDs
            form_ids = json.loads(form_ids_json)
            
            if not form_ids:
                flash('Nenhum formulário para cancelar.', 'warning')
                return redirect(url_for('main.dashboard'))
                
            # Track if any forms were successfully cancelled
            any_cancelled = False
            patient = None
            
            # Process each form ID
            for form_id in form_ids:
                # Get the form result
                from app.forms.utils import get_form_result
                success, result, error = get_form_result(form_id)
                
                if not success:
                    continue
                
                # Check authorization
                if str(user_id) != result['professional_id']:
                    continue
                
                # Get patient (only need to do this once)
                if not patient:
                    patient_email = result['user_identifier']
                    patient = Patient.query.filter_by(email=patient_email, professional_id=user_id).first()
                    
                    if not patient:
                        continue
                
                # Update the form status to cancelled
                form_result = FormResult.query.get(form_id)
                if form_result and form_result.submission_status == 'pending':
                    form_result.submission_status = 'cancelled'
                    
                    # Also remove this form from the patient's in-progress forms
                    form_name = result['form_name']
                    
                    # Get current in-progress forms
                    forms_in_progress = json.loads(patient.forms_in_progress) if patient.forms_in_progress else []
                    
                    # Remove this form if it's in the list
                    if form_name in forms_in_progress:
                        forms_in_progress.remove(form_name)
                        patient.forms_in_progress = json.dumps(forms_in_progress)
                    
                    any_cancelled = True
            
            # Commit all changes at once
            if any_cancelled:
                try:
                    db.session.commit()
                    flash('Link cancelado com sucesso. O paciente não poderá mais acessá-lo.', 'success')
                except Exception as e:
                    db.session.rollback()
                    flash(f'Erro ao cancelar link: {str(e)}', 'error')
            else:
                flash('Nenhum formulário pendente encontrado para cancelar.', 'warning')
                
            return redirect(url_for('main.dashboard'))
                
        except Exception as e:
            flash(f'Erro ao processar solicitação: {str(e)}', 'error')
            return redirect(url_for('main.dashboard'))
    
    # Single form cancellation (legacy route support)
    if result_id:
        # Get the form result
        from app.forms.utils import get_form_result
        success, result, error = get_form_result(result_id)
        
        if not success:
            flash(f'Erro ao recuperar informações do formulário: {error}', 'error')
            return redirect(url_for('main.dashboard'))
        
        # Check authorization
        if str(user_id) != result['professional_id']:
            flash('Você não tem permissão para cancelar este formulário.', 'error')
            return redirect(url_for('main.dashboard'))
        
        # Get patient
        patient_email = result['user_identifier']
        patient = Patient.query.filter_by(email=patient_email, professional_id=user_id).first()
        
        if not patient:
            flash('Paciente não encontrado.', 'error')
            return redirect(url_for('main.dashboard'))
        
        # Update the form status to cancelled
        form_result = FormResult.query.get(result_id)
        if form_result and form_result.submission_status == 'pending':
            form_result.submission_status = 'cancelled'
            
            # Also remove this form from the patient's in-progress forms
            form_name = result['form_name']
            try:
                # Get current in-progress forms
                forms_in_progress = json.loads(patient.forms_in_progress) if patient.forms_in_progress else []
                
                # Remove this form if it's in the list
                if form_name in forms_in_progress:
                    forms_in_progress.remove(form_name)
                    patient.forms_in_progress = json.dumps(forms_in_progress)
                
                db.session.commit()
                flash('Link cancelado com sucesso. O paciente não poderá mais acessá-lo.', 'success')
            except Exception as e:
                db.session.rollback()
                flash(f'Erro ao cancelar formulário: {str(e)}', 'error')
        else:
            flash('Este formulário não pode ser cancelado porque não está pendente.', 'warning')
    else:
        flash('Nenhum formulário especificado para cancelar.', 'warning')
    
    return redirect(url_for('main.dashboard'))

@main.route('/resend-form/<int:result_id>', methods=['POST'])
def resend_form(result_id):
    """Resend cancelled forms to the patient"""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    user_id = session['user_id']
    professional_name = session.get('full_name', '')
    force_resend = request.form.get('force_resend') == 'true'
    
    # Only check submission token if we're actually resending (force_resend is true)
    if force_resend:
        submission_token = request.form.get('submission_token')
        if not submission_token or submission_token != session.get('submission_token'):
            flash('Token de submissão inválido ou expirado.', 'error')
            return redirect(url_for('main.dashboard'))
        
        # Clear the submission token to prevent reuse
        session.pop('submission_token', None)
    
    # Get form IDs to resend
    form_ids_json = request.form.get('form_ids')
    if form_ids_json:
        try:
            form_ids = json.loads(form_ids_json)
        except json.JSONDecodeError:
            flash('Erro ao processar IDs dos formulários.', 'error')
            return redirect(url_for('main.dashboard'))
    else:
        # Legacy support for single form resend
        form_ids = [result_id]
    
    if not form_ids:
        flash('Nenhum formulário para reenviar.', 'warning')
        return redirect(url_for('main.dashboard'))
    
    # Get the first form result to get patient info
    from app.forms.utils import get_form_result
    success, first_result, error = get_form_result(form_ids[0])
    
    if not success:
        flash(f'Erro ao recuperar informações do formulário: {error}', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Check authorization
    if str(user_id) != first_result['professional_id']:
        flash('Você não tem permissão para reenviar estes formulários.', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Get patient
    patient_email = first_result['user_identifier']
    patient = Patient.query.filter_by(email=patient_email, professional_id=user_id).first()
    
    if not patient:
        flash('Paciente não encontrado.', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Get all form results to resend
    form_results = []
    form_names = []
    for form_id in form_ids:
        success, result, error = get_form_result(form_id)
        if success and result['submission_status'] == 'cancelled':
            form_results.append(result)
            form_names.append(result['form_name'])
    
    if not form_results:
        flash('Nenhum formulário cancelado encontrado para reenviar.', 'warning')
        return redirect(url_for('main.dashboard'))
    
    # Map form names to display names and timestamps
    form_info = {
        'form1': {'name': 'Escala de Estágios de Mudança', 'timestamp': patient.last_form1_sent},
        'form2': {'name': 'Roda da Saúde', 'timestamp': patient.last_form2_sent},
        'form3': {'name': 'Rastreamento Metabólico', 'timestamp': patient.last_form3_sent},
        'form4': {'name': 'DASS-21', 'timestamp': patient.last_form4_sent}
    }
    
    # Check if we need to show confirmation page
    if not force_resend:
        # Create previously sent info list for confirmation page
        previously_sent_info = []
        for form_name in form_names:
            if form_name in form_info and form_info[form_name]['timestamp']:
                sent_time = form_info[form_name]['timestamp'].strftime('%d/%m/%Y às %H:%M')
                # Get the form result to check its status
                form_result = FormResult.query.filter_by(
                    user_identifier=patient_email,
                    form_name=form_name,
                    professional_id=user_id
                ).order_by(FormResult.created_at.desc()).first()
                
                previously_sent_info.append({
                    'name': form_info[form_name]['name'],
                    'time': sent_time,
                    'status': form_result.submission_status if form_result else 'pending'
                })
        
        # If forms were previously sent, show confirmation page
        if previously_sent_info:
            # Store form IDs in session for the confirmation page
            session['pending_forms'] = {
                'selected_forms': form_names,
                'form_type': 'existing_patient',
                'patient_name': patient.name
            }
            # Mark that we're coming from the dashboard
            session['from_dashboard'] = True
            # Generate a unique token for this submission
            session['submission_token'] = secrets.token_urlsafe(16)
            
            return render_template('form_resend_confirm.html',
                                patient_name=patient.name,
                                recipient_email=patient_email,
                                previously_sent_info=previously_sent_info,
                                new_forms_names=[])
    
    # Start the resend process
    # Prepare forms for resending
    patient_token = secrets.token_urlsafe(16)
    patient.form_token = patient_token
    
    # Store these forms as "in progress"
    patient.forms_in_progress = json.dumps(form_names)
    patient.forms_completed = json.dumps([])  # Reset completed forms
    patient.all_forms_completed = False
    
    # Update timestamp for all forms
    current_time = datetime.utcnow()
    patient.last_form_sent = current_time
    
    # Update individual form timestamps
    for form_name in form_names:
        if form_name == 'form1':
            patient.last_form1_sent = current_time
        elif form_name == 'form2':
            patient.last_form2_sent = current_time
        elif form_name == 'form3':
            patient.last_form3_sent = current_time
        elif form_name == 'form4':
            patient.last_form4_sent = current_time
    
    # Update all FormResults
    for result in form_results:
        form_result = FormResult.query.get(result['id'])
        if form_result:
            # If the form was completed, create a new record
            if form_result.submission_status == 'completed':
                new_form_result = FormResult(
                    user_identifier=form_result.user_identifier,
                    form_name=form_result.form_name,
                    professional_id=form_result.professional_id,
                    created_at=current_time,
                    submission_status='pending'
                )
                db.session.add(new_form_result)
            else:
                # For pending or cancelled forms, update the existing record
                form_result.created_at = current_time
                form_result.submission_status = 'pending'
                form_result.form_data = None
                form_result.result_data = None
                db.session.add(form_result)
    
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao atualizar estado dos formulários: {str(e)}', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Generate form links
    base_url = request.host_url.rstrip('/')
    form_links = []
    form_display_names = []
    
    for form_name in form_names:
        form_link = f"{base_url}/{form_name}?prof={user_id}&token={patient_token}"
        form_links.append(form_link)
        
        # Get form display name
        if form_name in form_info:
            form_display_names.append(form_info[form_name]['name'])
        else:
            form_display_names.append(form_name.capitalize())
    
    # Prepare email content
    try:
        # Create message
        msg = MIMEMultipart()
        msg['From'] = formataddr(("360BMH", Config.MAIL_DEFAULT_SENDER))
        msg['To'] = patient_email
        msg['Subject'] = 'Formulários de Avaliação - BMH Forms'
        
        # Create HTML content
        html_content = f"""
        <html>
        <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
            <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
                <h2 style="color: #333;">Olá {patient.name},</h2>
                <p>Você recebeu {'os seguintes formulários' if len(form_names) > 1 else 'o seguinte formulário'} de avaliação do profissional {professional_name}:</p>
                <ul style="list-style-type: none; padding-left: 0;">
                    {''.join(f'<li style="margin-bottom: 10px;"><strong>{name}</strong>: <a href="{link}" style="color: #0066cc;">Acessar formulário</a></li>' for name, link in zip(form_display_names, form_links))}
                </ul>
                <p>Por favor, complete {'os formulários' if len(form_names) > 1 else 'o formulário'} o mais breve possível.</p>
                <p>Atenciosamente,<br>Equipe BMH Forms</p>
            </div>
        </body>
        </html>
        """
        
        msg.attach(MIMEText(html_content, 'html'))
        
        # Connect to the SMTP server
        server = smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT)
        server.starttls()  # Enable security
        
        # Login with credentials
        server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
        
        # Send the email
        server.send_message(msg)
        server.quit()
        
        if len(form_names) == 1:
            flash(f'O formulário {form_display_names[0]} foi reenviado com sucesso!', 'success')
        else:
            flash(f'Os formulários foram reenviados com sucesso!', 'success')
        
    except Exception as e:
        flash(f'Erro ao enviar e-mail: {str(e)}', 'error')
        print(f"Error sending email: {str(e)}")
    
    return redirect(url_for('main.dashboard'))

@main.route('/result-resend-confirm')
def result_resend_confirm():
    """Show confirmation page for sending/resending result email"""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    # Get parameters
    result_id = request.args.get('result_id')
    email = request.args.get('email')
    attach_pdf = request.args.get('attach_pdf', 'false').lower() == 'true'
    
    if not result_id:
        flash('Parâmetros inválidos.', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Find the form result
    form_result = FormResult.query.get(result_id)
    if not form_result:
        flash('Resultado não encontrado.', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Check authorization
    user_id = session['user_id']
    if str(user_id) != form_result.professional_id and not session.get('is_admin'):
        flash('Não autorizado.', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Get form name for display
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Get proper form name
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
                         submission_token=submission_token,
                         attach_pdf=attach_pdf)

def generate_otp():
    """Generate a 6-digit OTP"""
    return ''.join(random.choices('0123456789', k=6))

@main.route('/verify-share/<share_id>', methods=['GET', 'POST'])
@limiter.limit("10 per minute")  # Limit verification attempts to 10 per minute per IP
def verify_share(share_id):
    """Handle OTP verification for shared results. This route is publicly accessible."""
    form_result = FormResult.query.filter_by(share_id=share_id).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        return redirect(url_for('main.login'))
    
    # Check if user is logged in and is the professional who sent the form
    if 'user_id' in session:
        user_id = str(session['user_id'])
        if user_id == form_result.professional_id:
            flash('Você não precisa verificar seu email para acessar este resultado. Por favor, acesse o resultado diretamente pelo dashboard.', 'error')
            return redirect(url_for('main.dashboard'))
    
    # If already verified and not expired, redirect to result
    verified_shares = session.get('verified_shares', {})
    if share_id in verified_shares:
        expires_at = datetime.fromisoformat(verified_shares[share_id])
        if expires_at > datetime.utcnow():
            return redirect(url_for('main.view_shared_result', share_id=share_id))
        else:
            # Clear expired verification
            del verified_shares[share_id]
            session['verified_shares'] = verified_shares
            flash('Sessão expirada. Por favor, verifique novamente.', 'error')
    
    if request.method == 'POST':
        email = request.form.get('email')
        otp = request.form.get('otp')
        
        if not email or not otp:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': 'Por favor, preencha todos os campos.'}), 400
            flash('Por favor, preencha todos os campos.', 'error')
            return redirect(url_for('main.verify_share', share_id=share_id))
            
        # Validate that the email matches the intended recipient
        if form_result.recipient_email and email.lower() != form_result.recipient_email.lower():
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': 'Email não autorizado para acessar este resultado.'}), 403
            flash('Email não autorizado para acessar este resultado.', 'error')
            return redirect(url_for('main.verify_share', share_id=share_id))
        
        # Find the OTP code
        otp_code = OTPCode.query.filter_by(
            share_id=share_id,
            email=email,
            code=otp,
            is_used=False
        ).first()
        
        if not otp_code:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': 'Código inválido ou expirado.'}), 400
            flash('Código inválido ou expirado.', 'error')
            return redirect(url_for('main.verify_share', share_id=share_id))
        
        # Check if OTP is expired
        if otp_code.expires_at < datetime.utcnow():
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'error': 'Código expirado. Por favor, solicite um novo código.'}), 400
            flash('Código expirado. Por favor, solicite um novo código.', 'error')
            return redirect(url_for('main.verify_share', share_id=share_id))
        
        # Mark OTP as used
        otp_code.is_used = True
        db.session.commit()
        
        # Store verification in session with 30-minute expiration
        verified_shares = session.get('verified_shares', {})
        verified_shares[share_id] = (datetime.utcnow() + timedelta(minutes=30)).isoformat()
        session['verified_shares'] = verified_shares
        
        flash('Verificação concluída com sucesso!', 'success')
        # Redirect to view result
        return redirect(url_for('main.view_shared_result', share_id=share_id))
    
    return render_template('verify_share.html', share_id=share_id)

@main.route('/request-otp/<share_id>', methods=['POST'])
@limiter.limit("5 per minute")  # Limit OTP requests to 5 per minute per IP
def request_otp(share_id):
    """Request a new OTP code for result verification"""
    form_result = FormResult.query.filter_by(share_id=share_id).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': 'Link inválido ou expirado.'}), 404
        return redirect(url_for('main.verify_share', share_id=share_id))
    
    email = request.form.get('email')
    if not email:
        flash('Email é obrigatório.', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': 'Email é obrigatório.'}), 400
        return redirect(url_for('main.verify_share', share_id=share_id))
        
    # Validate that the email matches the intended recipient
    if form_result.recipient_email and email.lower() != form_result.recipient_email.lower():
        flash('Email não autorizado para acessar este resultado.', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': 'Email não autorizado para acessar este resultado.'}), 403
        return redirect(url_for('main.verify_share', share_id=share_id))
    
    # Invalidate all previous non-used OTPs for this share_id and email combination
    OTPCode.query.filter_by(
        share_id=share_id,
        email=email,
        is_used=False
    ).update({'is_used': True})
    db.session.commit()
    
    # Generate new OTP code
    otp = ''.join(random.choices('0123456789', k=6))
    expires_at = datetime.utcnow() + timedelta(minutes=10)
    
    # Save OTP code
    otp_code = OTPCode(
        share_id=share_id,
        email=email,
        code=otp,
        expires_at=expires_at
    )
    db.session.add(otp_code)
    db.session.commit()
    
    try:
        # Send OTP email
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart
        from flask import current_app
        from email.utils import formataddr
        
        msg = MIMEMultipart()
        msg['From'] = formataddr(("360BMH", current_app.config['MAIL_DEFAULT_SENDER']))
        msg['To'] = email
        msg['Subject'] = 'Código de Verificação - 360BMH'
        
        html_content = f"""
        <html>
        <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
            <div style="">
                <h2 style="color: #333333;">Código de Verificação</h2>
                <p>Olá,</p>
                <p>Seu código de verificação para acessar os resultados é:</p>
                
                <div style="margin: 20px 0; padding: 15px; background-color: #f5f5f5; border-radius: 4px; text-align: center;">
                    <h1 style="margin: 0; color: #333333; letter-spacing: 5px;">{otp}</h1>
                </div>
                
                <p>Este código expira em 10 minutos.</p>
                
                <hr style="border: none; border-top: 1px solid #eee;">
                <p style="font-size: 12px; color: #666;">
                    Atenciosamente,<br>
                    Equipe 360BMH
                </p>
            </div>
        </body>
        </html>
        """
        
        msg.attach(MIMEText(html_content, 'html'))
        
        # Connect to SMTP server and send
        with smtplib.SMTP(current_app.config['MAIL_SERVER'], current_app.config['MAIL_PORT']) as server:
            if current_app.config['MAIL_USE_TLS']:
                server.starttls()
            
            # Login if credentials are provided
            if current_app.config['MAIL_USERNAME'] and current_app.config['MAIL_PASSWORD']:
                server.login(current_app.config['MAIL_USERNAME'], current_app.config['MAIL_PASSWORD'])
            
            server.send_message(msg)
        
        flash('Código enviado com sucesso!', 'success')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': True})
        return redirect(url_for('main.verify_share', share_id=share_id))
    
    except Exception as e:
        import traceback
        traceback.print_exc()
        flash(f'Erro ao enviar código: {str(e)}', 'error')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'error': str(e)}), 500
        return redirect(url_for('main.verify_share', share_id=share_id))

@main.route('/view-shared-result/<share_id>')
def view_shared_result(share_id):
    """View a shared result after OTP verification. This route is publicly accessible."""
    # Check if share is verified and not expired
    verified_shares = session.get('verified_shares', {})
    if share_id not in verified_shares:
        return redirect(url_for('main.verify_share', share_id=share_id))
    
    expires_at = datetime.fromisoformat(verified_shares[share_id])
    if expires_at < datetime.utcnow():
        # Clear expired verification
        del verified_shares[share_id]
        session['verified_shares'] = verified_shares
        flash('Sessão expirada. Por favor, verifique novamente.', 'error')
        return redirect(url_for('main.verify_share', share_id=share_id))
    
    form_result = FormResult.query.filter_by(share_id=share_id).first()
    
    if not form_result:
        flash('Link inválido ou expirado.', 'error')
        return redirect(url_for('main.login'))
    
    # Get form result data
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(form_result.id)
    
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('main.login'))
    
    # Get patient information
    patient = Patient.query.filter_by(email=result['user_identifier']).first()
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get professional information
    professional = User.query.get(result['professional_id']) if result['professional_id'] else None
    professional_name = professional.full_name if professional else "Não especificado"
    
    # Determine which template to use based on form type
    if result['form_name'] == 'form1':
        from app.forms.form1.questions import QUESTIONS
        from app.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
        
        form_display_name = 'Escala de Estágios de Mudança'
        
        # Process responses with latest scoring algorithm
        form_data = result['form_data']
        latest_result_data = process_responses(form_data)
        
        return render_template(
            'form1/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name=form_display_name,
            questions=QUESTIONS,
            score_data=latest_result_data['scores'],
            form_data=form_data,
            subscale_mapping=QUESTION_MAPPING,
            omit_questions=OMIT_QUESTIONS,
            bar_chart_data=latest_result_data['bar_chart'],
            radar_chart_data=latest_result_data['radar_chart'],
            is_shared_view=True
        )
    elif result['form_name'] == 'form2':
        from app.forms.form2.questions import QUESTIONS
        return render_template(
            'form2/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name='Roda da Saúde',
            questions=QUESTIONS,
            form_data=result['form_data'],
            is_shared_view=True
        )
    elif result['form_name'] == 'form3':
        from app.forms.form3.questions import QUESTIONS
        return render_template(
            'form3/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name='Rastreamento Metabólico',
            questions=QUESTIONS,
            form_data=result['form_data'],
            is_shared_view=True
        )
    elif result['form_name'] == 'form4':
        from app.forms.form4.questions import QUESTIONS
        return render_template(
            'form4/view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name='DASS-21',
            questions=QUESTIONS,
            form_data=result['form_data'],
            is_shared_view=True
        )
    else:
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            professional_name=professional_name,
            form_display_name=result['form_name'].capitalize(),
            form_data=result['form_data'],
            is_shared_view=True
        )

def send_otp_email(email, otp):
    """Send OTP code via email"""
    # First check if email is configured
    if not is_email_configured():
        logging.error("Email is not configured properly. Cannot send OTP email.")
        return False
        
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    import logging
    
    try:
        # Log email configuration for debugging
        logging.info(f"Sending OTP email to {email}")
        logging.info(f"MAIL_SERVER: {Config.MAIL_SERVER}")
        logging.info(f"MAIL_PORT: {Config.MAIL_PORT}")
        logging.info(f"MAIL_USERNAME exists: {bool(Config.MAIL_USERNAME)}")
        logging.info(f"MAIL_DEFAULT_SENDER: {Config.MAIL_DEFAULT_SENDER}")
        
        # Create the email content with properly formatted From header
        from email.utils import formataddr
        msg = MIMEMultipart()
        msg['From'] = formataddr(("360BMH", Config.MAIL_DEFAULT_SENDER))
        msg['To'] = email
        msg['Subject'] = 'Código de Verificação - BMH Forms'
        
        # Email body with HTML for better formatting
        email_body = f"""
        <html>
        <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
            <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
                <h2 style="color: #333333;">Código de Verificação</h2>
                
                <p>Seu código de verificação é:</p>
                
                <div style="background-color: #f8f8f8; padding: 20px; text-align: center; margin: 20px 0; border-radius: 4px;">
                    <span style="font-size: 24px; font-weight: bold; letter-spacing: 2px;">{otp}</span>
                </div>
                
                <p>Este código é válido por 10 minutos.</p>
                
                <p>Se você não solicitou este código, por favor ignore este email.</p>
                
                <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
                
                <p style="font-size: 12px; color: #666;">
                    Este é um email automático, por favor não responda.<br>
                    Atenciosamente,<br>
                    Equipe 360BMH / Casa dos Insights
                </p>
            </div>
        </body>
        </html>
        """
        
        # Add HTML version
        part1 = MIMEText(email_body, 'html')
        msg.attach(part1)
        
        # Connect to the SMTP server
        logging.info(f"Connecting to SMTP server: {Config.MAIL_SERVER}:{Config.MAIL_PORT}")
        server = smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT)
        server.starttls()  # Enable security
        
        # Login with credentials
        logging.info("Attempting SMTP login")
        server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
        
        # Send the email
        logging.info(f"Sending email to {email}")
        server.send_message(msg)
        server.quit()
        
        logging.info(f"OTP email sent successfully to {email}")
        print(f"OTP email sent to {email}")
        return True
    except Exception as e:
        logging.error(f"Error sending OTP email: {str(e)}")
        print(f"Error sending OTP email: {str(e)}")
        return False

@main.route('/admin/settings')
@admin_required
def admin_settings():
    return render_template('admin/settings.html')

@main.route('/admin/data-import')
@admin_required
def admin_data_import():
    # Get import results from session if available, then remove from session
    import_results = session.pop('import_results', None)
    return render_template('admin/data_import.html', import_results=import_results)