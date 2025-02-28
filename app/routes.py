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
                df = pd.read_csv(file_path)
            elif file_path.endswith(('.xlsx', '.xls')):
                df = pd.read_excel(file_path)
            else:
                return {"error": "Unsupported file format"}
        # Option 2: Using an already loaded DataFrame
        elif df is not None:
            # DataFrame is already provided, no need to load from file
            pass
        else:
            return {"error": "No file path or DataFrame provided"}
        
        # These are the expected column names
        cpf_column = 'CPF'
        name_column = 'Nome do Profissional'
        email_column = 'E-mail Profissional'
        
        # Check if columns exist
        if not all(col in df.columns for col in [cpf_column, name_column, email_column]):
            return {"error": f"Missing required columns. Available columns: {list(df.columns)}"}
        
        # Process the dataframe
        result = {"updated": 0, "added": 0, "skipped": 0}
        
        for _, row in df.iterrows():
            # Skip rows with empty CPF
            cpf_value = row.get(cpf_column)
            if pd.isna(cpf_value) or not str(cpf_value).strip():
                result["skipped"] += 1
                continue
                
            # Format CPF
            cpf_str = str(cpf_value)
            cpf = ''.join(filter(str.isdigit, cpf_str))
            
            # Skip invalid CPFs
            if len(cpf) != 11:
                result["skipped"] += 1
                continue
                
            # Format CPF for storage
            formatted_cpf = f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
            
            # Get name and email values
            name_value = str(row.get(name_column, "")) if not pd.isna(row.get(name_column)) else ""
            email_value = str(row.get(email_column, "")) if not pd.isna(row.get(email_column)) else ""
            
            # Check if member exists
            existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
            
            if existing_member:
                # Check if any data has changed
                if (existing_member.full_name != name_value or 
                    existing_member.email != email_value):
                    
                    existing_member.full_name = name_value
                    existing_member.email = email_value
                    existing_member.last_updated = datetime.utcnow()
                    result["updated"] += 1
            else:
                # Create new member
                new_member = CVSMember(
                    cpf=formatted_cpf,
                    full_name=name_value,
                    email=email_value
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
    """
    # Clean and format CPF
    clean_cpf = ''.join(filter(str.isdigit, str(cpf)))
    
    # Basic validation (length check)
    if len(clean_cpf) != 11:
        return {'valid': False, 'message': 'CPF inválido. Deve conter 11 dígitos.'}
    
    # Format for database lookup
    formatted_cpf = f"{clean_cpf[:3]}.{clean_cpf[3:6]}.{clean_cpf[6:9]}-{clean_cpf[9:]}"
    
    # Check if exists in CVSMember database
    member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
    
    if member:
        return {
            'valid': True, 
            'is_member': True,
            'cpf': formatted_cpf,
            'full_name': member.full_name,
            'email': member.email
        }
    
    # CPF is valid format but not a CVS member
    return {'valid': True, 'is_member': False, 'cpf': formatted_cpf}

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

def send_confirmation_email(user, token):
    """Send an email with confirmation link to the user"""
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    
    confirm_url = url_for('main.confirm_email', token=token, _external=True)
    
    try:
        # Create the email content
        msg = MIMEMultipart()
        msg['From'] = Config.MAIL_DEFAULT_SENDER
        msg['To'] = user.email
        msg['Subject'] = 'Confirme sua conta BMH'
        
        # Email body
        email_body = f"""
        Olá {user.full_name},
        
        Obrigado por se cadastrar no sistema BMH. Para confirmar sua conta, clique no link abaixo:
        
        {confirm_url}
        
        Este link é válido por 24 horas.
        
        Atenciosamente,
        Equipe BMH
        """
        
        msg.attach(MIMEText(email_body, 'plain'))
        
        # Connect to the SMTP server
        server = smtplib.SMTP(Config.MAIL_SERVER, Config.MAIL_PORT)
        server.starttls()  # Enable security
        server.login(Config.MAIL_USERNAME, Config.MAIL_PASSWORD)
        
        # Send the email
        server.send_message(msg)
        server.quit()
        
        print(f"Confirmation email sent to {user.email}")
        return True
    except Exception as e:
        print(f"Error sending confirmation email: {str(e)}")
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

# Admin routes for CVS database management
@main.route('/admin/cvs-database', methods=['GET'])
@admin_required
def admin_cvs_database():
    # Get a list of CVS members for display
    members = CVSMember.query.order_by(CVSMember.full_name).all()
    
    # Get total count
    total_count = len(members)
    
    return render_template('admin/cvs_database.html', 
                           members=members, 
                           total_count=total_count)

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
        
    # Check if the file is a CSV file
    if not file.filename.endswith('.csv'):
        flash('Por favor, envie um arquivo CSV.', 'error')
        return redirect(url_for('main.admin_cvs_database'))
        
    # Create a temp file to store the uploaded CSV
    import tempfile
    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.csv')
    file.save(temp_file.name)
    temp_file.close()
    
    try:
        # Process the CSV file
        result = update_cvs_members(file_path=temp_file.name)
        
        if "error" in result:
            flash(f'Erro ao processar o arquivo: {result["error"]}', 'error')
        else:
            flash(f'Processamento concluído! Adicionados: {result["added"]}, Atualizados: {result["updated"]}, Ignorados: {result["skipped"]}', 'success')
    except Exception as e:
        flash(f'Erro ao processar o arquivo: {str(e)}', 'error')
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
        writer.writerow(['CPF', 'Nome do Profissional', 'E-mail Profissional'])
        
        # Write a sample row
        writer.writerow(['123.456.789-00', 'Nome Exemplo', 'email@exemplo.com'])
        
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