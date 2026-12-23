"""
Admin Service - Business logic for admin operations.
Single responsibility: Handle all admin-specific business logic and operations.

This service consolidates all admin functionality into a single, well-organized module
following the existing service architecture pattern.
"""

import logging
import re
from app.logging_config import describe_error
from sqlalchemy.exc import IntegrityError
import json
from typing import Dict, List, Tuple, Optional
from datetime import datetime
from app.extensions import db, cache
from app.models import (
    User, CVSMember, Patient, FormResult, UserResponse, 
    OTPCode, ResultEmailLog, EmailVerificationToken, PasswordResetToken
)
from app.services.cache_management_service import CacheManagementService
from app.services.time_service import TimeService
from app.services.form_status_service import FormStatusService

logger = logging.getLogger(__name__)

# The unique constraint on cpf as MySQL (and SQLite, in tests) names it.
DUPLICATE_CPF = re.compile(r"for key '(\w+\.)?cpf'$|^UNIQUE constraint failed: (user|cvs_member)\.cpf$")


class AdminService:
    """
    Admin service for all admin operations.
    
    This service handles:
    - Member management (CRUD operations)
    - Patient management (viewing, deletion)
    - Data validation and integrity
    - Cache management for admin operations
    """
    
    def __init__(self):
        self.cache_service = CacheManagementService()
        self.time_service = TimeService()
        self.form_status_service = FormStatusService()
    
    def _invalidate_members_cache(self) -> None:
        """Invalidate member list/count caches (used by tests and internal callers)."""
        self.cache_service.invalidate_member_caches()
    
    def _invalidate_patients_cache(self) -> None:
        """Invalidate patient-related caches (used by tests and internal callers)."""
        self.cache_service.clear_component_caches('patients')
    
    # ============================================================================
    # MEMBER MANAGEMENT
    # ============================================================================
    
    def get_members_data(self, search_query: Optional[str] = None, member_type: str = 'all') -> Dict:
        """
        Get optimized member data with search and filtering.
        
        Cache Strategy:
        - Cache member lists for 3 minutes
        - Direct key deletion on member changes
        
        Args:
            search_query: Optional search term to filter members
            member_type: Type of members to retrieve ('all', 'cvs', 'registered')
            
        Returns:
            Dictionary with structured member data
        """
        # Check cache first
        cached_data = self.cache_service.get_members_data(search_query, member_type)
        if cached_data:
            logger.debug(f"Cache hit: members data for {member_type}")
            return cached_data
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
        ).filter(User.id.is_(None))
        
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
        
        # Process users with potential CVS membership (User.is_cvs_member is source of truth when User exists)
        for row in all_data:
            is_registered = row.password_hash is not None
            is_cvs = row.is_cvs_member
            member_dict = {
                'id': f"user_{row.user_id}" if not row.cvs_id else str(row.cvs_id),
                'id_dav': row.id_dav,
                'cpf': row.cpf,
                'full_name': row.full_name,
                'email': row.email,
                'is_registered': is_registered,
                'is_cvs': is_cvs,
                'is_admin': row.is_admin
            }
            
            # Generate badges based on member attributes
            member_dict['badges'] = self._generate_member_badges(
                is_registered=is_registered,
                is_cvs=is_cvs,
                is_admin=row.is_admin
            )
            
            all_members.append(member_dict)
            if row.cvs_id:
                cvs_members_list.append(member_dict)
            elif not row.cvs_id:
                registered_users.append(member_dict)
        
        # Process CVS-only members (no user account); is_cvs only when id_dav is set
        for row in cvs_only_data:
            is_cvs = bool(row.id_dav)
            member_dict = {
                'id': row.cvs_id,
                'id_dav': row.id_dav,
                'cpf': row.cpf,
                'full_name': row.cvs_full_name,
                'email': None,
                'is_registered': False,
                'is_cvs': is_cvs,
                'is_admin': False
            }
            
            # Generate badges for CVS-only members
            member_dict['badges'] = self._generate_member_badges(
                is_registered=False,
                is_cvs=is_cvs,
                is_admin=False
            )
            
            all_members.append(member_dict)
            cvs_members_list.append(member_dict)
        
        # Sort all lists by name
        all_members.sort(key=lambda x: x['full_name'].lower())
        cvs_members_list.sort(key=lambda x: x['full_name'].lower())
        registered_users.sort(key=lambda x: x['full_name'].lower())
        
        result = {
            'all_members': all_members,
            'cvs_members_list': cvs_members_list,
            'registered_users': registered_users
        }
        
        # Cache the result
        self.cache_service.cache_members_data(search_query, member_type, result)
        
        return result
    
    def _generate_member_badges(self, is_registered: bool, is_cvs: bool, is_admin: bool) -> List[Dict[str, str]]:
        """
        Generate status badges for a member based on their attributes.
        
        This method centralizes badge generation logic following DRY principles.
        Badges are returned in priority order for consistent display.
        
        Badge logic (improved thinking):
        - Primary membership type: CVS membership is a primary type, not an add-on
          * If CVS member and registered → "Membro CVS" (primary type)
          * If CVS member but not registered → "Pré Registrado" + "Membro CVS" (status + type)
          * If registered but not CVS → "Membro BMH" (primary type)
          * If not registered and not CVS → "Pré Registrado" (status only)
        - Additional attributes: Admin (shown as additional badge if applicable)
        
        This approach treats CVS as a primary membership type rather than just an
        additional attribute, which better reflects the business logic.
        
        Args:
            is_registered: Whether the user has registered (has password)
            is_cvs: Whether the user is a CVS member
            is_admin: Whether the user has admin privileges
            
        Returns:
            List of badge dictionaries with 'text' and 'class' keys
        """
        badges = []
        
        # Determine primary membership type and registration status
        if is_cvs:
            # CVS members: CVS is their primary membership type
            if is_registered:
                # Registered CVS member: show only primary type
                badges.append({
                    'text': 'Membro CVS',
                    'class': 'bg-green-100 text-green-800'
                })
            else:
                # Pre-registered CVS member: show status + type
                badges.append({
                    'text': 'Pré Registrado',
                    'class': 'bg-gray-100 text-gray-800'
                })
                badges.append({
                    'text': 'Membro CVS',
                    'class': 'bg-green-100 text-green-800'
                })
        else:
            # Non-CVS members: registration status determines primary type
            if is_registered:
                badges.append({
                    'text': 'Membro BMH',
                    'class': 'bg-blue-100 text-blue-800'
                })
            else:
                badges.append({
                    'text': 'Pré Registrado',
                    'class': 'bg-gray-100 text-gray-800'
                })
        
        # Admin badge (shown as additional badge if user is admin)
        if is_admin:
            badges.append({
                'text': 'Admin',
                'class': 'bg-purple-100 text-purple-800'
            })
        
        return badges
    
    def get_member_counts(self) -> Tuple[int, int, int]:
        """Get member counts (cvs_count, registered_count, total_count)."""
        # Check cache first
        cached_counts = self.cache_service.get_member_counts()
        if cached_counts:
            logger.debug("Cache hit: member counts")
            return cached_counts
        
        cvs_count = CVSMember.query.count()
        registered_count = User.query.filter(User.is_cvs_member == False).count() 
        total_count = cvs_count + registered_count
        
        result = (cvs_count, registered_count, total_count)
        
        # Cache the result
        self.cache_service.cache_member_counts(result)
        
        return result
    
    def add_member(self, member_data: Dict) -> Tuple[bool, str]:
        """Add a new member."""
        try:
            full_name = member_data.get('full_name')
            cpf = member_data.get('cpf')
            email = member_data.get('email')
            id_dav = member_data.get('id_dav')
            is_admin = member_data.get('is_admin', False)
            is_cvs_member = member_data.get('is_cvs_member', False)
            
            if not all([cpf, full_name]):
                return False, 'Nome completo e CPF são obrigatórios.'
            
            # Validate CPF format (skip database checks for editing)
            from app.blueprints.auth.utils import validate_cpf
            cpf_validation = validate_cpf(cpf, validation_mode='admin_creation')
            if not cpf_validation['valid']:
                return False, cpf_validation['message']
            
            formatted_cpf = cpf_validation['cpf']
            
            # Check email uniqueness
            if email and email.strip():
                existing_email = User.query.filter_by(email=email.strip()).first()
                if existing_email:
                    return False, 'Um usuário com este email já existe.'
            
            email_to_save = email.strip() if email and email.strip() else None
            
            # Checkbox is source of truth: create CVSMember only when checked (with or without id_dav)
            if is_cvs_member:
                new_member = CVSMember(
                    full_name=full_name,
                    cpf=formatted_cpf,
                    id_dav=id_dav.strip() if id_dav and id_dav.strip() else None
                )
                db.session.add(new_member)
            
            new_user = User(
                full_name=full_name,
                cpf=formatted_cpf,
                email=email_to_save,
                is_cvs_member=is_cvs_member,
                is_admin=is_admin,
                is_preregistered=True,
                password_hash=None
            )
            
            db.session.add(new_user)
            db.session.commit()
            
            # Invalidate member caches (direct deletion)
            self.cache_service.invalidate_member_caches()
            
            # Success message
            user_type = []
            if is_cvs_member:
                user_type.append("membro CVS")
            if is_admin:
                user_type.append("administrador")
                
            if user_type:
                message = f'Usuário {full_name} adicionado com sucesso como {" e ".join(user_type)}.'
            else:
                message = f'Usuário {full_name} adicionado com sucesso.'
            
            return True, message
            
        except Exception as e:
            db.session.rollback()
            logger.error("Error adding member: %s", describe_error(e))
            if isinstance(e, IntegrityError) and DUPLICATE_CPF.search(str((getattr(e.orig, 'args', None) or [''])[-1])):
                return False, 'Já existe um usuário cadastrado com este CPF.'
            return False, 'Não foi possível adicionar o usuário. Tente novamente.'
    
    def edit_member(self, member_data: Dict) -> Tuple[bool, str]:
        """Edit an existing member."""
        try:
            member_id = member_data.get('member_id')
            full_name = member_data.get('full_name')
            cpf = member_data.get('cpf')
            email = member_data.get('email')
            id_dav = member_data.get('id_dav')
            is_admin = member_data.get('is_admin', False)
            is_cvs_member = member_data.get('is_cvs_member', False)
            
            if not all([member_id, cpf, full_name]):
                return False, 'ID, nome completo e CPF são obrigatórios.'
            
            # Validate CPF format (skip database checks for editing)
            from app.blueprints.auth.utils import validate_cpf
            cpf_validation = validate_cpf(cpf, validation_mode='admin_creation')
            if not cpf_validation['valid']:
                return False, cpf_validation['message']
            
            formatted_cpf = cpf_validation['cpf']
            
            if str(member_id).startswith("user_"):
                # Edit User
                user_id = int(str(member_id).replace("user_", ""))
                user = db.session.get(User, user_id)
                if not user:
                    return False, 'Usuário não encontrado.'
                
                # Check CPF uniqueness (only if CPF is changing)
                if user.cpf != formatted_cpf:
                    # Check if another member/user has this CPF
                    existing_user = User.query.filter_by(cpf=formatted_cpf).first()
                    existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
                    
                    if existing_user or existing_member:
                        return False, f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.'
                
                # Check email uniqueness
                if email and email != user.email:
                    existing_email = User.query.filter_by(email=email).first()
                    if existing_email and existing_email.id != user_id:
                        return False, 'Um usuário com este email já existe.'
                
                # Update user; checkbox "member CVS" is source of truth on save (if admin unticks, save as not CVS)
                user.full_name = full_name
                user.cpf = formatted_cpf
                user.email = email
                user.is_admin = is_admin
                user.is_cvs_member = is_cvs_member
                
                # Checkbox is source of truth for is_cvs_member only; do not clear id_dav when unchecked
                cvs_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
                if is_cvs_member:
                    id_dav_value = id_dav.strip() if id_dav and id_dav.strip() else None
                    if not cvs_member:
                        cvs_member = CVSMember(
                            full_name=full_name,
                            cpf=formatted_cpf,
                            id_dav=id_dav_value
                        )
                        db.session.add(cvs_member)
                    else:
                        cvs_member.full_name = full_name
                        cvs_member.id_dav = id_dav_value
                elif cvs_member:
                    cvs_member.full_name = full_name
                    # Keep existing id_dav; only user.is_cvs_member is set False above
                
                db.session.commit()
                
                # Invalidate member caches (direct deletion)
                self.cache_service.invalidate_member_caches()
                
                return True, f'Usuário {full_name} atualizado com sucesso!'
                
            else:
                # Edit CVSMember
                member = db.session.get(CVSMember, member_id)
                if not member:
                    return False, 'Usuário não encontrado.'
                
                # Check CPF uniqueness (only if CPF is changing)
                if member.cpf != formatted_cpf:
                    # Check if another member/user has this CPF
                    existing_user = User.query.filter_by(cpf=formatted_cpf).first()
                    existing_member = CVSMember.query.filter_by(cpf=formatted_cpf).first()
                    
                    if existing_user or existing_member:
                        return False, f'Um usuário com o CPF {formatted_cpf} já existe na base de dados.'
                
                # Update member; when unchecked only is_cvs_member is false, keep existing id_dav
                member.full_name = full_name
                member.cpf = formatted_cpf
                if is_cvs_member:
                    member.id_dav = id_dav.strip() if id_dav and id_dav.strip() else None
                # else: leave member.id_dav unchanged
                
                # Handle associated user
                user = User.query.filter_by(cpf=formatted_cpf).first()
                if user:
                    user.is_admin = is_admin
                    user.is_cvs_member = is_cvs_member
                    user.email = email
                elif email or is_admin:
                    new_user = User(
                        full_name=full_name,
                        cpf=formatted_cpf,
                        email=email,
                        is_admin=is_admin,
                        is_cvs_member=is_cvs_member,
                        is_preregistered=True,
                        password_hash=None
                    )
                    db.session.add(new_user)
                
                db.session.commit()
                
                # Invalidate member caches (direct deletion)
                self.cache_service.invalidate_member_caches()
                
                return True, f'Usuário {full_name} atualizado com sucesso!'
            
        except Exception as e:
            db.session.rollback()
            logger.error("Error editing member: %s", describe_error(e))
            return False, 'Não foi possível atualizar o usuário. Tente novamente.'
    
    ACCOUNT_LINK_RESEND_SECONDS = 60
    ACCOUNT_ALREADY_CREATED = 'Este profissional já criou a conta. Nada foi alterado.'
    EMAIL_IN_USE = 'Um usuário com este email já existe.'

    def send_account_link(self, member_id: str, email: str) -> Tuple[str, str]:
        """Save the email of a professional without an account and send them the link to the account creation page.

        Saving does what Editar does with an email: it sets the pre-registered user's email, or creates the pre-registered
        user of a CVS member imported without one. The professional can still use another email when creating the account.
        Returns (flash category, message).
        """
        from app.blueprints.auth.utils import validate_email_format, send_account_creation_email
        checked = validate_email_format((email or '').strip())
        if not checked['valid']:
            return 'error', checked['message']
        email = checked['email']
        # The row is locked until the commit: an account created meanwhile is seen here and never modified.
        if str(member_id).startswith('user_'):
            user = User.query.filter_by(id=int(str(member_id)[5:])).with_for_update().first() if str(member_id)[5:].isdigit() else None
            member = None
            if user is None:
                return 'error', 'Usuário não encontrado.'
        else:
            member = db.session.get(CVSMember, int(member_id)) if str(member_id).isdigit() else None
            if member is None:
                return 'error', 'Usuário não encontrado.'
            user = User.query.filter_by(cpf=member.cpf).with_for_update().first()
        cpf = user.cpf if user else member.cpf
        if user is not None and user.password_hash:
            db.session.rollback()
            return 'error', self.ACCOUNT_ALREADY_CREATED
        if User.query.filter(User.email == email, User.cpf != cpf).first():
            db.session.rollback()
            return 'error', self.EMAIL_IN_USE
        # Atomic in Redis: of simultaneous requests for one professional, one sends.
        guard = f'account-link:{cpf}'
        if not cache.add(guard, True, timeout=self.ACCOUNT_LINK_RESEND_SECONDS):
            db.session.rollback()
            return 'warning', 'O link já foi enviado há pouco. Aguarde um minuto para reenviar.'
        try:
            if user is None:
                user = User(full_name=member.full_name, cpf=cpf, email=email, is_cvs_member=bool(member.id_dav),
                            is_preregistered=True, password_hash=None)
                db.session.add(user)
            else:
                user.email = email
            db.session.commit()
        except IntegrityError:
            # Another request took the email, or the account was created at the same moment.
            db.session.rollback()
            cache.delete(guard)
            existing = User.query.filter_by(cpf=cpf).first()
            return 'error', self.ACCOUNT_ALREADY_CREATED if existing and existing.password_hash else self.EMAIL_IN_USE
        self.cache_service.invalidate_member_caches()
        if send_account_creation_email(user):
            return 'success', f'Link de cadastro enviado para {email}.'
        # The email stays saved; a retry needs no wait.
        cache.delete(guard)
        return 'error', 'Email salvo, mas não foi possível enviar o link. Tente novamente.'

    def delete_member(self, member_id: str) -> Tuple[bool, str]:
        """Delete a member and all associated data."""
        try:
            if member_id.startswith('user_'):
                user_id = int(member_id.replace('user_', ''))
                user = User.query.get_or_404(user_id)
                user_name = user.full_name
                
                # Get associated data counts
                patients = Patient.query.filter_by(professional_id=user_id).all()
                patient_count = len(patients)
                
                form_result_count = 0
                for patient in patients:
                    results = FormResult.query.filter_by(
                        user_identifier=patient.email,
                        professional_id=str(user_id)
                    ).all()
                    form_result_count += len(results)
                    
                    # Delete associated data
                    for result in results:
                        if result.share_id:
                            OTPCode.query.filter_by(share_id=result.share_id).delete()
                        ResultEmailLog.query.filter_by(result_id=result.id).delete()
                    
                    FormResult.query.filter_by(
                        user_identifier=patient.email,
                        professional_id=str(user_id)
                    ).delete()
                
                # Delete all associated records
                Patient.query.filter_by(professional_id=user_id).delete()
                EmailVerificationToken.query.filter_by(user_id=user_id).delete()
                PasswordResetToken.query.filter_by(user_id=user_id).delete()
                UserResponse.query.filter_by(professional_id=str(user_id)).delete()
                
                db.session.delete(user)
                db.session.commit()
                
                # Comprehensive cache invalidation for member deletion
                self.cache_service.invalidate_member_caches()
                # Dashboard no longer cached - no invalidation needed
                
                if patient_count > 0:
                    message = f'Usuário {user_name} excluído com sucesso. Também foram removidos {patient_count} paciente(s) e {form_result_count} resultado(s) de formulários associados.'
                else:
                    message = f'Usuário {user_name} excluído com sucesso.'
                
                return True, message
            else:
                # Handle CVSMember deletion
                member_id = int(member_id)
                member = CVSMember.query.get_or_404(member_id)
                member_name = member.full_name
                
                associated_user = User.query.filter_by(cpf=member.cpf).first()
                if associated_user:
                    # Cascade delete associated user data
                    patients = Patient.query.filter_by(professional_id=associated_user.id).all()
                    patient_count = len(patients)
                    
                    form_result_count = 0
                    for patient in patients:
                        results = FormResult.query.filter_by(
                            user_identifier=patient.email,
                            professional_id=str(associated_user.id)
                        ).all()
                        form_result_count += len(results)
                        
                        for result in results:
                            if result.share_id:
                                OTPCode.query.filter_by(share_id=result.share_id).delete()
                            ResultEmailLog.query.filter_by(result_id=result.id).delete()
                        
                        FormResult.query.filter_by(
                            user_identifier=patient.email,
                            professional_id=str(associated_user.id)
                        ).delete()
                    
                    Patient.query.filter_by(professional_id=associated_user.id).delete()
                    EmailVerificationToken.query.filter_by(user_id=associated_user.id).delete()
                    PasswordResetToken.query.filter_by(user_id=associated_user.id).delete()
                    UserResponse.query.filter_by(professional_id=str(associated_user.id)).delete()
                    
                    db.session.delete(associated_user)
                    db.session.delete(member)
                    db.session.commit()
                    
                    # Comprehensive cache invalidation for CVS member deletion
                    self.cache_service.invalidate_member_caches()
                    # Dashboard no longer cached - no invalidation needed
                    
                    if patient_count > 0:
                        message = f'Membro CVS {member_name} e usuário associado excluídos com sucesso. Também foram removidos {patient_count} paciente(s) e {form_result_count} resultado(s) de formulários.'
                    else:
                        message = f'Membro CVS {member_name} e usuário associado excluídos com sucesso.'
                else:
                    db.session.delete(member)
                    db.session.commit()
                    
                    # Invalidate caches for CVS member without associated user
                    self.cache_service.invalidate_member_caches()
                    
                    message = f'Membro CVS {member_name} excluído com sucesso.'
                
                return True, message
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error deleting member: {str(e)}")
            return False, 'Não foi possível excluir o membro. Tente novamente.'
    
    def delete_all_members(self) -> Tuple[bool, str]:
        """Delete all non-admin members."""
        try:
            non_admin_users = User.query.filter_by(is_admin=False).all()
            admin_users = User.query.filter_by(is_admin=True).all()
            
            admin_cpfs = [admin.cpf for admin in admin_users if admin.cpf]
            
            if admin_cpfs:
                cvs_members = CVSMember.query.filter(~CVSMember.cpf.in_(admin_cpfs)).all()
            else:
                cvs_members = CVSMember.query.all()
            
            non_admin_user_count = len(non_admin_users)
            cvs_count = len(cvs_members)
            admin_count = len(admin_users)
            
            non_admin_user_ids = [user.id for user in non_admin_users]
            
            total_patients = Patient.query.filter(Patient.professional_id.in_(non_admin_user_ids)).count() if non_admin_user_ids else 0
            total_form_results = FormResult.query.filter(FormResult.professional_id.in_([str(uid) for uid in non_admin_user_ids])).count() if non_admin_user_ids else 0
            
            # Delete all associated data
            if non_admin_user_ids:
                form_result_ids = [r.id for r in FormResult.query.filter(FormResult.professional_id.in_([str(uid) for uid in non_admin_user_ids])).all()]
                if form_result_ids:
                    ResultEmailLog.query.filter(ResultEmailLog.result_id.in_(form_result_ids)).delete(synchronize_session=False)
                
                FormResult.query.filter(FormResult.professional_id.in_([str(uid) for uid in non_admin_user_ids])).delete(synchronize_session=False)
                Patient.query.filter(Patient.professional_id.in_(non_admin_user_ids)).delete(synchronize_session=False)
                User.query.filter_by(is_admin=False).delete(synchronize_session=False)
            
            if admin_cpfs:
                CVSMember.query.filter(~CVSMember.cpf.in_(admin_cpfs)).delete(synchronize_session=False)
            else:
                CVSMember.query.delete()
            
            db.session.commit()
            
            # Clear all caches due to bulk deletion
            # This is more efficient than individual invalidations for bulk operations
            self.cache_service.clear_all_caches()
            
            # Create success message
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
            
            return True, message
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error deleting all members: {str(e)}")
            return False, 'Não foi possível excluir os usuários. Tente novamente.'
    
    # ============================================================================
    # PATIENT MANAGEMENT
    # ============================================================================
    
    def get_patients_data(self) -> Tuple[Dict, int]:
        """Get optimized patient data with professional information."""
        # Check cache first
        cache_key = "get_cached_patients_data"
        cached_data = cache.get(cache_key)
        if cached_data:
            logger.debug(f"Returning cached patients data")
            return cached_data
        professionals_with_patients = db.session.query(
            User.id,
            User.full_name, 
            User.email,
            db.func.count(Patient.id).label('patient_count')
        ).join(
            Patient, User.id == Patient.professional_id
        ).group_by(
            User.id, User.full_name, User.email
        ).order_by(User.full_name).all()
        
        patients_by_professional = {}
        total_patients_count = 0
        
        for prof_id, prof_name, prof_email, patient_count in professionals_with_patients:
            patients_by_professional[prof_id] = {
                'professional_name': prof_name,
                'professional_email': prof_email,
                'patient_count': patient_count,
                'patients': []
            }
            total_patients_count += patient_count
        
        result = (patients_by_professional, total_patients_count)
        
        # Cache the result
        cache.set(cache_key, result, timeout=300)  # 5 minutes
        logger.debug(f"Cached patients data")
        
        return result
    
    def get_patients_data_for_professional(self, professional_id: int) -> Dict:
        """Get detailed patient data for a professional."""
        try:
            professional = User.query.get_or_404(professional_id)
            patients = Patient.query.filter_by(professional_id=professional_id).order_by(Patient.name).all()
            
            if not patients:
                return {
                    'success': True,
                    'professional': {
                        'id': professional.id,
                        'name': professional.full_name,
                        'email': professional.email
                    },
                    'patients': []
                }
            
            patient_data = []
            for patient in patients:
                try:
                    patient_forms = self.form_status_service.get_patient_forms(patient.id)
                    progress = self.form_status_service.get_form_progress(patient.id)
                    
                    form_results = FormResult.query.filter_by(
                        patient_id=patient.id,
                        professional_id=professional_id
                    ).order_by(FormResult.created_at.desc()).all()
                    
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
                            'created_at': self.time_service.format_datetime(result.created_at, 'datetime'),
                            'submission_status': result.submission_status
                        })
                    
                    patient_data.append({
                        'id': patient.id,
                        'name': patient.name,
                        'email': patient.email,
                        'last_form_sent': self.time_service.format_datetime(patient.last_form_sent, 'datetime') if patient.last_form_sent else None,
                        'progress': progress,
                        'form_results': formatted_results
                    })
                except Exception as patient_error:
                    logger.error(f"Error processing patient {patient.id}: {str(patient_error)}")
                    continue
            
            return {
                'success': True,
                'professional': {
                    'id': professional.id,
                    'name': professional.full_name,
                    'email': professional.email
                },
                'patients': patient_data
            }
            
        except Exception as e:
            logger.error(f"Error in get_patients_data_for_professional: {str(e)}")
            return {
                'success': False,
                'message': 'Não foi possível buscar os dados dos pacientes. Tente novamente.'
            }
    
    def delete_patient(self, patient_id: int, professional_id: int) -> Tuple[bool, str]:
        """Delete a single patient and all associated data."""
        try:
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return False, f"Patient with ID {patient_id} not found"
            
            patient_name = patient.name
            
            form_results = FormResult.query.filter_by(
                patient_id=patient_id,
                professional_id=professional_id
            ).all()
            
            form_result_count = len(form_results)
            
            self._delete_patient_answers(professional_id, FormResult.patient_id == patient_id)

            for result in form_results:
                if result.share_id:
                    OTPCode.query.filter_by(share_id=result.share_id).delete()
                ResultEmailLog.query.filter_by(result_id=result.id).delete()
            
            FormResult.query.filter_by(
                patient_id=patient_id,
                professional_id=professional_id
            ).delete()
            
            db.session.delete(patient)
            db.session.commit()
            
            # Invalidate patients data cache so Base de Dados de Pacientes count updates on reload
            cache.delete("get_cached_patients_data")
            
            logger.info(f"Admin deleted patient {patient_name} (ID: {patient_id}) with {form_result_count} form results")
            
            return True, f"Patient {patient_name} and {form_result_count} form results deleted successfully"
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error in admin patient deletion {patient_id}: {str(e)}")
            return False, 'Não foi possível excluir o paciente. Tente novamente.'
    
    def _delete_patient_answers(self, professional_id: int, patient_results) -> None:
        """Delete the answers of the patient results selected by `patient_results`, before those results go. The caller commits.

        An answer belongs to a result through its form token. Emails are not used: they are shared between people. Answers without a token
        or whose result no longer exists cannot be attributed and are left.
        """
        professional = str(professional_id)
        tokens = db.session.query(FormResult.form_token).filter(
            patient_results,
            FormResult.professional_id == professional,
            FormResult.form_token.isnot(None),
        )
        UserResponse.query.filter(
            UserResponse.professional_id == professional,
            UserResponse.form_token.in_(tokens),
        ).delete(synchronize_session=False)

    def delete_patients_for_professional(self, professional_id: int) -> Tuple[bool, int, str]:
        """Delete all patients for a professional."""
        try:
            professional = db.session.get(User, professional_id)
            if not professional:
                return False, 0, f"Professional with ID {professional_id} not found"
            
            patients = Patient.query.filter_by(professional_id=professional_id).all()
            patient_count = len(patients)
            
            if patient_count == 0:
                return True, 0, "No patients found for this professional"
            
            total_form_results = 0
            
            own_patients = db.session.query(Patient.id).filter(Patient.professional_id == professional_id)
            self._delete_patient_answers(professional_id, FormResult.patient_id.in_(own_patients))

            for patient in patients:
                form_results = FormResult.query.filter_by(
                    patient_id=patient.id,
                    professional_id=professional_id
                ).all()
                
                total_form_results += len(form_results)
                
                for result in form_results:
                    if result.share_id:
                        OTPCode.query.filter_by(share_id=result.share_id).delete()
                    ResultEmailLog.query.filter_by(result_id=result.id).delete()
                
                FormResult.query.filter_by(
                    patient_id=patient.id,
                    professional_id=professional_id
                ).delete()
            
            Patient.query.filter_by(professional_id=professional_id).delete()
            db.session.commit()
            
            # Invalidate patients data cache so Base de Dados de Pacientes count updates on reload
            cache.delete("get_cached_patients_data")
            
            logger.info(f"Admin deleted {patient_count} patients and {total_form_results} form results for professional {professional.full_name}")
            
            return True, patient_count, f"Deleted {patient_count} patients and {total_form_results} form results"
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error in admin bulk patient deletion for professional {professional_id}: {str(e)}")
            return False, 0, 'Não foi possível excluir os pacientes. Tente novamente.'
    
    # ============================================================================
    # DATA VALIDATION
    # ============================================================================
    
    def validate_data_integrity(self) -> List[str]:
        """Check for orphaned records and data inconsistencies."""
        issues = []
        
        try:
            # Check for orphaned form results
            orphaned_form_results = db.session.query(FormResult).outerjoin(
                Patient, FormResult.patient_id == Patient.id
            ).filter(Patient.id.is_(None), FormResult.patient_id.isnot(None)).all()
            
            if orphaned_form_results:
                issues.append(f"Found {len(orphaned_form_results)} orphaned form results with invalid patient_id")
            
            # Check for orphaned professional results
            orphaned_professional_results = db.session.query(FormResult).outerjoin(
                User, FormResult.professional_id == User.id
            ).filter(User.id.is_(None)).all()
            
            if orphaned_professional_results:
                issues.append(f"Found {len(orphaned_professional_results)} orphaned form results with invalid professional_id")
            
            # Check for orphaned patients
            orphaned_patients = db.session.query(Patient).outerjoin(
                User, Patient.professional_id == User.id
            ).filter(User.id.is_(None)).all()
            
            if orphaned_patients:
                issues.append(f"Found {len(orphaned_patients)} orphaned patients with invalid professional_id")
            
            # Check for orphaned user responses
            orphaned_user_responses = db.session.query(UserResponse).outerjoin(
                Patient, UserResponse.user_identifier == Patient.email
            ).outerjoin(
                User, UserResponse.user_identifier == User.email
            ).filter(Patient.id.is_(None), User.id.is_(None)).all()
            
            if orphaned_user_responses:
                issues.append(f"Found {len(orphaned_user_responses)} orphaned user responses with invalid user_identifier")
            
            # Check for orphaned OTP codes
            orphaned_otp_codes = db.session.query(OTPCode).outerjoin(
                FormResult, OTPCode.share_id == FormResult.share_id
            ).filter(FormResult.share_id.is_(None)).all()
            
            if orphaned_otp_codes:
                issues.append(f"Found {len(orphaned_otp_codes)} orphaned OTP codes with invalid share_id")
            
            # Check for orphaned email logs
            orphaned_email_logs = db.session.query(ResultEmailLog).outerjoin(
                FormResult, ResultEmailLog.result_id == FormResult.id
            ).filter(FormResult.id.is_(None)).all()
            
            if orphaned_email_logs:
                issues.append(f"Found {len(orphaned_email_logs)} orphaned email logs with invalid result_id")
            
            logger.info(f"Admin data integrity validation completed. Found {len(issues)} issues")
            return issues
            
        except Exception as e:
            logger.error(f"Error during admin data integrity validation: {str(e)}")
            return [f"Error during validation: {str(e)}"]
    
    def repair_data_inconsistencies(self) -> Dict[str, int]:
        """Repair common data inconsistencies."""
        repair_counts = {
            'orphaned_form_results': 0,
            'orphaned_patients': 0,
            'orphaned_user_responses': 0,
            'orphaned_otp_codes': 0,
            'orphaned_email_logs': 0
        }
        
        try:
            # Repair orphaned form results
            orphaned_form_results = db.session.query(FormResult).outerjoin(
                Patient, FormResult.patient_id == Patient.id
            ).filter(Patient.id.is_(None), FormResult.patient_id.isnot(None)).all()
            
            for result in orphaned_form_results:
                if result.share_id:
                    OTPCode.query.filter_by(share_id=result.share_id).delete()
                ResultEmailLog.query.filter_by(result_id=result.id).delete()
                db.session.delete(result)
            
            repair_counts['orphaned_form_results'] = len(orphaned_form_results)
            
            # Repair orphaned patients
            orphaned_patients = db.session.query(Patient).outerjoin(
                User, Patient.professional_id == User.id
            ).filter(User.id.is_(None)).all()
            
            for patient in orphaned_patients:
                db.session.delete(patient)
            
            repair_counts['orphaned_patients'] = len(orphaned_patients)
            
            # Repair orphaned user responses
            orphaned_user_responses = db.session.query(UserResponse).outerjoin(
                Patient, UserResponse.user_identifier == Patient.email
            ).outerjoin(
                User, UserResponse.user_identifier == User.email
            ).filter(Patient.id.is_(None), User.id.is_(None)).all()
            
            for response in orphaned_user_responses:
                db.session.delete(response)
            
            repair_counts['orphaned_user_responses'] = len(orphaned_user_responses)
            
            # Repair orphaned OTP codes
            orphaned_otp_codes = db.session.query(OTPCode).outerjoin(
                FormResult, OTPCode.share_id == FormResult.share_id
            ).filter(FormResult.share_id.is_(None)).all()
            
            for otp in orphaned_otp_codes:
                db.session.delete(otp)
            
            repair_counts['orphaned_otp_codes'] = len(orphaned_otp_codes)
            
            # Repair orphaned email logs
            orphaned_email_logs = db.session.query(ResultEmailLog).outerjoin(
                FormResult, ResultEmailLog.result_id == FormResult.id
            ).filter(FormResult.id.is_(None)).all()
            
            for log in orphaned_email_logs:
                db.session.delete(log)
            
            repair_counts['orphaned_email_logs'] = len(orphaned_email_logs)
            
            db.session.commit()
            
            total_repaired = sum(repair_counts.values())
            logger.info(f"Admin data inconsistencies repaired. Total records fixed: {total_repaired}")
            
            return repair_counts
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error repairing admin data inconsistencies: {str(e)}")
            return repair_counts
    
    def get_data_integrity_report(self) -> Dict[str, any]:
        """Generate a comprehensive data integrity report."""
        try:
            issues = self.validate_data_integrity()
            
            total_patients = Patient.query.count()
            total_form_results = FormResult.query.count()
            total_users = User.query.count()
            total_user_responses = UserResponse.query.count()
            total_otp_codes = OTPCode.query.count()
            total_email_logs = ResultEmailLog.query.count()
            
            report = {
                'timestamp': db.func.now(),
                'total_patients': total_patients,
                'total_form_results': total_form_results,
                'total_users': total_users,
                'total_user_responses': total_user_responses,
                'total_otp_codes': total_otp_codes,
                'total_email_logs': total_email_logs,
                'integrity_issues': issues,
                'issue_count': len(issues),
                'status': 'healthy' if len(issues) == 0 else 'needs_attention'
            }
            
            logger.info(f"Admin data integrity report generated. Status: {report['status']}")
            return report
            
        except Exception as e:
            logger.error(f"Error generating admin data integrity report: {str(e)}")
            return {
                'timestamp': db.func.now(),
                'error': str(e),
                'status': 'error'
            }
    
    # ============================================================================
    # CACHE MANAGEMENT
    # ============================================================================
    # 
    # Note: Cache invalidation is now handled by CacheManagementService
    # This provides:
    # - Centralized cache key management
    # - Multi-level invalidation (specific → broad)
    # - Better logging and error handling
    # - Consistent cache strategy across the application
    #
    # Usage:
    #   self.cache_service.invalidate_all_member_caches(member_id=..., cpf=...)
    #   self.cache_service.invalidate_patient_caches(professional_id=...)
    #   self.cache_service.invalidate_dashboard_member_stats()
    # ============================================================================
