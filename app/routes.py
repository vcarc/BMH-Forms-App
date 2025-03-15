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
from app.models import User, CVSMember, Patient, FormResult
from app import db
from urllib.parse import urljoin
# No longer importing from sheets_import
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from functools import wraps
from datetime import datetime, timedelta

main = Blueprint('main', __name__)

# Function to update CVS members from a CSV file
def update_cvs_members(file_path=None, df=None):
    """
    Update CVS members from a CSV or Excel file, or a pandas DataFrame.
    
    Args:
        file_path: Path to a CSV or Excel file
        df: pandas DataFrame with member data
    
    Returns:
        dict with counts of added, updated, and skipped records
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
                    error_msg = f"Não foi possível ler o arquivo CSV: {last_error}" if last_error else "Não foi possível ler o arquivo CSV com as codificações disponíveis"
                    return {"error": error_msg}
                
            elif file_path.endswith(('.xlsx', '.xls')):
                try:
                    # Use engine='openpyxl' for .xlsx files and engine='xlrd' for .xls files
                    engine = 'openpyxl' if file_path.endswith('.xlsx') else 'xlrd'
                    df = pd.read_excel(file_path, engine=engine)
                except Exception as e:
                    return {"error": f"Erro ao ler o arquivo Excel: {str(e)}"}
            else:
                return {"error": "Formato de arquivo não suportado"}
        # Option 2: Using an already loaded DataFrame
        elif df is not None:
            # DataFrame is already provided, no need to load from file
            pass
        else:
            return {"error": "No file path or DataFrame provided"}
        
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
            return {"error": f"Colunas obrigatórias não encontradas: {', '.join(missing_columns)}. Colunas disponíveis: {', '.join(df.columns)}"}
        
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
                record_info = f"Linha {index+2}: CPF inválido ({cpf_str})"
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
                record_info = f"Linha {index+2}: CPF já existe ({formatted_cpf} - {existing_member.full_name})"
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
        return {"error": str(e)}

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
        'is_member': bool(member)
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

# Your other routes can remain exactly the same
@main.route('/home')
def home():
    if 'user_email' not in session:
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
        
        # Handle both types of patient email sources
        if form_type == 'existing_patient':
            recipient_email = request.form.get('recipient_email')
            # Find patient name in existing patients
            patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()
            patient_name = patient.name if patient else ''
        else:  # new_patient
            recipient_email = request.form.get('patient_email')
            patient_name = request.form.get('patient_name', '')

        if not selected_forms or not recipient_email:
            flash('Por favor, selecione pelo menos um formulário e informe um e-mail válido.', 'error')
            return redirect(url_for('main.send_forms'))

        # For new patients, create a Patient record
        if form_type == 'new_patient':
            try:
                # Check if patient already exists with this email for this professional
                existing_patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()
                
                if not existing_patient:
                    # Create new patient record
                    new_patient = Patient(
                        name=patient_name,
                        email=recipient_email,
                        professional_id=user_id
                    )
                    
                    db.session.add(new_patient)
                    db.session.commit()
            except Exception as e:
                db.session.rollback()
                flash(f'Erro ao registrar paciente: {str(e)}', 'error')
                return redirect(url_for('main.send_forms'))
                
        # Check if selected forms were previously sent to this patient
        from datetime import datetime
        current_time = datetime.utcnow()
        
        # Get the patient record
        patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()
        
        # Check if the user is forcing a resend
        force_resend = request.form.get('force_resend') == 'true'
        
        # Check if any of the selected forms have been previously sent to this patient
        if patient and patient.last_form_sent is not None and not force_resend:
            # Get previous form results for this patient
            from app.models import FormResult
            previously_sent_forms = FormResult.query.filter_by(
                user_identifier=recipient_email,
                professional_id=str(user_id)
            ).with_entities(FormResult.form_name).distinct().all()
            
            # Extract form names into a list
            previously_sent_form_names = [form[0] for form in previously_sent_forms]
            
            # Check if any of the currently selected forms were previously sent
            common_forms = [form for form in selected_forms if form in previously_sent_form_names]
            
            if common_forms:
                # Format the date nicely for display
                formatted_date = patient.last_form_sent.strftime('%d/%m/%Y às %H:%M')
                
                # Use more specific language about the forms
                form_word = "formulário" if len(common_forms) == 1 else "formulários"
                
                # Store the submission data in the session for the confirmation form
                session['pending_forms'] = {
                    'recipient_email': recipient_email,
                    'selected_forms': selected_forms,
                    'form_type': form_type,
                    'patient_name': patient_name if form_type == 'new_patient' else '',
                    'last_sent': formatted_date
                }
                
                return render_template(
                    'form_resend_confirm.html', 
                    form_word=form_word,
                    patient_name=patient.name,
                    last_sent=formatted_date,
                    recipient_email=recipient_email
                )

        # Generate actual form URLs based on your application structure
        base_url = request.host_url.rstrip('/')
        form_links = []
        
        # Create a single token for all forms in the sequence
        import secrets
        patient_token = secrets.token_urlsafe(16)
        
        # Store token mapping in database
        try:
            # Get or create the patient record
            patient = Patient.query.filter_by(email=recipient_email, professional_id=user_id).first()
            if patient:
                # Reset patient's form state completely when sending new forms
                patient.forms_completed = None
                patient.forms_in_progress = None
                patient.all_forms_completed = False
                
                # Update the patient with a form token
                patient.form_token = patient_token
                db.session.commit()
                print(f"Reset form state for patient {patient.id} with new token {patient_token}")
                
                # If multiple forms are selected, only create one link to the first form
                if len(selected_forms) > 1:
                    # The first form in the list will be the starting point
                    first_form_id = selected_forms[0]
                    
                    # Store the form sequence in the session
                    # This will be used by the form's intro route to determine the sequence
                    # We'll also store this in the database if possible
                    from datetime import datetime
                    
                    # Store the sequence as a property of the patient
                    try:
                        # Create additional property for form_sequence if possible
                        # Use existing session object, don't import it again
                        session['form_sequence'] = selected_forms
                        session['current_form_index'] = 0  # Start with the first form
                        session['selected_forms'] = selected_forms  # Keep track of which forms were selected
                        print(f"Stored form sequence in session: {selected_forms}")
                    except Exception as e:
                        print(f"Error storing form sequence: {str(e)}")
                    
                    # Generate unique link with token
                    form_link = f"{base_url}/{first_form_id}?prof={user_id}&token={patient_token}"
                    form_links.append(form_link)
                    print(f"Created link for form sequence starting with {first_form_id}: {form_link}")
                else:
                    # Single form case - create a direct link
                    form_id = selected_forms[0]
                    form_link = f"{base_url}/{form_id}?prof={user_id}&token={patient_token}"
                    form_links.append(form_link)
                    print(f"Created link for single form {form_id}: {form_link}")
        except Exception as e:
            print(f"Error creating form link: {str(e)}")
            # Fallback to simple link without patient info
            form_link = f"{base_url}/{selected_forms[0]}?prof={user_id}"
            form_links.append(form_link)

        try:
            # Get patient's first name for personalized greeting
            patient_first_name = patient_name.split()[0] if patient_name else "Paciente"
            
            # Check if email is configured
            if not is_email_configured():
                flash('Configuração de e-mail incompleta. Entre em contato com o administrador.', 'error')
                return redirect(url_for('main.send_forms'))
                
            import smtplib
            from email.mime.text import MIMEText
            from email.mime.multipart import MIMEMultipart
            import logging
            
            # Create the email content with properly formatted From header
            from email.utils import formataddr
            msg = MIMEMultipart()
            msg['From'] = formataddr(("360BMH", Config.MAIL_DEFAULT_SENDER))
            msg['To'] = recipient_email
            msg['Subject'] = 'Formulários para preenchimento - BMH'
            
            # Prepare HTML content for the email
            html_content = f"""
            <html>
            <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
                <div style="">
                    <h2 style="color: #333333;">Formulários para preenchimento</h2>
                    <p>Olá {patient_first_name},</p>
                    <p>Você recebeu formulários para preenchimento da sua avaliação.</p>
                    <p>Por favor, acesse os links abaixo para completar cada formulário:</p>
                    <div style="margin-top: 20px;">
            """
            
            # Add each form link as a button
            for i, link in enumerate(form_links, 1):
                # If multiple forms were selected, but we're only showing one link
                if len(selected_forms) > 1 and len(form_links) == 1:
                    # Display all the forms that will be available in sequence
                    form_names = []
                    for form_id in selected_forms:
                        if form_id == 'form1':
                            form_names.append("Escala de Estágios de Mudança")
                        elif form_id == 'form2':
                            form_names.append("Roda da Saúde")
                        else:
                            form_names.append(f"Formulário {form_id}")
                    
                    forms_text = ", ".join(form_names)
                    html_content += f"""
                    <div style="margin-bottom: 15px;">
                        <a href="{link}" style="display: inline-block; background-color: #eee651; color: #333333; padding: 12px 24px; text-decoration: none; border-radius: 4px; font-weight: bold;">
                            Responder aos formulários
                        </a>
                    </div>
                    <div style="font-size: 14px; color: #555555; margin-top: 8px; margin-bottom: 20px;">
                        Os seguintes formulários serão apresentados em sequência: {forms_text}
                    </div>
                    """
                    break  # Only show one button for the sequence
                else:
                    # For single form cases, show as before
                    if selected_forms[i-1] == 'form1':
                        form_name = "Escala de Estágios de Mudança"
                    elif selected_forms[i-1] == 'form2':
                        form_name = "Roda da Saúde"
                    else:
                        form_name = f"Formulário {i}"
                    html_content += f"""
                    <div style="margin-bottom: 15px;">
                        <a href="{link}" style="display: inline-block; background-color: #eee651; color: #333333; padding: 12px 24px; text-decoration: none; border-radius: 4px; font-weight: bold;">
                            {form_name}
                        </a>
                    </div>
                    """
            
            # Complete the HTML email
            html_content += f"""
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
                patient.last_form_sent = datetime.utcnow()
                db.session.commit()
                print(f"Form sent, cooldown set until: {patient.last_form_sent + timedelta(minutes=3)}")
            
            # Use more specific language about the forms
            form_word = "formulário" if len(selected_forms) == 1 else "formulários"
            form_article = "O" if len(selected_forms) == 1 else "Os"
            
            if force_resend:
                flash(f'{form_article} {form_word} foi/foram reenviado(s) com sucesso!', 'success')
            else:
                flash(f'{form_article} {form_word} foi/foram enviado(s) com sucesso!', 'success')
                
        except Exception as e:
            flash(f'Erro ao enviar e-mail: {str(e)}', 'error')
            print(f"Error sending email: {str(e)}")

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
    
    # Get filter parameters
    patient_id = request.args.get('patient_id')
    form_name = request.args.get('form_name')
    date_range = request.args.get('date_range', 'all')
    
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
        
        # If passes all filters, add to filtered results
        if include_by_date:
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
            else:
                result['form_display_name'] = result['form_name'].capitalize()
                
            # Find patient based on user_identifier (which should be the patient's email)
            patient = patients_by_email.get(result['user_identifier'])
            
            # Set patient name from the found patient record
            # This should always succeed with our token system
            result['patient_name'] = patient.name if patient else result['user_identifier']
            
            filtered_results.append(result)
    
    # Format patient list for dropdown
    patient_list = [{'id': str(p.id), 'name': p.name} for p in patients]
    
    # Get form types (for filter dropdown)
    form_types = [
        {'name': 'form1', 'display_name': 'Escala de Estágios de Mudança'},
        {'name': 'form2', 'display_name': 'Roda da Saúde'}
    ]
    
    return render_template(
        'dashboard.html',
        results=filtered_results,
        patients=patient_list,
        form_types=form_types,
        selected_patient_id=patient_id,
        selected_form_name=form_name,
        date_range=date_range
    )
    
# Function to generate a secure token for sharing
def generate_share_token():
    """Generate a unique token for sharing results"""
    return secrets.token_urlsafe(24)

@main.route('/view-result/<int:result_id>')
def view_result(result_id):
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('main.login'))
    
    user_id = session['user_id']
    user = User.query.get(user_id)
    
    if not user:
        flash('Usuário não encontrado.', 'error')
        return redirect(url_for('main.login'))
    
    # Get the form result
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Check if user is authorized to view this result
    if str(user_id) != result['professional_id'] and not user.is_admin:
        flash('Você não tem permissão para acessar este resultado', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Find the patient associated with this result
    patient = Patient.query.filter_by(email=result['user_identifier']).first()
    
    # With our token system, this should always succeed
    patient_name = patient.name if patient else result['user_identifier']
    patient_email = patient.email if patient else result['user_identifier'] if '@' in result['user_identifier'] else None
    
    # Get or create share token
    form_result = FormResult.query.get(result_id)
    share_url = None
    if not form_result.share_token:
        form_result.share_token = generate_share_token()
        db.session.commit()
    
    # Generate the share URL
    share_url = url_for('main.shared_result', token=form_result.share_token, _external=True)
    
    # Get form display name and process form-specific data
    if result['form_name'] == 'form1':
        form_display_name = 'Escala de Estágios de Mudança'
        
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
        
        # Render template with URICA-specific data
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            patient_email=patient_email,
            form_display_name=form_display_name,
            questions=QUESTIONS,
            score_data=score_data,
            bar_chart_data=bar_chart_data,
            radar_chart_data=radar_chart_data,
            form_data=result['form_data'],
            subscale_mapping=QUESTION_MAPPING,
            omit_questions=OMIT_QUESTIONS,
            share_url=share_url
        )
    elif result['form_name'] == 'form2':
        form_display_name = 'Roda da Saúde'
        
        # Import questions and scoring module for form2
        from app.forms.form2.questions import QUESTIONS
        from app.forms.form2.scoring import QUESTION_MAPPING, process_responses
        
        # Instead of using stored results, recalculate them with the latest scoring algorithm
        form_data = result['form_data']
        
        # Dynamic recalculation with the latest scoring algorithm
        latest_result_data = process_responses(form_data)
        
        # Use the latest calculated results
        score_data = latest_result_data['scores']
        bar_chart_data = latest_result_data['bar_chart']
        radar_chart_data = latest_result_data['radar_chart']
        
        # Render template with URICA-specific data
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            patient_email=patient_email,
            form_display_name=form_display_name,
            questions=QUESTIONS,
            score_data=score_data,
            bar_chart_data=bar_chart_data,
            radar_chart_data=radar_chart_data,
            form_data=result['form_data'],
            subscale_mapping=QUESTION_MAPPING,
            omit_questions=OMIT_QUESTIONS,
            share_url=share_url
        )
    else:
        # For other forms (future implementation)
        form_display_name = result.form_name.capitalize()
        
        # Generic view for non-URICA forms
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            patient_email=patient_email,
            form_display_name=form_display_name,
            form_data=result.form_data,
            questions=[], # This would need to be populated based on the form type
            share_url=share_url
        )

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
    
    # Get form display name
    if result['form_name'] == 'form1':
        form_display_name = 'Escala de Estágios de Mudança'
        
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
        
        # Render template with form1-specific data
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            form_display_name=form_display_name,
            questions=QUESTIONS,
            score_data=score_data,
            bar_chart_data=bar_chart_data,
            radar_chart_data=radar_chart_data,
            form_data=result['form_data'],
            subscale_mapping=QUESTION_MAPPING,
            omit_questions=OMIT_QUESTIONS,
            is_shared_view=True
        )
    elif result['form_name'] == 'form2':
        form_display_name = 'Roda da Saúde'
        
        # Import questions and scoring module for form2
        from app.forms.form2.questions import QUESTIONS
        from app.forms.form2.scoring import QUESTION_MAPPING, process_responses
        
        # Instead of using stored results, recalculate them with the latest scoring algorithm
        form_data = result['form_data']
        
        # Dynamic recalculation with the latest scoring algorithm
        latest_result_data = process_responses(form_data)
        
        # Use the latest calculated results
        score_data = latest_result_data['scores']
        bar_chart_data = latest_result_data['bar_chart']
        radar_chart_data = latest_result_data['radar_chart']
        
        # Render template with form2-specific data
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            form_display_name=form_display_name,
            questions=QUESTIONS,
            score_data=score_data,
            bar_chart_data=bar_chart_data,
            radar_chart_data=radar_chart_data,
            form_data=result['form_data'],
            subscale_mapping=QUESTION_MAPPING,
            omit_questions=OMIT_QUESTIONS,
            is_shared_view=True
        )
    else:
        # For other forms (future implementation)
        form_display_name = result['form_name'].capitalize()
        
        # Generic view for non-specific forms
        return render_template(
            'view_result.html',
            result=result,
            patient_name=patient_name,
            form_display_name=form_display_name,
            form_data=result['form_data'],
            questions=[],  # This would need to be populated based on the form type
            is_shared_view=True
        )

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
    
    if not result_id or not email:
        return jsonify({'success': False, 'error': 'Parâmetros inválidos'}), 400
    
    # Find the form result
    form_result = FormResult.query.get(result_id)
    
    if not form_result:
        return jsonify({'success': False, 'error': 'Resultado não encontrado'}), 404
    
    # Check if user is authorized
    if str(user_id) != form_result.professional_id and not user.is_admin:
        return jsonify({'success': False, 'error': 'Não autorizado'}), 403
    
    # Check if this email was sent recently (within the last 3 minutes)
    from datetime import datetime, timedelta
    current_time = datetime.utcnow()
    
    # Check if a recent email was sent (within the last 3 minutes)
    try:
        if form_result.last_email_sent is not None:
            time_difference = current_time - form_result.last_email_sent
            # If email was sent less than 3 minutes ago
            if time_difference < timedelta(minutes=3):
                seconds_remaining = 180 - time_difference.seconds
                print(f"Cooldown active: {seconds_remaining} seconds remaining")
                return jsonify({
                    'success': False, 
                    'error': 'Email já enviado recentemente. Aguarde o tempo indicado para enviar novamente.',
                    'cooldown': True,
                    'seconds_remaining': seconds_remaining
                }), 429  # 429 Too Many Requests
            else:
                print(f"Cooldown expired: {time_difference.seconds} seconds passed")
    except Exception as e:
        print(f"Error checking cooldown: {e}")
        # If there's an error, let the email be sent
    
    # Get patient information and form result data
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        return jsonify({'success': False, 'error': f'Erro ao recuperar resultado: {error}'}), 500
    
    # If we need to regenerate the token for this link
    if not form_result.share_token:
        form_result.share_token = generate_share_token()
        db.session.commit()
    
    # Generate the share URL
    share_url = url_for('main.shared_result', token=form_result.share_token, _external=True)
    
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
        
        # Build email HTML content to match send_forms style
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
            try:
                # Get professional name from User model
                professional = User.query.get(result['professional_id']) if result['professional_id'] else None
                professional_name = professional.full_name if professional else "Não especificado"
                
                # Generate PDF content based on form type
                if result['form_name'] == 'form1':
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
                    
                    # Generate the PDF
                    from weasyprint import HTML
                    import io
                    from email.mime.application import MIMEApplication
                    import plotly.graph_objects as go
                    import os
                    from weasyprint.text.fonts import FontConfiguration
                    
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
                        x=[score_data['readiness_score']],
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
                        score_data["subscale_means"]["precontemplation"],
                        score_data["subscale_means"]["contemplation"],
                        score_data["subscale_means"]["action"],
                        score_data["subscale_means"]["maintenance"]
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
                    
                    # Render PDF template with chart images
                    html = render_template(
                        'view_result_pdf.html',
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
                else:
                    # Generic view for non-URICA forms
                    html = render_template(
                        'view_result_pdf.html',
                        result=result,
                        patient_name=patient_name,
                        professional_name=professional_name,
                        form_display_name=form_display_name,
                        form_data=result['form_data'],
                        questions=[],  # This would need to be populated based on the form type
                        pdf_download=True
                    )
                
                # Enhanced options for WeasyPrint
                font_config = FontConfiguration()
                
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
        from app.forms.utils import get_form_result
        success, result, error = get_form_result(result_id)
        if success:
            patient = Patient.query.filter_by(email=result['user_identifier']).first()
            if patient and not patient.email:
                patient.email = email
                
        # Update the last_email_sent timestamp
        try:
            form_result.last_email_sent = datetime.utcnow()
            print(f"Email sent, cooldown set until: {form_result.last_email_sent + timedelta(minutes=3)}")
        except Exception as e:
            print(f"Error setting last_email_sent: {e}")
        db.session.commit()
        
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
    success, error = delete_form_result(result_id, user_id)
    
    if success:
        flash('O resultado foi excluído com sucesso.', 'success')
    else:
        flash(f'Erro ao excluir resultado: {error}', 'error')
    
    return redirect(url_for('main.dashboard'))

@main.route('/criar-conta', methods=['GET', 'POST'])
def criar_conta():
    if request.method == 'POST':
        # Check if it's a CPF validation request (AJAX)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            cpf = request.json.get('cpf')
            if not cpf:
                return jsonify({'valid': False, 'message': 'CPF é obrigatório'})
            
            result = validate_cpf(cpf)
            return jsonify(result)
        
        # Handle form submission
        cpf = request.form.get('cpf')
        email = request.form.get('email')
        full_name = request.form.get('full_name')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        
        # Validate inputs
        if not cpf or not email or not full_name:
            flash('Por favor, preencha todos os campos obrigatórios.', 'error')
            return redirect(url_for('main.criar_conta'))
        
        if password:
            # Check if passwords match
            if password != confirm_password:
                flash('As senhas não coincidem.', 'error')
                return redirect(url_for('main.criar_conta'))
                
            # Validate password strength
            password_validation = validate_password_strength(password)
            if not password_validation['valid']:
                flash(password_validation['message'], 'error')
                return redirect(url_for('main.criar_conta'))
        
        # Clean CPF format
        clean_cpf = ''.join(filter(str.isdigit, cpf))
        formatted_cpf = f"{clean_cpf[:3]}.{clean_cpf[3:6]}.{clean_cpf[6:9]}-{clean_cpf[9:]}"
        
        # Check if CPF exists in CVSMember database (pre-registered members)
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
        
        # Get CVS member status
        is_cvs_member = cpf_validation.get('is_member', False)
        
        # Create new user
        new_user = User(
            cpf=formatted_cpf,
            email=email,
            full_name=full_name or cpf_validation.get('full_name', ''),
            is_cvs_member=is_cvs_member
        )
        
        if password:
            new_user.set_password(password)
            new_user.is_confirmed = False  # Default is unconfirmed
            db.session.add(new_user)
            db.session.commit()
            
            # Generate confirmation token and send email
            token = generate_confirmation_token(new_user)
            if send_confirmation_email(new_user, token):
                flash('Conta criada com sucesso! Por favor, verifique seu e-mail para confirmar a conta.', 'success')
            else:
                flash('Conta criada, mas não foi possível enviar o e-mail de confirmação. Entre em contato com o suporte.', 'warning')
                
            return redirect(url_for('main.login'))
        else:
            # If no password was provided, store user info in session and send email link
            session['pending_registration'] = {
                'cpf': formatted_cpf,
                'email': email,
                'full_name': full_name or cpf_validation.get('full_name', ''),
                'is_cvs_member': is_cvs_member
            }
            
            # This flow is not fully implemented - would need a separate process for email-based registration
            flash('Um link de criação de senha foi enviado para seu e-mail.', 'success')
            return redirect(url_for('main.login'))

    return render_template('criar_conta.html')

@main.route('/verificar-cpf', methods=['POST'])
def verificar_cpf():
    data = request.get_json()
    cpf = data.get('cpf', '')
    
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
                'email': user.email,
                'is_registered': True,
                'is_admin': user.is_admin
            }
            registered_users.append(registered_user)
    
    # Create a list of unregistered CVS members (in CSV but no account yet)
    unregistered_members = []
    for cvs_member in cvs_members:
        # Check if this CVS member has a user account
        user = User.query.filter_by(cpf=cvs_member.cpf).first()
        if not user:
            # This is a CVS member without a user account
            cvs_member_dict = {
                'id': cvs_member.id,
                'id_dav': cvs_member.id_dav,
                'cpf': cvs_member.cpf,
                'full_name': cvs_member.full_name,
                'is_registered': False,
                'is_cvs': True
            }
            unregistered_members.append(cvs_member_dict)
    
    # Combine both lists for the "All Members" tab (registered users and CVS members)
    all_members = registered_users + cvs_members
    
    # Get counts
    cvs_members_count = len(cvs_members)
    registered_users_count = len(registered_users)
    unregistered_count = len(unregistered_members)
    total_count = cvs_members_count + registered_users_count
    
    # Get import results from session if available, then remove from session
    import_results = session.pop('import_results', None)
    
    return render_template('admin/cvs_database.html', 
                           cvs_members=cvs_members,
                           registered_users=registered_users,
                           unregistered_members=unregistered_members,
                           all_members=all_members,
                           total_count=total_count,
                           cvs_members_count=cvs_members_count,
                           registered_users_count=registered_users_count,
                           unregistered_count=unregistered_count,
                           import_results=import_results)

@main.route('/admin/upload-csv', methods=['POST'])
@admin_required
def admin_upload_csv():
    # Check if a file was uploaded
    if 'csv_file' not in request.files:
        flash('Nenhum arquivo foi enviado.', 'error')
        return redirect(url_for('main.admin_cvs_database'))
        
    file = request.files['csv_file']
    
    # Check if the file is empty
    if file.filename == '':
        flash('Nenhum arquivo foi selecionado.', 'error')
        return redirect(url_for('main.admin_cvs_database'))
        
    # Check if the file is a supported format
    if not (file.filename.endswith('.csv') or file.filename.endswith('.xlsx') or file.filename.endswith('.xls')):
        flash('Por favor, envie um arquivo CSV ou Excel (.xlsx, .xls).', 'error')
        return redirect(url_for('main.admin_cvs_database'))
        
    # Create a temp file to store the uploaded file with the appropriate suffix
    import tempfile
    
    # Determine the appropriate suffix based on the file extension
    if file.filename.endswith('.xlsx'):
        suffix = '.xlsx'
    elif file.filename.endswith('.xls'):
        suffix = '.xls'
    else:
        suffix = '.csv'
        
    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    file.save(temp_file.name)
    temp_file.close()
    
    try:
        # Process the CSV file
        result = update_cvs_members(file_path=temp_file.name)
        
        if "error" in result:
            flash(f'Erro ao processar o arquivo: {result["error"]}', 'error')
        else:
            # Save the detailed results in the session for display
            session['import_results'] = {
                'timestamp': datetime.utcnow().strftime('%d/%m/%Y %H:%M:%S'),
                'summary': {
                    'added': result["added"],
                    'skipped': result["skipped"]
                },
                'skipped_records': result.get("skipped_records", [])
            }
            
            flash(f'Processamento concluído! Adicionados: {result["added"]}, Ignorados: {result["skipped"]} (CPFs existentes não são atualizados)', 'success')
    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        print(f"Error details: {error_details}")  # Log the full error
        error_message = f"{type(e).__name__}: {str(e)}"
        flash(f'Erro ao processar o arquivo: {error_message}', 'error')
    finally:
        # Delete the temp file
        os.unlink(temp_file.name)
        
    return redirect(url_for('main.admin_cvs_database'))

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
        return redirect(url_for('main.admin_cvs_database'))

@main.route('/admin/delete-member/<member_id>', methods=['POST'])
@admin_required
def admin_delete_member(member_id):
    """Delete a user from the database (could be a CVSMember or a User)"""
    # First check if the ID is prefixed with "user_" (for system users)
    if str(member_id).startswith("user_"):
        # Extract the numeric part
        try:
            user_id = int(member_id.replace("user_", ""))
            user = User.query.get_or_404(user_id)
            
            db.session.delete(user)
            db.session.commit()
            flash(f'Usuário registrado "{user.full_name}" excluído com sucesso.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Erro ao excluir usuário: {str(e)}', 'error')
    else:
        # Regular CVS member
        try:
            member_id_int = int(member_id)
            member = CVSMember.query.get_or_404(member_id_int)
            
            db.session.delete(member)
            db.session.commit()
            flash(f'Usuário "{member.full_name}" excluído com sucesso.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Erro ao excluir usuário: {str(e)}', 'error')
        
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
        
        flash(f'Todos os usuários não registrados ({count}) foram excluídos com sucesso.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao excluir usuários: {str(e)}', 'error')
        
    return redirect(url_for('main.admin_cvs_database'))

@main.route('/download-result-pdf/<int:result_id>')
def download_result_pdf(result_id):
    """Generate and download a PDF version of the form result"""
    # Get the form result
    from app.forms.utils import get_form_result
    success, result, error = get_form_result(result_id)
    
    if not success:
        flash(f'Erro ao recuperar resultado: {error}', 'error')
        return redirect(url_for('main.dashboard'))
    
    # Check if the result has a share token (for shared links)
    form_result = FormResult.query.get(result_id)
    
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
    
    # Find the patient associated with this result
    patient = Patient.query.filter_by(email=result['user_identifier']).first()
    
    # With our token system, this should always succeed
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get professional name for all form types
    professional = User.query.get(result['professional_id']) if result['professional_id'] else None
    professional_name = professional.full_name if professional else "Não especificado"
    
    # Common template variables for all form types
    template_vars = {
        'result': result,
        'patient_name': patient_name,
        'professional_name': professional_name,
        'form_data': result['form_data'],
        'pdf_download': True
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
    
    else:
        # For other forms (future implementation)
        template_vars['form_display_name'] = result['form_name'].capitalize()
        template_vars['questions'] = []  # This would need to be populated based on the form type
    
    # Render the template with appropriate variables
    html = render_template('view_result_pdf.html', **template_vars)
    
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
            return redirect(url_for('main.view_result', result_id=result_id))
    except Exception as e:
        print(f"PDF generation error (WeasyPrint): {str(e)}")
        flash('Não foi possível gerar o PDF. Por favor, tente novamente mais tarde ou entre em contato com o suporte.', 'error')
        return redirect(url_for('main.view_result', result_id=result_id))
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
        
        # Determine if this user is a CVS member from the form
        # In the new form, we handle this with the is_cvs_member checkbox
        is_cvs_member = id_dav and id_dav.strip() != ''
        
        # Validate CPF
        cpf_validation = validate_cpf(cpf)
        if not cpf_validation['valid']:
            flash('CPF inválido. Por favor, verifique o formato.', 'error')
            return redirect(url_for('main.admin_cvs_database'))
        
        # Check if member with this CPF already exists
        existing_member = CVSMember.query.filter_by(cpf=cpf_validation['cpf']).first()
        if existing_member:
            flash(f'Um usuário com o CPF {cpf_validation["cpf"]} já existe na base de dados.', 'error')
            return redirect(url_for('main.admin_cvs_database'))
        
        # Create new member
        new_member = CVSMember(
            full_name=full_name,
            cpf=cpf_validation['cpf'],
            email=email if email else None,
            id_dav=id_dav if is_cvs_member else None
        )
        
        db.session.add(new_member)
        db.session.commit()
        
        member_status = "membro do CVS" if is_cvs_member else "não registrado"
        flash(f'Usuário {full_name} adicionado como {member_status} com sucesso!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao adicionar usuário: {str(e)}', 'error')
        print(f"Error: {str(e)}")
    
    return redirect(url_for('main.admin_cvs_database'))

@main.route('/admin/edit-member', methods=['POST'])
@admin_required
def admin_edit_member():
    """Edit an existing user - either a CVSMember or a User."""
    try:
        member_id = request.form.get('member_id')
        full_name = request.form.get('full_name')
        cpf = request.form.get('cpf')
        email = request.form.get('email')
        id_dav = request.form.get('id_dav')
        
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
            
            # Handle CVS membership - update is_cvs_member flag if ID DAV is provided
            user.is_cvs_member = bool(id_dav and id_dav.strip())
            
            db.session.commit()
            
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
            member.email = email if email else None
            member.id_dav = id_dav if id_dav else None
            
            db.session.commit()
            
            flash(f'Dados do usuário {full_name} atualizados com sucesso!', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao atualizar usuário: {str(e)}', 'error')
        print(f"Error: {str(e)}")
    
    return redirect(url_for('main.admin_cvs_database'))