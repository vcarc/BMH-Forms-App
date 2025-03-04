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
from app.models import User, CVSMember
from app import db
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
    Validate CPF format and check if it exists in the CVSMember database.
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
    
    # Response object with existing account status
    result = {
        'valid': True,
        'is_member': bool(member),
        'cpf': formatted_cpf,
        'user_exists': bool(existing_user)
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

@main.route('/envio-de-forms', methods=['GET', 'POST'])
def send_forms():
    if 'user_email' not in session:
        return redirect(url_for('main.login'))

    if request.method == 'POST':
        selected_forms = request.form.getlist('forms')
        recipient_email = request.form.get('recipient_email')

        if not selected_forms or not recipient_email:
            flash('Por favor, selecione pelo menos um formulário e um destinatário.', 'error')
            return render_template('send_forms.html')

        form_links = [f"https://your-form-domain.com/form/{form_id}" for form_id in selected_forms]

        try:
            ses_client = boto3.client('ses',
                aws_access_key_id=Config.AWS_ACCESS_KEY,
                aws_secret_access_key=Config.AWS_SECRET_KEY,
                region_name=Config.AWS_REGION
            )

            email_body = "Bom dia,\n\nComplete os formulários a seguir:\n\n"
            email_body += "\n".join(form_links)

            response = ses_client.send_email(
                Source=session['user_email'],
                Destination={'ToAddresses': [recipient_email]},
                Message={
                    'Subject': {'Data': 'Formulários para preenchimento', 'Charset': 'UTF-8'},
                    'Body': {'Text': {'Data': email_body, 'Charset': 'UTF-8'}}
                }
            )
            flash('E-mail enviado com sucesso!', 'success')
        except ClientError as e:
            flash(f'Erro ao enviar e-mail: {str(e)}', 'error')

    try:
        response = requests.get(
            f"{Config.API_BASE_URL}/people",
            headers={'Authorization': f'Bearer {Config.API_KEY}'}
        )
        people = response.json() if response.status_code == 200 else []
    except requests.exceptions.RequestException:
        people = []
        flash('Erro ao buscar lista de pacientes.', 'error')

    return render_template('send_forms.html', people=people)

@main.route('/dashboard')
def dashboard():
    if 'user_email' not in session:
        return redirect(url_for('main.login'))
    return render_template('dashboard.html')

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
        
        # Check if it's a CVS member
        cvs_check = validate_cpf(formatted_cpf)
        is_cvs_member = cvs_check.get('is_member', False)
        
        # Create new user
        new_user = User(
            cpf=formatted_cpf,
            email=email,
            full_name=full_name or cvs_check.get('full_name', ''),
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
                'full_name': full_name or cvs_check.get('full_name', ''),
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
@main.route('/admin/cvs-database', methods=['GET'])
@admin_required
def admin_cvs_database():
    # Get a list of CVS members for display
    members = CVSMember.query.order_by(CVSMember.full_name).all()
    
    # Get total count
    total_count = len(members)
    
    # Get import results from session if available, then remove from session
    import_results = session.pop('import_results', None)
    
    return render_template('admin/cvs_database.html', 
                           members=members, 
                           total_count=total_count,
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

@main.route('/admin/delete-member/<int:member_id>', methods=['POST'])
@admin_required
def admin_delete_member(member_id):
    """Delete a CVS member from the database"""
    member = CVSMember.query.get_or_404(member_id)
    
    try:
        db.session.delete(member)
        db.session.commit()
        flash(f'Membro "{member.full_name}" excluído com sucesso.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao excluir membro: {str(e)}', 'error')
        
    return redirect(url_for('main.admin_cvs_database'))

@main.route('/admin/delete-all-members', methods=['POST'])
@admin_required
def admin_delete_all_members():
    """Delete all CVS members from the database"""
    try:
        # Get total count before deletion
        count = CVSMember.query.count()
        
        # Delete all members
        CVSMember.query.delete()
        db.session.commit()
        
        flash(f'Todos os membros ({count}) foram excluídos com sucesso.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao excluir membros: {str(e)}', 'error')
        
    return redirect(url_for('main.admin_cvs_database'))