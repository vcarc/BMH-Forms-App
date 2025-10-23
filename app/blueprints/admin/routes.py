from flask import render_template, request, redirect, url_for, flash, session, jsonify, Response, current_app
from app import db
from app.models import User, CVSMember, Patient, FormResult, ResultEmailLog, OTPCode, EmailVerificationToken, PasswordResetToken, UserResponse
from app.blueprints.admin import bp
from app.blueprints.admin.decorators import admin_required
from app.blueprints.admin.utils import update_cvs_members
from app.services.form_status_service import FormStatusService
from app.extensions import cache
import pandas as pd
import io
import json
from datetime import datetime
from app.services.time_service import TimeService
from werkzeug.utils import secure_filename
import tempfile
import os
import csv
from io import StringIO
import logging
from app.email_service import send_email
from sqlalchemy import case, func

logger = logging.getLogger(__name__)

# ... existing code ... 

def get_optimized_members_data(search_query=None, member_type='all'):
    """
    Optimized database queries for member data with minimal queries and proper JOINs.
    Returns structured data ready for template rendering.
    """
    
    # Build base query with JOIN to get all user-cvs relationships in one query
    base_query = db.session.query(
        User.id.label('user_id'),
        User.email,
        User.cpf,
        User.full_name,
        User.password_hash,
        User.is_admin,
        User.is_cvs_member,
        CVSMember.id.label('cvs_id'),
        CVSMember.id_dav,
        CVSMember.full_name.label('cvs_full_name')
    ).outerjoin(
        CVSMember, User.cpf == CVSMember.cpf
    )
    
    # Apply search filters
    if search_query:
        search_filter = f"%{search_query}%"
        base_query = base_query.filter(
            db.or_(
                User.full_name.ilike(search_filter),
                User.cpf.ilike(search_filter),
                User.email.ilike(search_filter),
                CVSMember.full_name.ilike(search_filter)
            )
        )
    
    # Execute query once to get all data
    all_data = base_query.order_by(User.full_name).all()
    
    # Also get CVS members without User accounts
    cvs_only_query = db.session.query(
        CVSMember.id.label('cvs_id'),
        CVSMember.id_dav,
        CVSMember.cpf,
        CVSMember.full_name.label('cvs_full_name')
    ).outerjoin(
        User, CVSMember.cpf == User.cpf
    ).filter(User.id.is_(None))  # Only CVS members without user accounts
    
    if search_query:
        search_filter = f"%{search_query}%"
        cvs_only_query = cvs_only_query.filter(
            db.or_(
                CVSMember.full_name.ilike(search_filter),
                CVSMember.cpf.ilike(search_filter)
            )
        )
    
    cvs_only_data = cvs_only_query.order_by(CVSMember.full_name).all()
    
    # Process the data into the required format
    all_members = []
    cvs_members_list = []
    registered_users = []
    
    # Process users with potential CVS membership
    for row in all_data:
        # Determine if user is registered
        is_registered = row.password_hash is not None
        
        # Create member dict
        member_dict = {
            'id': f"user_{row.user_id}" if not row.cvs_id else str(row.cvs_id),
            'id_dav': row.id_dav,
            'cpf': row.cpf,
            'full_name': row.full_name,
            'email': row.email,
            'is_registered': is_registered,
            'is_cvs': bool(row.id_dav),  # Has CVS membership if has id_dav
            'is_admin': row.is_admin
        }
        
        # Add to all appropriate lists (for client-side tabs)
        all_members.append(member_dict)
        if row.cvs_id:
            cvs_members_list.append(member_dict)
        elif not row.cvs_id:
            registered_users.append(member_dict)
    
    # Process CVS-only members (no user account)
    for row in cvs_only_data:
        member_dict = {
            'id': row.cvs_id,
            'id_dav': row.id_dav,
            'cpf': row.cpf,
            'full_name': row.cvs_full_name,
            'email': None,
            'is_registered': False,
            'is_cvs': True,
            'is_admin': False
        }
        
        # Add to all appropriate lists (for client-side tabs)
        all_members.append(member_dict)
        cvs_members_list.append(member_dict)
    
    # Sort all lists by name
    all_members.sort(key=lambda x: x['full_name'].lower())
    cvs_members_list.sort(key=lambda x: x['full_name'].lower())
    registered_users.sort(key=lambda x: x['full_name'].lower())
    
    return {
        'all_members': all_members,
        'cvs_members_list': cvs_members_list,
        'registered_users': registered_users
    }

def get_optimized_patients_data():
    """
    Optimized query for patient data with professional information.
    Returns lightweight summaries for initial page load.
    """
    
    # Single query to get professional summaries with patient counts
    professionals_with_patients = db.session.query(
        User.id,
        User.full_name, 
        User.email,
        func.count(Patient.id).label('patient_count')
    ).join(
        Patient, User.id == Patient.professional_id
    ).group_by(
        User.id, User.full_name, User.email
    ).order_by(User.full_name).all()
    
    # Build lightweight professional summaries
    patients_by_professional = {}
    total_patients_count = 0
    
    for prof_id, prof_name, prof_email, patient_count in professionals_with_patients:
        patients_by_professional[prof_id] = {
            'professional_name': prof_name,
            'professional_email': prof_email,
            'patient_count': patient_count,
            'patients': []  # Empty - will be loaded via AJAX
        }
        total_patients_count += patient_count
    
    return patients_by_professional, total_patients_count

@cache.memoize(timeout=180)  # 3 minutes cache for members data
def get_cached_members_data(search_query, member_type):
    """Cached wrapper for members data"""
    return get_optimized_members_data(search_query, member_type)

@cache.memoize(timeout=60)  # 1 minute cache for patients data
def get_cached_patients_data():
    """Cached wrapper for patients data"""
    return get_optimized_patients_data()

@cache.memoize(timeout=60)
def get_cached_member_counts():
    """Cached member counts"""
    cvs_count = CVSMember.query.count()
    registered_count = User.query.filter(User.is_cvs_member == False).count() 
    total_count = cvs_count + registered_count
    return cvs_count, registered_count, total_count

def invalidate_members_cache():
    """Invalidate all cached member data"""
    # Clear specific cache keys
    cache.delete_memoized(get_cached_member_counts)
    cache.delete_memoized(get_cached_members_data)
    
    # Clear all database manager related cache keys
    cache.delete_many('bmh_cache:get_cached_members_data*')
    cache.delete_many('bmh_cache:get_cached_member_counts*')
    
    current_app.logger.info("Members cache invalidated")

def invalidate_patients_cache():
    """Invalidate cached patient data"""
    cache.delete_memoized(get_cached_patients_data)
    cache.delete_many('bmh_cache:get_cached_patients_data*')
    
    current_app.logger.info("Patients cache invalidated")

@bp.route('/database-manager', methods=['GET'])
@admin_required
def cvs_database():
    # Get search parameters  
    search_query = request.args.get('search', '', type=str)
    member_type = request.args.get('type', 'all', type=str)  # 'all', 'cvs', 'registered'
    
    # Validate member_type
    if member_type not in ['all', 'cvs', 'registered']:
        member_type = 'all'
    
    # Use cached and optimized member data
    members_data = get_cached_members_data(search_query, member_type)
    
    # Get cached member counts
    cvs_members_count, registered_users_count, total_count = get_cached_member_counts()
    
    # Get cached patient data
    patients_by_professional, total_patients_count = get_cached_patients_data()
    
    # Get import results from session if available, then remove from session
    import_results = session.pop('import_results', None)
    
    # Set cache headers for browser caching
    response = current_app.make_response(render_template('admin/database_manager.html', 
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
    
    # Add cache headers for browser caching (1 minute for dynamic content)
    response.headers['Cache-Control'] = 'public, max-age=60'
    response.headers['ETag'] = f'"{hash(str(members_data) + str(patients_by_professional))}"'
    
    return response

@bp.route('/carregar-csv', methods=['POST'])
@admin_required
def upload_csv():
    # Check if a file was uploaded
    if 'csv_file' not in request.files:
        flash('Nenhum arquivo foi enviado.', 'error')
        return redirect(url_for('admin.data_import'))
        
    file = request.files['csv_file']
    
    # Check if the file is empty
    if file.filename == '':
        flash('Nenhum arquivo foi selecionado.', 'error')
        return redirect(url_for('admin.data_import'))
        
    # Check if the file is a supported format
    if not (file.filename.endswith('.csv') or file.filename.endswith('.xlsx') or file.filename.endswith('.xls')):
        flash('Por favor, envie um arquivo CSV ou Excel (.xlsx, .xls).', 'error')
        return redirect(url_for('admin.data_import'))
    
    try:
        # Save the file temporarily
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
            return redirect(url_for('admin.data_import'))
            
        # Store results in session for display
        session['import_results'] = {
            'summary': {
                'added': result.get('added', 0),
                'skipped': result.get('skipped', 0),
                'total': result.get('added', 0) + result.get('skipped', 0)
            },
            'skipped_records': result.get('skipped_records', []),
            'timestamp': TimeService.format_datetime(TimeService.get_current_local(), 'datetime-full')
        }
        
        # Show success message
        if result.get('added', 0) > 0:
            flash(f'{result["added"]} registros foram importados com sucesso.', 'success')
        else:
            flash('Nenhum registro novo foi importado.', 'warning')
            
    except Exception as e:
        flash(f'Erro ao processar o arquivo: {str(e)}', 'error')
        
    return redirect(url_for('admin.data_import'))

@bp.route('/baixar-modelo', methods=['GET'])
@admin_required
def download_template():
    """Generate and download a CSV template file"""
    try:
        # Create a CSV file in memory
        csv_data = StringIO()
        writer = csv.writer(csv_data)
        
        # Write the header row
        writer.writerow(['ID DAV', 'CPF', 'Nome do Profissional'])
        
        # Write a sample row
        writer.writerow(['c391fec2-2415-4810-a8ff-4e2a03de6113', '123.456.789-00', 'Nome Sobrenome'])
        
        # Prepare the response
        response = Response(
            csv_data.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': 'attachment; filename=template_cvs_members.csv'}
        )
        
        return response
    except Exception as e:
        flash(f'Erro ao gerar o template: {str(e)}', 'error')
        return redirect(url_for('admin.data_import'))

@bp.route('/excluir-membro/<member_id>', methods=['POST'])
@admin_required
def delete_member(member_id):
    """Delete a user from the database and all associated data to prevent orphans"""
    try:
        if member_id.startswith('user_'):
            # Extract user ID from the string
            user_id = int(member_id.replace('user_', ''))
            user = User.query.get_or_404(user_id)
            user_name = user.full_name
            
            # Get count of associated data for confirmation message
            patients = Patient.query.filter_by(professional_id=user_id).all()
            patient_count = len(patients)
            
            # Delete all form results associated with this professional
            form_result_count = 0
            for patient in patients:
                results = FormResult.query.filter_by(
                    user_identifier=patient.email,
                    professional_id=str(user_id)
                ).all()
                form_result_count += len(results)
                
                # Delete associated OTP codes and email logs first
                for result in results:
                    if result.share_id:
                        OTPCode.query.filter_by(share_id=result.share_id).delete()
                    ResultEmailLog.query.filter_by(result_id=result.id).delete()
                
                # Delete the form results
                FormResult.query.filter_by(
                    user_identifier=patient.email,
                    professional_id=str(user_id)
                ).delete()
            
            # Delete all patients (will cascade automatically due to foreign key)
            Patient.query.filter_by(professional_id=user_id).delete()
            
            # Delete email verification tokens for this user
            EmailVerificationToken.query.filter_by(user_id=user_id).delete()
            
            # Delete password reset tokens for this user
            PasswordResetToken.query.filter_by(user_id=user_id).delete()
            
            # Delete user responses where this user is the professional
            UserResponse.query.filter_by(professional_id=str(user_id)).delete()
            
            # Delete the user (this should not cause FK errors now)
            db.session.delete(user)
            db.session.commit()
            
            # Invalidate all related caches
            from app.services.cache_management_service import CacheManagementService
            cache_service = CacheManagementService()
            cache_service.invalidate_all_related_caches(professional_id=user_id, user_id=user_id)
            
            if patient_count > 0:
                flash(f'Usuário {user_name} excluído com sucesso. Também foram removidos {patient_count} paciente(s) e {form_result_count} resultado(s) de formulários associados.', 'success')
            else:
                flash(f'Usuário {user_name} excluído com sucesso.', 'success')
        else:
            # Handle CVSMember deletion
            member_id = int(member_id)
            member = CVSMember.query.get_or_404(member_id)
            member_name = member.full_name
            
            # Check if there's an associated User record
            associated_user = User.query.filter_by(cpf=member.cpf).first()
            if associated_user:
                # If there's an associated user, we need to cascade delete their data too
                patients = Patient.query.filter_by(professional_id=associated_user.id).all()
                patient_count = len(patients)
                
                # Delete all form results associated with this professional
                form_result_count = 0
                for patient in patients:
                    results = FormResult.query.filter_by(
                        user_identifier=patient.email,
                        professional_id=str(associated_user.id)
                    ).all()
                    form_result_count += len(results)
                    
                    # Delete associated OTP codes and email logs first
                    for result in results:
                        if result.share_id:
                            OTPCode.query.filter_by(share_id=result.share_id).delete()
                        ResultEmailLog.query.filter_by(result_id=result.id).delete()
                    
                    # Delete the form results
                    FormResult.query.filter_by(
                        user_identifier=patient.email,
                        professional_id=str(associated_user.id)
                    ).delete()
                
                # Delete all patients
                Patient.query.filter_by(professional_id=associated_user.id).delete()
                
                # Delete email verification tokens for this user
                EmailVerificationToken.query.filter_by(user_id=associated_user.id).delete()
                
                # Delete password reset tokens for this user
                PasswordResetToken.query.filter_by(user_id=associated_user.id).delete()
                
                # Delete user responses where this user is the professional
                UserResponse.query.filter_by(professional_id=str(associated_user.id)).delete()
                
                # Delete the associated user
                db.session.delete(associated_user)
                
                # Delete the CVS member
                db.session.delete(member)
                db.session.commit()
                
                # Invalidate all related caches
                from app.services.cache_management_service import CacheManagementService
                cache_service = CacheManagementService()
                cache_service.invalidate_all_related_caches(professional_id=associated_user.id, user_id=associated_user.id)
                
                if patient_count > 0:
                    flash(f'Membro CVS {member_name} e usuário associado excluídos com sucesso. Também foram removidos {patient_count} paciente(s) e {form_result_count} resultado(s) de formulários.', 'success')
                else:
                    flash(f'Membro CVS {member_name} e usuário associado excluídos com sucesso.', 'success')
            else:
                # Just delete the CVS member
                db.session.delete(member)
                db.session.commit()
                flash(f'Membro CVS {member_name} excluído com sucesso.', 'success')
        
        # Invalidate cache after data modification
        invalidate_members_cache()
            
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao excluir membro: {str(e)}', 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/excluir-todos-membros', methods=['POST'])
@admin_required
def delete_all_members():
    """Delete ALL non-admin users from the database and all associated data (preserves admin users for safety)"""
    try:
        # Get all non-admin users and all CVS members for deletion counts
        non_admin_users = User.query.filter_by(is_admin=False).all()
        admin_users = User.query.filter_by(is_admin=True).all()
        
        # Get CPFs of admin users to preserve their CVS records too
        admin_cpfs = [admin.cpf for admin in admin_users if admin.cpf]
        
        # Get CVS members (exclude those belonging to admin users)
        if admin_cpfs:
            cvs_members = CVSMember.query.filter(~CVSMember.cpf.in_(admin_cpfs)).all()
        else:
            cvs_members = CVSMember.query.all()
        
        non_admin_user_count = len(non_admin_users)
        cvs_count = len(cvs_members)
        admin_count = len(admin_users)
        
        # Get all patient data associated with non-admin users
        non_admin_user_ids = [user.id for user in non_admin_users]
        
        # Count associated data that will be deleted
        total_patients = Patient.query.filter(Patient.professional_id.in_(non_admin_user_ids)).count() if non_admin_user_ids else 0
        total_form_results = FormResult.query.filter(FormResult.professional_id.in_([str(uid) for uid in non_admin_user_ids])).count() if non_admin_user_ids else 0
        
        # Delete associated data for non-admin users only
        if non_admin_user_ids:
            # 1. Delete email logs for non-admin users' form results
            form_result_ids = [r.id for r in FormResult.query.filter(FormResult.professional_id.in_([str(uid) for uid in non_admin_user_ids])).all()]
            if form_result_ids:
                ResultEmailLog.query.filter(ResultEmailLog.result_id.in_(form_result_ids)).delete(synchronize_session=False)
            
            # 2. Delete form results for non-admin users
            FormResult.query.filter(FormResult.professional_id.in_([str(uid) for uid in non_admin_user_ids])).delete(synchronize_session=False)
            
            # 3. Delete patients for non-admin users
            Patient.query.filter(Patient.professional_id.in_(non_admin_user_ids)).delete(synchronize_session=False)
            
            # 4. Delete non-admin users
            User.query.filter_by(is_admin=False).delete(synchronize_session=False)
        
        # 5. Delete CVS members (excluding admin-associated ones)
        if admin_cpfs:
            CVSMember.query.filter(~CVSMember.cpf.in_(admin_cpfs)).delete(synchronize_session=False)
        else:
            CVSMember.query.delete()
        
        db.session.commit()
        
        # Invalidate all caches after data modification
        from app.services.cache_management_service import CacheManagementService
        cache_service = CacheManagementService()
        cache_service.clear_all_caches()
        
        # Create comprehensive success message
        message_parts = [f'Todos os usuários não-administradores foram excluídos ({non_admin_user_count + cvs_count} registros)']
        
        if admin_count > 0:
            message_parts.append(f'{admin_count} administrador(es) preservado(s)')
        if total_patients > 0:
            message_parts.append(f'{total_patients} paciente(s) removido(s)')
        if total_form_results > 0:
            message_parts.append(f'{total_form_results} resultado(s) de formulários removido(s)')
            
        if len(message_parts) > 1:
            if admin_count > 0:
                message = message_parts[0] + '. ' + message_parts[1] + '. Também foram removidos: ' + ', '.join(message_parts[2:]) + '.'
            else:
                message = message_parts[0] + '. Também foram removidos: ' + ', '.join(message_parts[1:]) + '.'
        else:
            message = message_parts[0] + '.'
            
        flash(message, 'success')
        
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao excluir usuários: {str(e)}', 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/adicionar-membro', methods=['POST'])
@admin_required
def add_member():
    """Add a new user who can optionally be a CVS member."""
    try:
        # Get form data
        full_name = request.form.get('full_name')
        cpf = request.form.get('cpf')
        email = request.form.get('email')  # Optional field
        id_dav = request.form.get('id_dav')  # Optional field
        is_admin = request.form.get('is_admin') == 'on'  # Checkbox value will be 'on' when checked
        is_cvs_member = request.form.get('is_cvs_member') == 'on'  # Checkbox value will be 'on' when checked
        
        # Validate required fields - only full_name and cpf are mandatory
        if not all([cpf, full_name]):
            flash('Nome completo e CPF são obrigatórios.', 'error')
            return redirect(url_for('admin.cvs_database'))
            
        # Clean and format CPF
        clean_cpf = ''.join(filter(str.isdigit, str(cpf)))
        
        # Basic CPF validation
        if len(clean_cpf) != 11:
            flash('CPF inválido. Deve conter 11 dígitos.', 'error')
            return redirect(url_for('admin.cvs_database'))
            
        # Format CPF
        formatted_cpf = f"{clean_cpf[:3]}.{clean_cpf[3:6]}.{clean_cpf[6:9]}-{clean_cpf[9:]}"
        
        # Check if member with this CPF already exists in either table
        existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
        existing_user = User.query.filter_by(cpf=formatted_cpf).first()
        
        if existing_member or existing_user:
            flash(f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.', 'error')
            return redirect(url_for('admin.cvs_database'))
        
        # If email is provided, check if it already exists
        if email and email.strip():
            existing_email = User.query.filter_by(email=email.strip()).first()
            if existing_email:
                flash('Um usuário com este email já existe.', 'error')
                return redirect(url_for('admin.cvs_database'))
        
        # Handle empty email - set to None instead of empty string
        email_to_save = email.strip() if email and email.strip() else None
        
        # Create new CVS member only if is_cvs_member is True
        if is_cvs_member:
            new_member = CVSMember(
                full_name=full_name,
                cpf=formatted_cpf,
                id_dav=id_dav  # This can be None for CVS members without ID DAV
            )
            db.session.add(new_member)
        
        # Always create a User entry - email is optional for pre-registered users
        new_user = User(
            full_name=full_name,
            cpf=formatted_cpf,
            email=email_to_save,  # Use processed email (None if empty)
            is_cvs_member=is_cvs_member,
            is_admin=is_admin,
            is_preregistered=True,  # Mark as pre-registered so they can create account later
            password_hash=None  # Explicitly set to None to indicate not registered
        )
        
        db.session.add(new_user)
        db.session.commit()
        
        # Invalidate cache after data modification
        invalidate_members_cache()
        
        # Create success message based on user type
        user_type = []
        if is_cvs_member:
            user_type.append("membro CVS")
        if is_admin:
            user_type.append("administrador")
            
        if user_type:
            flash(f'Usuário {full_name} adicionado com sucesso como {" e ".join(user_type)}.', 'success')
        else:
            flash(f'Usuário {full_name} adicionado com sucesso.', 'success')
        
    except Exception as e:
        flash(f'Erro ao adicionar usuário: {str(e)}', 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/editar-membro', methods=['POST'])
@admin_required
def edit_member():
    """Edit an existing CVS member or user"""
    try:
        # Get form data
        member_id = request.form.get('member_id')
        full_name = request.form.get('full_name')
        cpf = request.form.get('cpf')
        email = request.form.get('email')  # Optional field
        id_dav = request.form.get('id_dav')  # Optional field
        is_admin = request.form.get('is_admin') == 'on'  # Checkbox value will be 'on' when checked
        is_cvs_member = request.form.get('is_cvs_member') == 'on'  # Checkbox value will be 'on' when checked
        
        # Validate required fields - only member_id, cpf, and full_name are mandatory
        if not all([member_id, cpf, full_name]):
            flash('ID, nome completo e CPF são obrigatórios.', 'error')
            return redirect(url_for('admin.cvs_database'))
            
        # Clean and format CPF
        clean_cpf = ''.join(filter(str.isdigit, str(cpf)))
        
        # Basic CPF validation
        if len(clean_cpf) != 11:
            flash('CPF inválido. Deve conter 11 dígitos.', 'error')
            return redirect(url_for('admin.cvs_database'))
            
        # Format CPF
        formatted_cpf = f"{clean_cpf[:3]}.{clean_cpf[3:6]}.{clean_cpf[6:9]}-{clean_cpf[9:]}"
        
        # Check if we're editing a User or a CVSMember
        if str(member_id).startswith("user_"):
            # Extract the numeric part
            user_id = int(str(member_id).replace("user_", ""))
            user = db.session.get(User, user_id)
            if not user:
                flash('Usuário não encontrado.', 'error')
                return redirect(url_for('admin.cvs_database'))
            
            # Check if another user with this CPF already exists (if CPF was changed)
            if user.cpf != formatted_cpf:
                existing_user = User.query.filter_by(cpf=formatted_cpf).first()
                existing_cvs = CVSMember.query.filter_by(cpf=formatted_cpf).first()
                if (existing_user and existing_user.id != user_id) or existing_cvs:
                    flash(f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.', 'error')
                    return redirect(url_for('admin.cvs_database'))
            
            # If email is provided and changed, check if it already exists
            if email and email != user.email:
                existing_email = User.query.filter_by(email=email).first()
                if existing_email and existing_email.id != user_id:
                    flash('Um usuário com este email já existe.', 'error')
                    return redirect(url_for('admin.cvs_database'))
            
            # Update user data
            user.full_name = full_name
            user.cpf = formatted_cpf
            user.email = email  # Email is optional for pre-registered users
            user.is_admin = is_admin
            user.is_cvs_member = is_cvs_member
            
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
            
            # Invalidate cache after data modification
            invalidate_members_cache()
            
            flash(f'Usuário {full_name} atualizado com sucesso!', 'success')
            
        else:
            # Regular CVSMember
            member = db.session.get(CVSMember, member_id)
            if not member:
                flash('Usuário não encontrado.', 'error')
                return redirect(url_for('admin.cvs_database'))
            
            # Check if another member with this CPF already exists (if CPF was changed)
            if member.cpf != formatted_cpf:
                existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
                existing_user = User.query.filter_by(cpf=formatted_cpf).first()
                if (existing_member and existing_member.id != int(member_id)) or existing_user:
                    flash(f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.', 'error')
                    return redirect(url_for('admin.cvs_database'))
            
            # Update member data
            member.full_name = full_name
            member.cpf = formatted_cpf
            member.id_dav = id_dav if is_cvs_member else None
            
            # For CVS members, we need to check if they have a User account to update admin status
            user = User.query.filter_by(cpf=formatted_cpf).first()
            if user:
                user.is_admin = is_admin
                user.is_cvs_member = is_cvs_member
                user.email = email  # Email is optional for pre-registered users
            elif email or is_admin:  # If no user exists but email is provided or admin status set, create a new user
                new_user = User(
                    full_name=full_name,
                    cpf=formatted_cpf,
                    email=email,  # Email is optional for pre-registered users
                    is_admin=is_admin,
                    is_cvs_member=is_cvs_member,
                    is_preregistered=True,
                    password_hash=None
                )
                db.session.add(new_user)
            
            # If no longer a CVS member, remove the CVS member entry
            if not is_cvs_member:
                db.session.delete(member)
            
            db.session.commit()
            
            # Invalidate cache after data modification
            invalidate_members_cache()
            
            flash(f'Usuário {full_name} atualizado com sucesso!', 'success')
        
    except Exception as e:
        flash(f'Erro ao atualizar usuário: {str(e)}', 'error')
        
    return redirect(url_for('admin.cvs_database'))

@bp.route('/importar-dados')
@admin_required
def data_import():
    """Show data import page"""
    # Get import results from session if available, then remove from session
    import_results = session.pop('import_results', None)
    return render_template('admin/data_import.html', import_results=import_results)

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
        subject = request.form.get('teste_assunto') or 'BMH - Teste de Email'
        
        # Email body with custom configuration details if used
        config_info = ""
        if use_custom:
            config_info = f" (usando configuração personalizada: {custom_settings['MAIL_SERVER']}:{custom_settings['MAIL_PORT']})"
        
        # Email body - using the original simple format
        html_body = f"""
        <html>
        <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
            <h2>Teste de Email</h2>
            <p>Este é um email de teste enviado em {TimeService.format_datetime(TimeService.get_current_utc(), 'datetime-full')} UTC{config_info}.</p>
            <p>Se você está recebendo este email, a configuração de email está funcionando corretamente.</p>
        </body>
        </html>
        """
        
        success = send_email(
            subject=subject,
            recipients=[test_email],
            html_body=html_body,
            custom_settings=custom_settings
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

@bp.route('/configuracoes')
@admin_required
def settings():
    """Admin settings dashboard that provides access to various admin functions."""
    return render_template('admin/settings.html')

@bp.route('/patients-data/<int:professional_id>')
@admin_required
def get_patients_data(professional_id):
    """Get detailed patient data for modal display"""
    try:
        # Validate professional exists
        professional = User.query.get_or_404(professional_id)
        
        # Get patients for this professional with validation
        patients = Patient.query.filter_by(professional_id=professional_id).order_by(Patient.name).all()
        
        # If no patients exist, return empty result
        if not patients:
            return jsonify({
                'success': True,
                'professional': {
                    'id': professional.id,
                    'name': professional.full_name,
                    'email': professional.email
                },
                'patients': []
            })
        
        # Get form results for each patient using FormStatusService
        patient_data = []
        service = FormStatusService()
        for patient in patients:
            try:
                # Use FormStatusService to get patient forms and progress
                patient_forms = service.get_patient_forms(patient.id)
                progress = service.get_form_progress(patient.id)
                
                # Get FormResult records for this patient
                form_results = FormResult.query.filter_by(
                    patient_id=patient.id,
                    professional_id=professional_id
                ).order_by(FormResult.created_at.desc()).all()
                
                # Format form results for JSON response
                formatted_results = []
                for result in form_results:
                    form_name_display = {
                        'form1': 'Escala de Estágios de Mudança',
                        'form2': 'Roda da Saúde', 
                        'form3': 'Rastreamento Metabólico',
                        'form4': 'DASS-21'
                    }.get(result.form_name, result.form_name)
                    
                    formatted_results.append({
                        'form_name': result.form_name,
                        'form_name_display': form_name_display,
                        'created_at': TimeService.format_datetime(result.created_at, 'datetime'),
                        'submission_status': result.submission_status
                    })
                
                patient_data.append({
                    'id': patient.id,
                    'name': patient.name,
                    'email': patient.email,
                    'last_form_sent': TimeService.format_datetime(patient.last_form_sent, 'datetime') if patient.last_form_sent else None,
                    'progress': progress,
                    'form_results': formatted_results
                })
            except Exception as patient_error:
                logger.error(f"Error processing patient {patient.id}: {str(patient_error)}")
                # Skip this patient and continue with others
                continue
        
        return jsonify({
            'success': True,
            'professional': {
                'id': professional.id,
                'name': professional.full_name,
                'email': professional.email
            },
            'patients': patient_data
        })
        
    except Exception as e:
        logger.error(f"Error in get_patients_data endpoint: {str(e)}")
        return jsonify({
            'success': False,
            'message': f'Erro interno ao buscar dados dos pacientes: {str(e)}'
        }), 500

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
    """Delete a patient and all associated data"""
    try:
        from app.blueprints.admin.services import AdminPatientService
        
        # Get the patient to validate it exists and get professional_id
        patient = Patient.query.get_or_404(patient_id)
        professional_id = patient.professional_id
        
        # Use the admin-specific service for patient deletion
        service = AdminPatientService()
        success, message = service.delete_patient(patient_id, professional_id)
        
        if success:
            return jsonify({
                'success': True, 
                'message': message
            })
        else:
            return jsonify({
                'success': False,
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
    """Delete all patients for a specific professional"""
    try:
        from app.blueprints.admin.services import AdminPatientService
        
        # Use the admin-specific service for bulk patient deletion
        service = AdminPatientService()
        success, patient_count, message = service.delete_patients_for_professional(professional_id)
        
        if success:
            return jsonify({
                'success': True,
                'message': message
            })
        else:
            return jsonify({
                'success': False,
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
                'name': job.func.__name__,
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
        flash(f'Error accessing scheduler: {str(e)}', 'error')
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
            flash(f'Job "{job_id}" not found.', 'error')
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
        
        flash(f'Job "{job_id}" completed successfully.', 'success')
        
    except Exception as e:
        flash(f'Error running job "{job_id}": {str(e)}', 'error')
    
    return redirect(url_for('admin.scheduler_monitor'))

@bp.route('/scheduler/expire-forms', methods=['POST'])
@admin_required
def manual_expire_forms():
    """Manually trigger form expiration."""
    try:
        service = FormStatusService()
        success, expired_count, error = service.expire_old_forms(hours=24)
        if success:
            flash(f'Manually expired {expired_count} forms using FormStatusService.', 'success')
        else:
            flash(f'Error expiring forms: {error}', 'error')
    except Exception as e:
        flash(f'Error expiring forms: {str(e)}', 'error')
    
    return redirect(url_for('admin.scheduler_monitor'))

@bp.route('/data-integrity/validate', methods=['GET'])
@admin_required
def validate_data_integrity():
    """Validate data integrity and return report"""
    try:
        from app.blueprints.admin.services import AdminDataValidationService
        
        service = AdminDataValidationService()
        report = service.get_data_integrity_report()
        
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
    """Repair data inconsistencies"""
    try:
        from app.blueprints.admin.services import AdminDataValidationService
        
        service = AdminDataValidationService()
        repair_counts = service.repair_data_inconsistencies()
        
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
