from flask import render_template, request, redirect, url_for, flash, session, jsonify, Response, current_app, make_response
from app import db
from app.models import User, CVSMember, Patient, FormResult, ResultEmailLog, OTPCode, EmailVerificationToken, PasswordResetToken, UserResponse
from app.blueprints.admin import bp
from flask_login import current_user
from app.blueprints.admin.decorators import admin_required
from app.blueprints.admin.utils import send_test_email
from app.services.professionals_import_service import (
    run_import as run_professionals_import,
    to_validation_session as professionals_to_validation_session,
    to_import_results_session as professionals_to_import_results_session,
)
from app.services.form_status_service import FormStatusService
from app.services.form_results_import_service import (
    run_import as run_form_results_import,
    to_validation_session as results_to_validation_session,
    to_last_import_session as results_to_last_import_session,
)
from app.services.admin_service import AdminService
import pandas as pd
import io
import json
from datetime import datetime
from app.services.time_service import TimeService
from werkzeug.utils import secure_filename
import tempfile
import os
import uuid
import csv
from io import StringIO
import logging
from app.email_service import send_email

logger = logging.getLogger(__name__)

# Allowed file extensions for CSV/Excel imports (no other extension is valid)
ALLOWED_IMPORT_EXTENSIONS = frozenset({'csv', 'xlsx', 'xls'})


def _allowed_import_extension(filename):
    """Return True only if filename has exactly one of the allowed extensions (case-insensitive)."""
    if not filename or '.' not in filename:
        return False
    ext = filename.rsplit('.', 1)[-1].lower()
    return ext in ALLOWED_IMPORT_EXTENSIONS


# AdminService instance for all admin operations
admin_service = AdminService()

@bp.route('/database-manager', methods=['GET'])
@admin_required
def cvs_database():
    """Database manager route - thin controller that delegates to AdminService"""
    # Get search parameters  
    search_query = request.args.get('search', '', type=str)
    member_type = request.args.get('type', 'all', type=str)
    
    # Validate member_type
    if member_type not in ['all', 'cvs', 'registered']:
        member_type = 'all'
    
    # Use AdminService to get all data
    members_data = admin_service.get_members_data(search_query, member_type)
    cvs_members_count, registered_users_count, total_count = admin_service.get_member_counts()
    patients_by_professional, total_patients_count = admin_service.get_patients_data()
    
    # Get import results from session if available, then remove from session
    import_results = session.pop('import_results', None)
    
    response = make_response(render_template('admin/database_manager.html', 
                           cvs_members=members_data['cvs_members_list'],
                           registered_users=members_data['registered_users'],
                           all_members=members_data['all_members'],
                           total_count=total_count,
                           cvs_members_count=cvs_members_count,
                           registered_users_count=registered_users_count,
                           import_results=import_results,
                           patients_by_professional=patients_by_professional,
                           total_patients_count=total_patients_count,
                           member_type=member_type,
                           search_query=search_query))
    
    # Add cache-busting headers to ensure fresh data
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    
    return response

def _professionals_import_file_ok():
    """Validate request has a valid CSV/Excel file.

    Returns:
        (ok, err): When ok is True, err is None. When ok is False, err is a 2-tuple
        (redirect_response, flash_message) so the caller can flash(err[1]) and return err[0].
    """
    if 'csv_file' not in request.files:
        return False, (redirect(url_for('admin.data_import') + '#profissionais'), 'Nenhum arquivo foi enviado.')
    file = request.files['csv_file']
    if not file or not file.filename:
        return False, (redirect(url_for('admin.data_import') + '#profissionais'), 'Nenhum arquivo foi selecionado.')
    if not _allowed_import_extension(file.filename):
        return False, (redirect(url_for('admin.data_import') + '#profissionais'), 'Por favor, envie um arquivo CSV ou Excel (.csv, .xlsx, .xls). Nenhuma outra extensão é aceita.')
    return True, None


@bp.route('/importar-profissionais/validar', methods=['POST'])
@admin_required
def professionals_import_validar():
    """Validate CSV/Excel for professionals (dry run). Thin: delegate to service, store session, flash, redirect."""
    ok, err = _professionals_import_file_ok()  # err is (redirect, message) when not ok
    if not ok:
        flash(err[1], 'error')
        return err[0]
    file = request.files['csv_file']
    try:
        temp_path = os.path.join(tempfile.gettempdir(), f'professionals_import_{uuid.uuid4().hex[:8]}_{secure_filename(file.filename) or "import.csv"}')
        file.save(temp_path)
        result = run_professionals_import(temp_path, dry_run=True)
        session['professionals_import_temp_path'] = temp_path
        session['professionals_import_file_name'] = file.filename
        session['professionals_import_validation'] = professionals_to_validation_session(result)
        if result.get('error'):
            flash('O arquivo foi validado, mas ocorreram erros. Revise o relatório abaixo.', 'warning')
        else:
            flash('Validação concluída. Revise o relatório e clique em "Confirmar importação" para importar.', 'success')
    except Exception as e:
        logger.exception("Professionals import validation failed")
        flash(str(e), 'error')
    return redirect(url_for('admin.data_import') + '#profissionais')


@bp.route('/importar-profissionais/confirmar', methods=['POST'])
@admin_required
def professionals_import_confirmar():
    """Run professionals import from session temp file. Thin: service + session payload + flash + redirect."""
    temp_path = session.pop('professionals_import_temp_path', None)
    if not temp_path or not os.path.isfile(temp_path):
        flash('Sessão expirada ou arquivo não encontrado. Faça o upload e valide novamente.', 'error')
        return redirect(url_for('admin.data_import') + '#profissionais')
    try:
        result = run_professionals_import(temp_path, dry_run=False)
        try:
            os.remove(temp_path)
        except OSError:
            pass
        session['import_results'] = professionals_to_import_results_session(
            result, TimeService.format_datetime(TimeService.get_current_local(), 'datetime-full')
        )
        admin_service.cache_service.invalidate_member_caches()
        if result.get('error'):
            flash(f'Importação concluída com erros: {result["error"]}', 'warning')
        elif result.get('rows_processed', 0) > 0:
            added = result.get('added', 0)
            skipped = result.get('skipped', 0)
            parts = []
            if added:
                parts.append(f'{added} adicionados')
            if skipped:
                parts.append(f'{skipped} atualizados')
            if parts:
                flash(f'Importação concluída. {", ".join(parts)}.', 'success')
            else:
                flash(f'Importação concluída. {result["rows_processed"]} linha(s) processada(s).', 'success')
        else:
            flash('Nenhum registro foi importado. Revise o relatório.', 'warning')
    except Exception as e:
        logger.exception("Professionals import failed")
        flash(str(e), 'error')
    return redirect(url_for('admin.data_import') + '#profissionais')


@bp.route('/importar-profissionais/baixar-modelo', methods=['GET'])
@admin_required
def download_professionals_template():
    """Generate and download CSV template for professionals import (ID DAV, CPF, Nome do Profissional)."""
    try:
        csv_data = StringIO()
        writer = csv.writer(csv_data, delimiter=';')
        writer.writerow(['ID DAV', 'CPF', 'Nome do Profissional'])
        writer.writerow(['c391fec2-2415-4810-a8ff-4e2a03de6113', '123.456.789-00', 'Nome Sobrenome'])
        response = Response(
            csv_data.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': 'attachment; filename=template_profissionais.csv'}
        )
        return response
    except Exception as e:
        flash(f'Erro ao gerar o template: {str(e)}', 'error')
        return redirect(url_for('admin.data_import') + '#profissionais')


@bp.route('/baixar-modelo', methods=['GET'])
@admin_required
def download_template():
    """Legacy: redirect to professionals template. Use download_professionals_template for importar-profissionais tab."""
    return redirect(url_for('admin.download_professionals_template'))

@bp.route('/excluir-membro/<member_id>', methods=['POST'])
@admin_required
def delete_member(member_id):
    """Delete a member - thin controller that delegates to AdminService"""
    success, message = admin_service.delete_member(member_id)
    
    if success:
        flash(message, 'success')
    else:
        flash(message, 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/excluir-todos-membros', methods=['POST'])
@admin_required
def delete_all_members():
    """Delete all members - thin controller that delegates to AdminService"""
    success, message = admin_service.delete_all_members()
    
    if success:
        flash(message, 'success')
    else:
        flash(message, 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/adicionar-membro', methods=['POST'])
@admin_required
def add_member():
    """Add a new member - thin controller that delegates to AdminService"""
    # Get form data
    member_data = {
        'full_name': request.form.get('full_name'),
        'cpf': request.form.get('cpf'),
        'email': request.form.get('email'),
        'id_dav': request.form.get('id_dav'),
        'is_admin': request.form.get('is_admin') == 'on',
        'is_cvs_member': request.form.get('is_cvs_member') == 'on'
    }
    
    
    success, message = admin_service.add_member(member_data)
    
    if success:
        flash(message, 'success')
    else:
        flash(message, 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/editar-membro', methods=['POST'])
@admin_required
def edit_member():
    """Edit an existing member - thin controller that delegates to AdminService"""
    # Get form data
    member_data = {
        'member_id': request.form.get('member_id'),
        'full_name': request.form.get('full_name'),
        'cpf': request.form.get('cpf'),
        'email': request.form.get('email'),
        'id_dav': request.form.get('id_dav'),
        'is_admin': request.form.get('is_admin') == 'on',
        'is_cvs_member': request.form.get('is_cvs_member') == 'on'
    }
    
    success, message = admin_service.edit_member(member_data)
    
    if success:
        flash(message, 'success')
    else:
        flash(message, 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/importar-resultados/baixar-modelo', methods=['GET'])
@admin_required
def download_results_template():
    """Generate and download CSV template for form results import (semicolon-separated, 141 columns)."""
    try:
        csv_data = StringIO()
        writer = csv.writer(csv_data, delimiter=';')
        # Header: meta (4) + form1 (32) + form2 (18) + form3 (66) + form4 (21) = 141
        header = (
            ['Data/Hora', 'Chave de acesso (e-mail profissional)', 'Nome completo (paciente)', 'E-mail paciente'] +
            [f'Form1_{i+1}' for i in range(32)] +
            [f'Form2_{i+1}' for i in range(18)] +
            [f'Form3_{i+1}' for i in range(66)] +
            [f'Form4_{i+1}' for i in range(21)]
        )
        writer.writerow(header)
        # One sample row: Brazil date, email, name, email, then valid value ranges per form
        sample = (
            ['01/01/2025 12:00:00', 'profissional@exemplo.com', 'Nome do Paciente', 'paciente@exemplo.com'] +
            [str((i % 5) + 1) for i in range(32)] +   # form1: 1-5
            [str((i % 5) + 1) for i in range(18)] +   # form2: 1-5
            [str(i % 5) for i in range(66)] +         # form3: 0-4
            [str(i % 4) for i in range(21)]          # form4: 0-3
        )
        writer.writerow(sample)
        response = Response(
            csv_data.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': 'attachment; filename=template_resultados_formularios.csv'}
        )
        return response
    except Exception as e:
        flash(f'Erro ao gerar o template: {str(e)}', 'error')
        return redirect(url_for('admin.data_import'))


@bp.route('/importar')
@admin_required
def data_import():
    """Show data import page (CVS members + form results import)."""
    import_results = session.pop('import_results', None)
    professionals_import_validation = session.pop('professionals_import_validation', None)
    results_import_validation = session.pop('results_import_validation', None)
    last_results_import = session.pop('last_results_import_run', None)
    response = make_response(render_template(
        'admin/data_import.html',
        import_results=import_results,
        professionals_import_validation=professionals_import_validation,
        results_import_validation=results_import_validation,
        last_results_import=last_results_import,
    ))
    # Prevent back-forward cache so returning with back button does a fresh GET and validation is reset
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


def _results_import_file_to_input(temp_path):
    """Return a fresh StringIO for run_form_results_import (CSV or Excel). Always in-memory to avoid 'I/O operation on closed file'."""
    path_lower = temp_path.lower()
    if path_lower.endswith('.xlsx') or path_lower.endswith('.xls'):
        df = pd.read_excel(temp_path)
        required_cols = 141
        if len(df.columns) > required_cols:
            df = df.iloc[:, :required_cols]
        elif len(df.columns) < required_cols:
            for j in range(len(df.columns), required_cols):
                df[f'_pad{j}'] = ''
        csv_content = df.to_csv(sep=';', index=False, header=True)
        return StringIO(csv_content)
    # CSV: read file into memory and return fresh StringIO (no file handle passed to service)
    with open(temp_path, 'r', encoding='utf-8-sig', newline='') as f:
        content = f.read()
    return StringIO(content)


@bp.route('/importar-resultados/validar', methods=['POST'])
@admin_required
def results_import_validar():
    """Validate CSV or Excel for form results import (dry run). Store file in temp and key in session. Padronizado com Importar dados."""
    if 'results_csv' not in request.files:
        flash('Nenhum arquivo foi enviado.', 'error')
        return redirect(url_for('admin.data_import') + '#resultados')
    file = request.files['results_csv']
    if not file or not file.filename:
        flash('Nenhum arquivo foi selecionado.', 'error')
        return redirect(url_for('admin.data_import') + '#resultados')
    if not _allowed_import_extension(file.filename):
        flash('Por favor, envie um arquivo CSV ou Excel (.csv, .xlsx, .xls). Nenhuma outra extensão é aceita.', 'error')
        return redirect(url_for('admin.data_import') + '#resultados')
    try:
        temp_dir = tempfile.gettempdir()
        safe_name = secure_filename(file.filename) or 'import.csv'
        unique = uuid.uuid4().hex[:8]
        temp_path = os.path.join(temp_dir, f'results_import_{unique}_{safe_name}')
        file.save(temp_path)
        input_arg = _results_import_file_to_input(temp_path)
        result = run_form_results_import(input_arg, dry_run=True)
        session['results_import_temp_path'] = temp_path
        session['results_import_file_name'] = file.filename
        session['results_import_validation'] = results_to_validation_session(result)
        if result['errors']:
            flash('O arquivo foi validado, mas ocorreram erros. Revise o relatório abaixo.', 'warning')
        else:
            flash('Validação concluída. Revise o relatório e clique em "Confirmar importação" para importar.', 'success')
    except Exception as e:
        logger.exception("Results import validation failed")
        flash(f'Erro ao validar o arquivo: {str(e)}', 'error')
    return redirect(url_for('admin.data_import') + '#resultados')


@bp.route('/importar-resultados/confirmar', methods=['POST'])
@admin_required
def results_import_confirmar():
    """Run form results import using temp file stored in session."""
    temp_path = session.pop('results_import_temp_path', None)
    file_name = session.pop('results_import_file_name', None)
    if not temp_path or not os.path.isfile(temp_path):
        flash('Sessão expirada ou arquivo não encontrado. Faça o upload e valide novamente.', 'error')
        return redirect(url_for('admin.data_import') + '#resultados')
    try:
        user_id = current_user.id if current_user.is_authenticated else None
        input_arg = _results_import_file_to_input(temp_path)
        result = run_form_results_import(
            input_arg,
            dry_run=False,
            run_by_user_id=user_id,
            file_name=file_name,
        )
        try:
            os.remove(temp_path)
        except OSError:
            pass
        ts_display = TimeService.format_datetime(TimeService.get_current_local(), 'datetime-full')
        session['last_results_import_run'] = results_to_last_import_session(result, ts_display)
        if result['errors']:
            flash(f'Importação concluída com erros: {result["errors"][0]}', 'warning')
        elif result['forms_imported'] == 0:
            flash(
                'Nenhum formulário novo foi importado. Revise o relatório abaixo (duplicados ou dados inválidos).',
                'warning'
            )
        else:
            flash(
                f'Importação concluída. {result["forms_imported"]} formulários importados, '
                f'{result["rows_skipped"]} linhas ignoradas.',
                'success'
            )
    except Exception as e:
        logger.exception("Results import failed")
        if temp_path and os.path.isfile(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        flash(f'Erro ao importar: {str(e)}', 'error')
    return redirect(url_for('admin.data_import') + '#resultados')


@bp.route('/testar-email', methods=['GET', 'POST'])
@admin_required
def test_email():
    """Admin endpoint to test email configuration"""
    if request.method == 'POST':
        test_email = request.form.get('email')
        if not test_email:
            flash('Por favor, forneça um endereço de e-mail.', 'error')
            return redirect(url_for('admin.test_email'))
        
        # Check if using custom settings
        use_custom = request.form.get('use_custom') == 'true'
        
        # Configuration to use
        custom_settings = None
        if use_custom:
            custom_settings = {
                'MAIL_SERVER': request.form.get('custom_mail_server') or current_app.config['MAIL_SERVER'],
                'MAIL_PORT': int(request.form.get('custom_mail_port') or current_app.config['MAIL_PORT']),
                'MAIL_USE_TLS': request.form.get('custom_mail_use_tls', 'True').lower() == 'true',
                'MAIL_USERNAME': request.form.get('custom_mail_username') or current_app.config['MAIL_USERNAME'],
                'MAIL_PASSWORD': request.form.get('custom_mail_password') or current_app.config['MAIL_PASSWORD'],
                'MAIL_DEFAULT_SENDER': request.form.get('custom_mail_sender') or current_app.config['MAIL_DEFAULT_SENDER']
            }
        
        # Get custom subject if provided
        custom_subject = request.form.get('teste_assunto')
        
        # Send test email using utility function
        success = send_test_email(
            recipient_email=test_email,
            custom_subject=custom_subject,
            custom_settings=custom_settings if use_custom else None
        )
        
        if success:
            if use_custom:
                flash(f'Email de teste enviado com sucesso para {test_email} usando configurações personalizadas!', 'success')
            else:
                flash(f'Email de teste enviado com sucesso para {test_email}!', 'success')
        else:
            flash('Erro ao enviar email de teste. Verifique as configurações e tente novamente.', 'error')
            
        return redirect(url_for('admin.test_email'))
    
    return render_template('admin/test_email.html', config=current_app.config)

@bp.route('/phpmyadmin-auth')
def phpmyadmin_auth():
    """
    Internal auth check for nginx auth_request: return 200 if current user is admin, 403 otherwise.
    Used so /admin/phpmyadmin is only accessible to logged-in admins. No redirects - nginx needs status only.
    """
    if 'user_email' not in session:
        return '', 403
    user = User.query.filter_by(email=session['user_email']).first()
    if not user or not user.is_admin:
        return '', 403
    return '', 200


@bp.route('/configuracoes')
@admin_required
def settings():
    """Admin settings dashboard that provides access to various admin functions."""
    return render_template('admin/settings.html')

@bp.route('/patients-data/<int:professional_id>')
@admin_required
def get_patients_data(professional_id):
    """Get detailed patient data for modal display - thin controller that delegates to AdminService"""
    result = admin_service.get_patients_data_for_professional(professional_id)
    
    if result['success']:
        return jsonify(result)
    else:
        return jsonify(result), 500

@bp.route('/patients-data-table/<int:professional_id>')
@admin_required  
def get_patients_data_table(professional_id):
    """Get patient data as HTML table for lazy loading (optimized for performance)"""
    try:
        # Get pagination parameters
        page = request.args.get('page', 1, type=int)
        per_page = 10  # 10 patients per page
        search_query = request.args.get('search', '', type=str)
        
        # Validate professional exists
        professional = User.query.get_or_404(professional_id)
        
        # Get patients for this professional with validation
        patients = Patient.query.filter_by(professional_id=professional_id).all()
        
        # If no patients exist, return empty result
        if not patients:
            return jsonify({
                'success': True,
                'data': [],
                'pagination': {
                    'current_page': page,
                    'per_page': per_page,
                    'total_patients': 0,
                    'total_pages': 0
                },
                'professional': {
                    'id': professional.id,
                    'name': professional.full_name,
                    'email': professional.email
                }
            })
        
        # Base query for patients with form results using new patient_id relationship
        base_query = db.session.query(
            Patient.id,
            Patient.name,
            Patient.email,
            Patient.last_form_sent,
            FormResult.form_name,
            FormResult.created_at,
            FormResult.submission_status,
            FormResult.form_data
        ).outerjoin(
            FormResult, 
            db.and_(
                FormResult.patient_id == Patient.id,
                FormResult.professional_id == Patient.professional_id
            )
        ).filter(
            Patient.professional_id == professional_id
        )
        
        # Add search filter if provided
        if search_query:
            search_filter = f"%{search_query}%"
            base_query = base_query.filter(
                db.or_(
                    Patient.name.ilike(search_filter),
                    Patient.email.ilike(search_filter)
                )
            )
        
        # Get all data first to process (since we need to group by patient)
        patient_form_data = base_query.order_by(
            Patient.name, 
            FormResult.created_at.desc()
        ).all()
        
        # Process the results to build patient data structure
        patients_dict = {}
        for patient_id, name, email, last_form_sent, form_name, created_at, status, form_data in patient_form_data:
            if patient_id not in patients_dict:
                patients_dict[patient_id] = {
                    'id': patient_id,
                    'name': name,
                    'email': email,
                    'last_form_sent': last_form_sent,
                    'latest_activity': None,
                    'forms': {},
                    'completed_forms': set(),
                    'total_forms': set()
                }
            
            patient = patients_dict[patient_id]
            
            if form_name:  # Only if there are form results
                patient['total_forms'].add(form_name)
                
                # Track latest activity
                if not patient['latest_activity'] or (created_at and created_at > patient['latest_activity']):
                    patient['latest_activity'] = created_at
                
                # Check if form is completed
                try:
                    form_data_dict = json.loads(form_data) if form_data else {}
                except (json.JSONDecodeError, TypeError):
                    form_data_dict = {}
                has_form_data = form_data_dict is not None and len(form_data_dict) > 0
                is_completed = status == 'completed' or has_form_data
                
                if is_completed:
                    patient['completed_forms'].add(form_name)
        
        # Handle patients with no form results
        if not patients_dict:
            # Query patients without form results
            patients_only = Patient.query.filter_by(professional_id=professional_id).order_by(Patient.name).all()
            for patient in patients_only:
                patients_dict[patient.id] = {
                    'id': patient.id,
                    'name': patient.name,
                    'email': patient.email,
                    'last_form_sent': patient.last_form_sent,
                    'latest_activity': None,
                    'forms': {},
                    'completed_forms': set(),
                    'total_forms': set()
                }
        
        # Convert to list and prepare for template
        all_patients = []
        for patient_data in patients_dict.values():
            all_patients.append({
                'id': patient_data['id'],
                'name': patient_data['name'],
                'email': patient_data['email'],
                'last_form_sent': TimeService.format_datetime(patient_data['last_form_sent'], 'datetime') if patient_data['last_form_sent'] else None,
                'latest_activity': TimeService.format_datetime(patient_data['latest_activity'], 'datetime') if patient_data['latest_activity'] else None,
                'forms_completed_count': len(patient_data['completed_forms']),
                'forms_total_count': len(patient_data['total_forms'])
            })
        
        # Sort patients by name
        all_patients.sort(key=lambda x: x['name'].lower())
        
        # Apply pagination
        total_patients = len(all_patients)
        start_idx = (page - 1) * per_page
        end_idx = start_idx + per_page
        patients_page = all_patients[start_idx:end_idx]
        
        # Calculate pagination info
        from math import ceil
        total_pages = ceil(total_patients / per_page) if total_patients > 0 else 1
        has_prev = page > 1
        has_next = page < total_pages
        prev_num = page - 1 if has_prev else None
        next_num = page + 1 if has_next else None
        
        # Return patient data with pagination info
        return jsonify({
            'success': True,
            'patients': patients_page,
            'pagination': {
                'current_page': page,
                'total_pages': total_pages,
                'total_patients': total_patients,
                'has_prev': has_prev,
                'has_next': has_next,
                'prev_num': prev_num,
                'next_num': next_num,
                'per_page': per_page
            },
            'professional': {
                'id': professional_id,
                'name': professional.full_name
            },
            'search_query': search_query
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Erro ao buscar dados dos pacientes: {str(e)}'
        }), 500

@bp.route('/delete-patient/<int:patient_id>', methods=['POST'])
@admin_required
def delete_patient(patient_id):
    """Delete a patient - thin controller that delegates to AdminService"""
    try:
        # Get the patient to validate it exists and get professional_id
        patient = Patient.query.get_or_404(patient_id)
        professional_id = patient.professional_id
        
        # Use AdminService for patient deletion
        success, message = admin_service.delete_patient(patient_id, professional_id)
        
        return jsonify({
            'success': success,
            'message': message
        })
    except Exception as e:
        logger.error(f"Error in delete_patient endpoint: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro interno ao excluir paciente: {str(e)}'
        }), 500

@bp.route('/delete-all-patients/<int:professional_id>', methods=['POST'])
@admin_required
def delete_all_patients_for_professional(professional_id):
    """Delete all patients for a professional - thin controller that delegates to AdminService"""
    try:
        # Use AdminService for bulk patient deletion
        success, count, message = admin_service.delete_patients_for_professional(professional_id)
        
        return jsonify({
            'success': success,
            'count': count,
            'message': message
        })
    except Exception as e:
        logger.error(f"Error in delete_all_patients_for_professional endpoint: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro interno ao excluir pacientes: {str(e)}'
        }), 500 
@bp.route('/scheduler')
@admin_required
def scheduler_monitor():
    """Monitor and manage scheduled tasks."""
    from app.extensions import scheduler, db
    from datetime import datetime, timezone
    from sqlalchemy import text
    
    try:
        # Get all scheduled jobs
        jobs = scheduler.get_jobs()
        
        # Get last_run_time from database for each job
        job_last_runs = {}
        with db.engine.connect() as conn:
            result = conn.execute(text("SELECT id, last_run_time FROM apscheduler_jobs"))
            for row in result:
                # Convert timezone-naive datetime to timezone-aware if it exists
                if row[1]:
                    # Assume UTC if no timezone info
                    last_run = row[1].replace(tzinfo=timezone.utc) if row[1].tzinfo is None else row[1]
                else:
                    last_run = None
                job_last_runs[row[0]] = last_run
        
        # Get job details
        job_details = []
        for job in jobs:
            # Ensure next_run is timezone-aware (UTC) to match 'now' variable
            next_run = job.next_run_time
            if next_run and next_run.tzinfo is None:
                next_run = next_run.replace(tzinfo=timezone.utc)
            
            job_details.append({
                'id': job.id,
                'name': job.id,  # Use job.id instead of func.__name__ to match template expectations
                'trigger': str(job.trigger),
                'next_run': next_run,
                'last_run': job_last_runs.get(job.id),  # Get from database
                'status': 'active' if job.next_run_time else 'paused'
            })
        
        # Get current time for template calculations (timezone-aware)
        from app.services.time_service import TimeService
        now = TimeService.get_current_utc()
        
        return render_template('admin/scheduler.html', jobs=job_details, now=now)
    except Exception as e:
        flash(f'Erro ao acessar o agendador: {str(e)}', 'error')
        return redirect(url_for('admin.settings'))

# Moved timezone API to main app routes

@bp.route('/scheduler/run-job/<job_id>', methods=['POST'])
@admin_required
def run_scheduler_job(job_id):
    """Manually run a specific scheduled job."""
    from app.extensions import scheduler
    from datetime import datetime, timezone
    
    try:
        job = scheduler.get_job(job_id)
        if not job:
            flash(f'Tarefa "{job_id}" não encontrada.', 'error')
            return redirect(url_for('admin.scheduler_monitor'))
        
        # Run the job
        job.func()
        
        # Manually update the last run time since SQLAlchemy job store doesn't track it automatically
        from app.extensions import db
        
        # Update the job's last run time in the database directly
        with db.engine.connect() as conn:
            from sqlalchemy import text
            conn.execute(text(
                "UPDATE apscheduler_jobs SET last_run_time = :last_run_time WHERE id = :job_id"
            ), {
                'last_run_time': TimeService.get_current_utc(),
                'job_id': job_id
            })
            conn.commit()
        
        flash(f'Tarefa "{job_id}" executada com sucesso.', 'success')
        
    except Exception as e:
        flash(f'Erro ao executar tarefa "{job_id}": {str(e)}', 'error')
    
    return redirect(url_for('admin.scheduler_monitor'))


@bp.route('/scheduler/run-all-jobs', methods=['POST'])
@admin_required
def run_all_scheduler_jobs():
    """Run all scheduled jobs once and update their last_run_time."""
    from app.extensions import scheduler, db
    from sqlalchemy import text

    jobs = scheduler.get_jobs()
    if not jobs:
        flash('Nenhuma tarefa agendada encontrada.', 'warning')
        return redirect(url_for('admin.scheduler_monitor'))

    now_utc = TimeService.get_current_utc()
    ran = 0
    failed = []

    for job in jobs:
        try:
            job.func()
            with db.engine.connect() as conn:
                conn.execute(text(
                    "UPDATE apscheduler_jobs SET last_run_time = :last_run_time WHERE id = :job_id"
                ), {'last_run_time': now_utc, 'job_id': job.id})
                conn.commit()
            ran += 1
        except Exception as e:
            failed.append((job.id, str(e)))

    if failed:
        flash(f'Executadas {ran} tarefa(s). Falhas: {", ".join(j + ": " + err for j, err in failed)}', 'error')
    else:
        flash(f'Todas as {ran} tarefas foram executadas com sucesso.', 'success')

    return redirect(url_for('admin.scheduler_monitor'))


@bp.route('/scheduler/expire-forms', methods=['POST'])
@admin_required
def manual_expire_forms():
    """Manually trigger form expiration (uses FORM_LINK_EXPIRATION_HOURS from config, default: 7 days)."""
    try:
        service = FormStatusService()
        success, expired_count, error = service.expire_old_forms()  # Uses config value
        if success:
            flash(f'Expirou manualmente {expired_count} formulário(s).', 'success')
        else:
            flash(f'Erro ao expirar formulários: {error}', 'error')
    except Exception as e:
        flash(f'Erro ao expirar formulários: {str(e)}', 'error')
    
    return redirect(url_for('admin.scheduler_monitor'))

@bp.route('/data-integrity/validate', methods=['GET'])
@admin_required
def validate_data_integrity():
    """Validate data integrity - thin controller that delegates to AdminService"""
    try:
        report = admin_service.get_data_integrity_report()
        
        return jsonify({
            'success': True,
            'report': report
        })
    except Exception as e:
        logger.error(f"Error in validate_data_integrity endpoint: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao validar integridade dos dados: {str(e)}'
        }), 500

@bp.route('/data-integrity/repair', methods=['POST'])
@admin_required
def repair_data_integrity():
    """Repair data inconsistencies - thin controller that delegates to AdminService"""
    try:
        repair_counts = admin_service.repair_data_inconsistencies()
        
        # Invalidate all caches after repair
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        cache_service.clear_all_caches()
        
        total_repaired = sum(repair_counts.values())
        
        return jsonify({
            'success': True,
            'message': f'Reparados {total_repaired} registros inconsistentes',
            'repair_counts': repair_counts
        })
    except Exception as e:
        logger.error(f"Error in repair_data_integrity endpoint: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao reparar inconsistências: {str(e)}'
        }), 500

# ============================================================================
# CACHE MANAGEMENT ROUTES
# ============================================================================

@bp.route('/cache/stats', methods=['GET'])
@admin_required
def get_cache_stats():
    """Get cache statistics - thin controller that delegates to CacheManagementService"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        stats = cache_service.get_cache_stats()
        
        response = jsonify({
            'success': True,
            'stats': stats,
            'timestamp': datetime.now().isoformat()
        })
        
        # Add cache-busting headers
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        
        return response
    except Exception as e:
        logger.error(f"Error getting cache stats: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao obter estatísticas de cache: {str(e)}'
        }), 500

@bp.route('/cache/clear/all', methods=['POST'])
@admin_required
def clear_all_caches():
    """Clear all application caches"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        cache_service.clear_all_caches()
        
        logger.info("Admin cleared all caches")
        
        response = jsonify({
            'success': True,
            'message': 'Todos os caches foram limpos com sucesso',
            'timestamp': datetime.now().isoformat()
        })
        
        # Add cache-busting headers
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        
        return response
    except Exception as e:
        logger.error(f"Error clearing all caches: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar caches: {str(e)}'
        }), 500

# ============================================================================
# NEW PROFESSIONAL CACHE MANAGEMENT ENDPOINTS
# ============================================================================

@bp.route('/cache/clear/url/<path:url_path>', methods=['POST'])
@admin_required
def clear_url_caches(url_path):
    """Clear all caches for a specific URL/page"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        # Ensure URL starts with /
        if not url_path.startswith('/'):
            url_path = '/' + url_path
        
        cache_service.clear_url_caches(url_path)
        
        logger.info(f"Admin cleared URL caches for: {url_path}")
        
        return jsonify({
            'success': True,
            'message': f'Caches da página {url_path} limpos com sucesso'
        })
    except Exception as e:
        logger.error(f"Error clearing URL caches for {url_path}: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar caches da página {url_path}: {str(e)}'
        }), 500

@bp.route('/cache/clear/component/<component>', methods=['POST'])
@admin_required
def clear_component_caches(component):
    """Clear all caches for a specific data component"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        # Get optional professional_id from request
        # Use get_json(silent=True) to handle empty JSON body gracefully
        json_data = request.get_json(silent=True) if request.is_json else None
        professional_id = json_data.get('professional_id') if json_data else None
        
        cache_service.clear_component_caches(component, professional_id)
        
        logger.info(f"Admin cleared component caches for: {component} (professional_id: {professional_id})")
        
        message = f'Caches do componente {component} limpos com sucesso'
        if professional_id:
            message += f' (profissional: {professional_id})'
        
        return jsonify({
            'success': True,
            'message': message
        })
    except Exception as e:
        logger.error(f"Error clearing component caches for {component}: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar caches do componente {component}: {str(e)}'
        }), 500

# ============================================================================
# LEGACY ENDPOINTS (for backward compatibility)
# ============================================================================

@bp.route('/cache/clear/members', methods=['POST'])
@admin_required
def clear_member_caches():
    """Clear all member-related caches (legacy endpoint)"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        cache_service.clear_component_caches('members')
        
        logger.info("Admin cleared member caches (legacy)")
        
        return jsonify({
            'success': True,
            'message': 'Caches de membros limpos com sucesso'
        })
    except Exception as e:
        logger.error(f"Error clearing member caches: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar caches de membros: {str(e)}'
        }), 500

@bp.route('/cache/clear/patients', methods=['POST'])
@admin_required
def clear_patient_caches():
    """Clear all patient-related caches (legacy endpoint)"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        cache_service.clear_component_caches('patients')
        
        logger.info("Admin cleared patient caches (legacy)")
        
        return jsonify({
            'success': True,
            'message': 'Caches de pacientes limpos com sucesso'
        })
    except Exception as e:
        logger.error(f"Error clearing patient caches: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar caches de pacientes: {str(e)}'
        }), 500

@bp.route('/cache/clear/dashboard', methods=['POST'])
@admin_required
def clear_dashboard_caches():
    """Clear all dashboard-related caches (legacy endpoint)"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        cache_service.clear_url_caches('/dashboard')
        
        logger.info("Admin cleared dashboard caches (legacy)")
        
        return jsonify({
            'success': True,
            'message': 'Caches do dashboard limpos com sucesso'
        })
    except Exception as e:
        logger.error(f"Error clearing dashboard caches: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar caches do dashboard: {str(e)}'
        }), 500

@bp.route('/cache/clear/forms', methods=['POST'])
@admin_required
def clear_form_caches():
    """Clear all form-related caches (legacy endpoint)"""
    try:
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        
        # Clear all form URLs
        for form_num in range(1, 5):
            cache_service.clear_url_caches(f'/form{form_num}')
        
        logger.info("Admin cleared form caches (legacy)")
        
        return jsonify({
            'success': True,
            'message': 'Caches de formulários limpos com sucesso'
        })
    except Exception as e:
        logger.error(f"Error clearing form caches: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar caches de formulários: {str(e)}'
        }), 500

@bp.route('/cache/clear/results', methods=['POST'])
@admin_required
def clear_results_cache():
    """Clear results-related caches (legacy endpoint)"""
    try:
        from app.services.cache_management_service import CacheManagementService
        
        cache_service = CacheManagementService()
        cache_service.clear_component_caches('form_results')
        
        logger.info("Admin cleared results caches (legacy)")
        
        return jsonify({
            'success': True,
            'message': 'Cache de resultados limpo com sucesso!'
        })
    except Exception as e:
        logger.error(f"Error clearing results cache: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar cache de resultados: {str(e)}'
        }), 500

@bp.route('/cache/clear/admin', methods=['POST'])
@admin_required
def clear_admin_cache():
    """Clear admin-related caches."""
    try:
        from app.services.cache_management_service import CacheManagementService
        
        cache_service = CacheManagementService()
        cache_service.clear_all_caches()  # For now, clear all - can be made more specific
        
        return jsonify({
            'success': True,
            'message': 'Cache de admin limpo com sucesso!'
        })
    except Exception as e:
        logger.error(f"Error clearing admin cache: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar cache de admin: {str(e)}'
        }), 500

@bp.route('/cache/clear/auth', methods=['POST'])
@admin_required
def clear_auth_cache():
    """Clear authentication-related caches."""
    try:
        from app.services.cache_management_service import CacheManagementService
        
        cache_service = CacheManagementService()
        cache_service.clear_all_caches()  # For now, clear all - can be made more specific
        
        return jsonify({
            'success': True,
            'message': 'Cache de autenticação limpo com sucesso!'
        })
    except Exception as e:
        logger.error(f"Error clearing auth cache: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro ao limpar cache de autenticação: {str(e)}'
        }), 500

@bp.route('/cache/warm', methods=['POST'])
@admin_required
def warm_caches():
    """Cache warming removed - not needed for small app"""
    return jsonify({
        'success': True,
        'message': 'Cache warming removed - not needed for small app'
    })

@bp.route('/cache-manager', methods=['GET'])
@admin_required
def cache_manager():
    """Cache manager page - dedicated page for cache management"""
    return render_template('admin/cache_manager.html')

# ============================================================================
# SECURITY PANEL ROUTES
# ============================================================================

@bp.route('/seguranca', methods=['GET'])
@admin_required
def security_panel():
    """Security panel main page"""
    from app.services.security_management_service import SecurityManagementService
    
    service = SecurityManagementService()
    security_settings = service.get_security_settings()
    blocked_users = service.get_blocked_users(limit=100)
    
    return render_template('admin/security_panel.html',
                         security_settings=security_settings,
                         blocked_users=blocked_users)

@bp.route('/security/update-setting', methods=['POST'])
@admin_required
def update_security_setting():
    """Update a security setting"""
    from app.services.security_management_service import SecurityManagementService
    from app.models import SecuritySettings
    import json
    
    setting_key = request.form.get('setting_key')
    setting_type = request.form.get('setting_type', 'string')
    
    if not setting_key:
        flash('Chave de configuração é obrigatória.', 'error')
        return redirect(url_for('admin.security_panel') + '#settings')
    
    # Get admin user ID
    admin_id = session.get('user_id')
    
    # Handle JSON settings (rate limits, password policy) - need to merge with existing
    if setting_type == 'json':
        # Get existing value
        existing_value = SecuritySettings.get_setting(setting_key, None)
        if existing_value and isinstance(existing_value, dict):
            # Merge with new value
            new_value = existing_value.copy()
        else:
            # Get default from config
            from flask import current_app
            if setting_key.startswith('rate_limit_'):
                attempt_type = setting_key.replace('rate_limit_', '')
                default_configs = current_app.config.get('DEFAULT_RATE_LIMIT_CONFIGS', {})
                new_value = default_configs.get(attempt_type, {}).copy()
            elif setting_key == 'password_policy':
                new_value = current_app.config.get('DEFAULT_PASSWORD_POLICY', {}).copy()
            else:
                new_value = {}
        
        # Update specific field
        if request.form.get('free_attempts_field'):
            new_value['free_attempts'] = int(request.form.get('setting_value', 0))
        elif request.form.get('captcha_threshold_field'):
            new_value['captcha_threshold'] = int(request.form.get('setting_value', 0))
        elif request.form.get('delay_schedule_field'):
            attempt_number = int(request.form.get('attempt_number', 0))
            delay_minutes = int(request.form.get('delay_minutes', 0))
            if 'delay_schedule' not in new_value:
                new_value['delay_schedule'] = {}
            new_value['delay_schedule'][attempt_number] = delay_minutes
        elif request.form.get('min_length_field'):
            new_value['min_length'] = int(request.form.get('setting_value', 8))
        elif request.form.get('max_length_field'):
            new_value['max_length'] = int(request.form.get('setting_value', 128))
        elif request.form.get('requires_uppercase_field'):
            new_value['requires_uppercase'] = request.form.get('setting_value') == 'true'
        elif request.form.get('requires_lowercase_field'):
            new_value['requires_lowercase'] = request.form.get('setting_value') == 'true'
        elif request.form.get('requires_number_field'):
            new_value['requires_number'] = request.form.get('setting_value') == 'true'
        elif request.form.get('requires_special_field'):
            new_value['requires_special'] = request.form.get('setting_value') == 'true'
        
        # Ensure required fields are present for rate limits
        if setting_key.startswith('rate_limit_'):
            if 'session_key' not in new_value:
                attempt_type = setting_key.replace('rate_limit_', '')
                new_value['session_key'] = f'{attempt_type}_attempts'
        
        setting_value = new_value
    elif setting_type == 'bool':
        # Convert string 'true'/'false' to boolean
        setting_value = request.form.get('setting_value') == 'true'
    else:
        setting_value = request.form.get('setting_value')
    
    service = SecurityManagementService()
    success, message = service.update_security_setting(
        setting_key=setting_key,
        value=setting_value,
        setting_type=setting_type,
        admin_id=admin_id
    )
    
    if success:
        flash(message, 'success')
    else:
        flash(message, 'error')
    
    return redirect(url_for('admin.security_panel') + '#settings')

@bp.route('/security/clear-attempts', methods=['POST'])
@admin_required
def clear_security_attempts():
    """Clear security attempts for an email"""
    from app.services.security_management_service import SecurityManagementService
    
    email = request.form.get('email')
    if not email:
        flash('Email é obrigatório.', 'error')
        return redirect(url_for('admin.security_panel') + '#blocked')
    
    service = SecurityManagementService()
    success, message, cleared_count = service.clear_security_attempts(email)
    
    if success:
        flash(message, 'success')
    else:
        flash(message, 'error')
    
    return redirect(url_for('admin.security_panel') + '#blocked')

