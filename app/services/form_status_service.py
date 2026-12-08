"""
Form Status Service - Handles all form lifecycle operations.

This module contains the core business logic for managing form status throughout
the entire form lifecycle, from creation to completion and cleanup.

Key Responsibilities:
- Checking previously completed forms (patient and self-evaluation)
- Creating new forms for patients and professionals
- Resending cancelled forms
- Cancelling and deleting forms
- Expiring old forms and cleanup operations
- Form access validation and progress tracking
- Session-aware progress calculation

Single Responsibility: Handle form status and lifecycle management.

"""

# ============================================================================
# IMPORTS
# ============================================================================

from typing import List, Dict, Tuple, Optional
from datetime import timedelta
from flask import current_app
from app.services.time_service import TimeService
from app.services.result_template_service import ResultTemplateService
import logging
from app.logging_config import UNEXPECTED_ERROR
from app.extensions import db
from app.models import Patient, FormResult, User

# ============================================================================
# LOGGING SETUP
# ============================================================================

logger = logging.getLogger(__name__)

# ============================================================================
# FORM STATUS SERVICE CLASS
# ============================================================================

FORMS_NOT_CREATED = 'Não foi possível criar os formulários. Tente novamente.'


class FormStatusService:
    """
    Service for handling all form status operations.
    
    This service encapsulates all business logic related to form lifecycle:
    - Creating forms for patients and professionals
    - Resending cancelled forms
    - Cancelling forms
    - Deleting forms
    - Expiring old forms
    - Cleaning up expired forms
    - Form access validation
    - Progress tracking and next form determination
    
    Design Principles:
    - Database is the source of truth for form status
    - All operations are transactional (rollback on error)
    - Comprehensive error handling and logging
    - Support for both patient forms and self-evaluations
    """
    
    # Valid form names constant
    VALID_FORM_NAMES = ['form1', 'form2', 'form3', 'form4']
    
    # ========================================================================
    # SECTION 1: CHECK PREVIOUSLY COMPLETED FORMS
    # ========================================================================
    
    def check_previously_completed_patient_forms(
        self, 
        professional_id: int, 
        form_names: List[str], 
        patient_id: Optional[int] = None,
        patient_email: Optional[str] = None
    ) -> List[Dict]:
        """
        Check if patient forms were previously completed.
        
        This method queries the database to find the most recent completed
        instance of each requested form for a specific patient. It supports
        lookup by either patient_id or patient_email.
        
        Args:
            professional_id: The professional's database ID
            form_names: List of form names to check (e.g., ['form1', 'form2'])
            patient_id: Patient ID (required if patient_email not provided)
            patient_email: Patient email (required if patient_id not provided)
            
        Returns:
            List of dictionaries with completed form information:
            [
                {
                    'name': 'Escala de Estágios de Mudança',
                    'form_name': 'form1',
                    'timestamp': datetime object,
                    'timestamp_utc': ISO format string,
                    'time': Formatted datetime string,
                    'status': 'completed'
                },
                ...
            ]
            Returns empty list on error or if no forms found.
            
        Note:
            Only returns the most recent completed form for each form_name.
            Results are sorted by timestamp (oldest first).
        """
        try:
            completed_forms = []
            
            # --------------------------------------------------------------------
            # STEP 1: Build base query for patient forms
            # --------------------------------------------------------------------
            # Filter by professional, form names, and completed status
            query = FormResult.query.filter(
                FormResult.professional_id == str(professional_id),
                FormResult.form_name.in_(form_names),
                FormResult.submission_status == 'completed'
            )
            
            # --------------------------------------------------------------------
            # STEP 2: Add patient filter (by ID or email)
            # --------------------------------------------------------------------
            # For patient forms: must have patient_id or match patient_email
            if patient_id:
                query = query.filter(FormResult.patient_id == patient_id)
            elif patient_email:
                query = query.filter(FormResult.user_identifier == patient_email)
            else:
                logger.error("check_previously_completed_patient_forms: patient_id or patient_email required")
                return []
            
            # --------------------------------------------------------------------
            # STEP 3: Get the most recent completed form for each form_name
            # --------------------------------------------------------------------
            for form_name in form_names:
                form_result = query.filter(
                    FormResult.form_name == form_name
                ).order_by(FormResult.created_at.desc()).first()
                
                if form_result:
                    # Format timestamp using TimeService for display
                    formatted_time = TimeService.format_datetime(form_result.created_at, 'datetime')
                    
                    # Use ResultTemplateService for consistent form display names
                    # (same as DashboardService to avoid duplication)
                    form_display_name = ResultTemplateService.get_form_display_name(form_name)
                    
                    completed_forms.append({
                        'name': form_display_name,
                        'form_name': form_name,
                        'timestamp': form_result.created_at,
                        'timestamp_utc': form_result.created_at.isoformat() + 'Z',
                        'time': formatted_time,
                        'status': form_result.submission_status
                    })
            
            # --------------------------------------------------------------------
            # STEP 4: Sort by timestamp (oldest first) and return
            # --------------------------------------------------------------------
            completed_forms.sort(key=lambda x: x['timestamp'])
            
            logger.debug(f"Found {len(completed_forms)} previously completed patient forms for professional {professional_id}")
            return completed_forms
            
        except Exception as e:
            logger.error(f"Error checking previously completed patient forms: {str(e)}", exc_info=True)
            return []
    
    def check_previously_completed_self_evaluation_forms(
        self, 
        professional_id: int, 
        form_names: List[str]
    ) -> List[Dict]:
        """
        Check if self-evaluation forms were previously completed.
        
        This method queries the database to find the most recent completed
        instance of each requested form for a professional's self-evaluation.
        Self-evaluations are identified by having patient_id = NULL.
        
        Args:
            professional_id: The professional's database ID
            form_names: List of form names to check (e.g., ['form1', 'form2'])
            
        Returns:
            List of dictionaries with completed form information (same format
            as check_previously_completed_patient_forms).
            Returns empty list on error or if no forms found.
            
        Note:
            Only returns the most recent completed form for each form_name.
            Results are sorted by timestamp (oldest first).
        """
        try:
            completed_forms = []
            
            # --------------------------------------------------------------------
            # STEP 1: Build query for self-evaluations (patient_id is NULL)
            # --------------------------------------------------------------------
            query = FormResult.query.filter(
                FormResult.professional_id == str(professional_id),
                FormResult.form_name.in_(form_names),
                FormResult.submission_status == 'completed',
                FormResult.patient_id.is_(None)  # Self-evaluations only
            )
            
            # --------------------------------------------------------------------
            # STEP 2: Get the most recent completed form for each form_name
            # --------------------------------------------------------------------
            for form_name in form_names:
                form_result = query.filter(
                    FormResult.form_name == form_name
                ).order_by(FormResult.created_at.desc()).first()
                
                if form_result:
                    # Format timestamp using TimeService for display
                    formatted_time = TimeService.format_datetime(form_result.created_at, 'datetime')
                    
                    # Use ResultTemplateService for consistent form display names
                    # (same as DashboardService to avoid duplication)
                    form_display_name = ResultTemplateService.get_form_display_name(form_name)
                    
                    completed_forms.append({
                        'name': form_display_name,
                        'form_name': form_name,
                        'timestamp': form_result.created_at,
                        'timestamp_utc': form_result.created_at.isoformat() + 'Z',
                        'time': formatted_time,
                        'status': form_result.submission_status
                    })
            
            # --------------------------------------------------------------------
            # STEP 3: Sort by timestamp (oldest first) and return
            # --------------------------------------------------------------------
            completed_forms.sort(key=lambda x: x['timestamp'])
            
            logger.debug(f"Found {len(completed_forms)} previously completed self-evaluation forms for professional {professional_id}")
            return completed_forms
            
        except Exception as e:
            logger.error(f"Error checking previously completed self-evaluation forms: {str(e)}", exc_info=True)
            return []
    
    # ========================================================================
    # SECTION 2: CREATE FORMS FOR PATIENTS AND PROFESSIONALS
    # ========================================================================
    
    def create_forms_for_patient(self, patient_id: int, form_names: List[str], professional_id: int) -> Tuple[bool, List[str], str]:
        """
        Create new form results for a patient.
        
        This method creates new FormResult records for the specified forms.
        If pending forms already exist for the same patient and form names,
        they will be deleted and replaced with new ones. This ensures only
        one active form record per patient/form_name exists.
        
        Workflow:
        1. Validate patient exists
        2. Validate form names
        3. Delete existing pending forms (and related data)
        4. Create new FormResult records with unique tokens
        5. Update patient timestamp
        6. Commit transaction
        
        Args:
            patient_id: The patient's database ID
            form_names: List of form names to create (e.g., ['form1', 'form2'])
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success: bool, form_tokens: List[str], error_message: str)
            - success: True if forms created successfully
            - form_tokens: List of unique tokens for each created form
            - error_message: Empty string on success, error message on failure
            
        Note:
            Each form gets a unique token for secure access. Related data
            (UserResponse, OTPCode, ResultEmailLog) is cleaned up when
            replacing existing forms.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Validate patient exists
            # --------------------------------------------------------------------
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return False, [], 'Paciente não encontrado.'
            
            # --------------------------------------------------------------------
            # STEP 2: Validate form names
            # --------------------------------------------------------------------
            for form_name in form_names:
                if form_name not in self.VALID_FORM_NAMES:
                    return False, [], 'Formulário inválido.'
            
            # --------------------------------------------------------------------
            # STEP 3: Delete existing pending forms for the same patient and form names
            # --------------------------------------------------------------------
            # This ensures only one active form record per patient/form_name exists
            from app.models import UserResponse, OTPCode, ResultEmailLog
            
            existing_pending_forms = FormResult.query.filter_by(
                patient_id=patient_id,
                professional_id=str(professional_id),
                submission_status='pending'
            ).filter(FormResult.form_name.in_(form_names)).all()
            
            deleted_count = 0
            for existing_form in existing_pending_forms:
                # Delete related UserResponse records
                UserResponse.query.filter_by(
                    user_identifier=existing_form.user_identifier,
                    form_name=existing_form.form_name,
                    professional_id=existing_form.professional_id,
                    form_token=existing_form.form_token
                ).delete()
                
                # Delete related OTP codes
                if existing_form.share_id:
                    OTPCode.query.filter_by(share_id=existing_form.share_id).delete()
                
                # Delete related email logs
                ResultEmailLog.query.filter_by(result_id=existing_form.id).delete()
                
                # Delete the form result itself
                db.session.delete(existing_form)
                deleted_count += 1
                logger.info(f"FORM_REPLACEMENT: Deleted existing pending form {existing_form.form_name} (ID: {existing_form.id}) for patient {patient_id}")
            
            if deleted_count > 0:
                logger.info(f"FORM_REPLACEMENT: Deleted {deleted_count} existing pending forms for patient {patient_id}")
                logger.info(f"FORM_REPLACEMENT: Replacing forms: {form_names}")
            
            # --------------------------------------------------------------------
            # STEP 4: Create form results with individual tokens
            # --------------------------------------------------------------------
            current_time = TimeService.get_current_utc()
            form_tokens = []
            
            for form_name in form_names:
                # Generate unique token for each form instance
                import secrets
                form_token = secrets.token_urlsafe(16)
                
                form_result = FormResult(
                    form_name=form_name,
                    user_identifier=patient.email,
                    professional_id=str(professional_id),
                    patient_id=patient.id,
                    submission_status='pending',
                    created_at=current_time,
                    form_token=form_token
                )
                db.session.add(form_result)
                form_tokens.append(form_token)
            
            # --------------------------------------------------------------------
            # STEP 5: Update patient timestamp and commit
            # --------------------------------------------------------------------
            patient.last_form_sent = TimeService.get_current_utc()
            
            db.session.commit()
            logger.info(f"Created {len(form_names)} forms for patient {patient_id} (deleted {deleted_count} replaced forms)")
            
            return True, form_tokens, ""
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating forms for patient {patient_id}: {str(e)}")
            return False, [], FORMS_NOT_CREATED
    
    def create_forms_for_professional(self, professional_id: int, form_names: List[str]) -> Tuple[bool, List[str], str]:
        """
        Create new form results for professional self-evaluation.
        
        This method creates new FormResult records for professional self-evaluations.
        If pending or cancelled forms already exist for the same professional and
        form names, they will be deleted and replaced with new ones.
        
        Key Differences from create_forms_for_patient:
        - No Patient record is used
        - patient_id is set to NULL (identifies self-evaluations)
        - Uses professional's email as user_identifier
        - Replaces both pending AND cancelled forms (unlike patient flow)
        - Clears form sessions for deleted forms
        
        Workflow:
        1. Validate professional exists and has email
        2. Validate form names
        3. Delete existing pending/cancelled forms (and related data)
        4. Clear form sessions for deleted forms
        5. Create new FormResult records with unique tokens
        6. Commit transaction
        
        Args:
            professional_id: The professional's database ID
            form_names: List of form names to create (e.g., ['form1', 'form2'])
            
        Returns:
            Tuple of (success: bool, form_tokens: List[str], error_message: str)
            - success: True if forms created successfully
            - form_tokens: List of unique tokens for each created form
            - error_message: Empty string on success, error message on failure
            
        Note:
            Session clearing is important for self-evaluations to prevent
            stale session data from interfering with new form instances.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Validate professional exists and has email
            # --------------------------------------------------------------------
            professional = db.session.get(User, professional_id)
            if not professional:
                return False, [], 'Profissional não encontrado.'
            
            if not professional.email:
                return False, [], 'E-mail do profissional não encontrado.'
            
            # --------------------------------------------------------------------
            # STEP 2: Validate form names
            # --------------------------------------------------------------------
            for form_name in form_names:
                if form_name not in self.VALID_FORM_NAMES:
                    return False, [], 'Formulário inválido.'
            
            # --------------------------------------------------------------------
            # STEP 3: Delete existing pending OR cancelled forms
            # --------------------------------------------------------------------
            # Filter by professional_id and NULL patient_id to get self-evaluations only
            # PENDING forms should be replaced (user wants to start fresh)
            # CANCELLED forms should be replaced (like patient flow)
            from app.models import UserResponse, OTPCode, ResultEmailLog
            
            existing_forms_to_replace = FormResult.query.filter(
                FormResult.professional_id == str(professional_id),
                FormResult.patient_id.is_(None),  # Only self-evaluations
                FormResult.submission_status.in_(['pending', 'cancelled'])  # Replace both pending and cancelled
            ).filter(FormResult.form_name.in_(form_names)).all()
            
            deleted_count = 0
            forms_to_clear_sessions = set()  # Track which form sessions need clearing
            
            for existing_form in existing_forms_to_replace:
                # Track form name for session clearing
                forms_to_clear_sessions.add(existing_form.form_name)
                
                # Delete related UserResponse records
                UserResponse.query.filter_by(
                    user_identifier=existing_form.user_identifier,
                    form_name=existing_form.form_name,
                    professional_id=existing_form.professional_id,
                    form_token=existing_form.form_token
                ).delete()
                
                # Delete related OTP codes
                if existing_form.share_id:
                    OTPCode.query.filter_by(share_id=existing_form.share_id).delete()
                
                # Delete related email logs
                ResultEmailLog.query.filter_by(result_id=existing_form.id).delete()
                
                # Delete the form result itself
                db.session.delete(existing_form)
                deleted_count += 1
                logger.info(f"SELF_EVAL_REPLACEMENT: Deleted existing {existing_form.submission_status} form {existing_form.form_name} (ID: {existing_form.id}) for professional {professional_id}")
            
            # --------------------------------------------------------------------
            # STEP 4: Clear form sessions for deleted forms (must happen before commit)
            # --------------------------------------------------------------------
            if forms_to_clear_sessions:
                try:
                    from flask import session
                    from app.blueprints.forms.session_service import FormSessionService
                    for form_name in forms_to_clear_sessions:
                        FormSessionService.clear_session(form_name)
                    logger.info(f"SELF_EVAL_REPLACEMENT: Cleared sessions for forms: {list(forms_to_clear_sessions)}")
                except Exception as e:
                    # Don't fail if session clearing fails - log and continue
                    logger.warning(f"SELF_EVAL_REPLACEMENT: Could not clear sessions: {e}")
            
            if deleted_count > 0:
                logger.info(f"SELF_EVAL_REPLACEMENT: Deleted {deleted_count} existing forms (pending/cancelled) for professional {professional_id}")
                logger.info(f"SELF_EVAL_REPLACEMENT: Replacing forms: {form_names}")
            
            # --------------------------------------------------------------------
            # STEP 5: Create form results with individual tokens
            # --------------------------------------------------------------------
            current_time = TimeService.get_current_utc()
            form_tokens = []
            
            for form_name in form_names:
                # Generate unique token for each form instance
                import secrets
                form_token = secrets.token_urlsafe(16)
                
                form_result = FormResult(
                    form_name=form_name,
                    user_identifier=professional.email,
                    professional_id=str(professional_id),
                    patient_id=None,  # NULL for self-evaluations
                    submission_status='pending',
                    created_at=current_time,
                    form_token=form_token
                )
                db.session.add(form_result)
                form_tokens.append(form_token)
            
            # --------------------------------------------------------------------
            # STEP 6: Commit transaction
            # --------------------------------------------------------------------
            db.session.commit()
            logger.info(f"Created {len(form_names)} self-evaluation forms for professional {professional_id} (deleted {deleted_count} replaced forms)")
            
            return True, form_tokens, ""
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating forms for professional {professional_id}: {str(e)}")
            return False, [], FORMS_NOT_CREATED
    
    # ========================================================================
    # SECTION 3: RESEND CANCELLED FORMS
    # ========================================================================
    
    def resend_cancelled_forms(self, form_ids: List[int], professional_id: int) -> Tuple[bool, Dict, str]:
        """
        Resend cancelled form(s) by deleting the cancelled record and creating a fresh new pending record.
        
        This method implements a simple resend workflow:
        - ONE cancelled form → delete it → create ONE new pending form
        
        The new form gets a new ID, new token, and fresh created_at timestamp.
        All related data (UserResponse, OTPCode, ResultEmailLog) is cleaned up.
        
        Workflow:
        1. Fetch cancelled forms and validate ownership
        2. Collect form information before deletion
        3. Delete cancelled forms and all related data
        4. Create new pending forms with new tokens
        5. Update patient timestamp
        6. Commit transaction
        
        Args:
            form_ids: List of form result IDs to resend (typically one cancelled form)
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success: bool, result_data: Dict, error_message: str)
            - success: True if forms resent successfully
            - result_data: Dictionary with resent_count, form_tokens, resent_forms, patient info
            - error_message: Empty string on success, error message on failure
            
        Note:
            This operation is atomic - all deletions and creations happen in
            a single transaction. If any step fails, the entire operation rolls back.
        """
        try:
            from app.models import UserResponse, OTPCode, ResultEmailLog
            import secrets
            
            resent_count = 0
            patient = None
            resent_forms = []
            form_tokens = []
            forms_to_delete = []  # Collect IDs and names before deletion
            
            # --------------------------------------------------------------------
            # STEP 1: Fetch the cancelled forms and collect info before deletion
            # --------------------------------------------------------------------
            for form_id in form_ids:
                form_result = db.session.get(FormResult, form_id)
                
                if not form_result:
                    continue
                    
                # Validate ownership
                if str(form_result.professional_id) != str(professional_id):
                    continue
                    
                # Only resend cancelled forms
                if form_result.submission_status != 'cancelled':
                    continue
                
                # Get patient (only need to fetch once)
                if patient is None:
                    patient = db.session.get(Patient, form_result.patient_id)
                    if not patient:
                        return False, {}, 'Paciente não encontrado.'
                
                # Collect form info for recreation
                forms_to_delete.append({
                    'id': form_result.id,
                    'form_name': form_result.form_name,
                    'user_identifier': form_result.user_identifier,
                    'share_id': form_result.share_id,
                    'form_token': form_result.form_token
                })
            
            if not forms_to_delete:
                return False, {}, 'Nenhum formulário cancelado encontrado para reenvio.'
            
            # --------------------------------------------------------------------
            # STEP 2: Delete the cancelled forms and their related data
            # --------------------------------------------------------------------
            for form_info in forms_to_delete:
                form_id = form_info['id']
                form_name = form_info['form_name']
                user_identifier = form_info['user_identifier']
                share_id = form_info['share_id']
                
                logger.info(f"RESEND: Deleting cancelled form {form_name} (ID: {form_id})")
                
                # Delete related UserResponse records
                deleted_responses = UserResponse.query.filter_by(
                    user_identifier=user_identifier,
                    form_name=form_name,
                    professional_id=str(professional_id),
                    form_token=form_info['form_token']
                ).delete()
                logger.info(f"RESEND: Deleted {deleted_responses} UserResponse records")
                
                # Delete related OTP codes
                if share_id:
                    deleted_otps = OTPCode.query.filter_by(share_id=share_id).delete()
                    logger.info(f"RESEND: Deleted {deleted_otps} OTP codes")
                
                # Delete related email logs
                deleted_emails = ResultEmailLog.query.filter_by(result_id=form_id).delete()
                logger.info(f"RESEND: Deleted {deleted_emails} email logs")
                
                # Delete the FormResult itself - get the object first to ensure it exists
                form_to_delete = FormResult.query.filter_by(id=form_id).first()
                if form_to_delete:
                    db.session.delete(form_to_delete)
                    logger.info(f"RESEND: Marked FormResult {form_id} for deletion")
                else:
                    logger.error(f"RESEND: FormResult {form_id} NOT FOUND in database!")
            
            # --------------------------------------------------------------------
            # STEP 3: Create NEW pending forms with new IDs and tokens
            # --------------------------------------------------------------------
            # Note: We delete and create in the same transaction for atomicity
            current_time = TimeService.get_current_utc()
            
            for form_info in forms_to_delete:
                form_name = form_info['form_name']
                form_token = secrets.token_urlsafe(16)
                
                new_form_result = FormResult(
                    form_name=form_name,
                    user_identifier=patient.email,
                    professional_id=str(professional_id),
                    patient_id=patient.id,
                    submission_status='pending',
                    created_at=current_time,
                    form_token=form_token
                )
                db.session.add(new_form_result)
                db.session.flush()  # Flush to get the new ID
                
                resent_count += 1
                form_tokens.append(form_token)
                resent_forms.append({
                    'id': new_form_result.id,
                    'form_name': form_name,
                    'form_token': form_token
                })
                
                logger.info(f"RESEND: Created NEW pending form {form_name} (ID: {new_form_result.id})")
            
            # --------------------------------------------------------------------
            # STEP 4: Update patient timestamp and commit all changes
            # --------------------------------------------------------------------
            patient.last_form_sent = TimeService.get_current_utc()
            db.session.commit()
            
            logger.info(f"RESEND: Successfully resent {resent_count} forms for patient {patient.id}")
            
            result_data = {
                'resent_count': resent_count,
                'form_tokens': form_tokens,
                'resent_forms': resent_forms,
                'patient_name': patient.name,
                'patient_email': patient.email
            }
            return True, result_data, ""
                
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error resending forms: {str(e)}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            return False, {}, UNEXPECTED_ERROR
    
    # ========================================================================
    # SECTION 4: CANCEL FORMS
    # ========================================================================
    
    def cancel_forms(self, form_ids: List[int], professional_id: int) -> Tuple[bool, Dict, str]:
        """
        Cancel multiple forms by changing their status from 'pending' to 'cancelled'.
        
        This method validates ownership and form status before cancelling.
        Only pending forms can be cancelled. Forms that are already completed,
        cancelled, or expired are skipped with appropriate error messages.
        
        Workflow:
        1. Validate each form exists and belongs to the professional
        2. Check if form is in 'pending' status
        3. Update status to 'cancelled'
        4. Commit transaction
        5. Return detailed results
        
        Args:
            form_ids: List of form result IDs to cancel
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success: bool, result_data: Dict, error_message: str)
            - success: True if at least one form was cancelled
            - result_data: Dictionary with cancelled_count and cancelled_forms list
            - error_message: Empty string on success, detailed error message if none cancelled
            
        Note:
            This method provides detailed error messages in Portuguese for forms
            that couldn't be cancelled (not found, wrong owner, not pending).
        """
        try:
            cancelled_count = 0
            cancelled_forms = []
            not_found = []
            wrong_owner = []
            not_pending = []
            
            # --------------------------------------------------------------------
            # STEP 1: Process each form ID
            # --------------------------------------------------------------------
            for form_id in form_ids:
                form_result = db.session.get(FormResult, form_id)
                
                # Track forms that don't exist
                if not form_result:
                    not_found.append(form_id)
                    continue
                
                # Track forms that don't belong to this professional
                if str(form_result.professional_id) != str(professional_id):
                    wrong_owner.append(form_id)
                    continue
                
                # Only cancel pending forms
                if form_result.submission_status == 'pending':
                    form_result.submission_status = 'cancelled'
                    cancelled_count += 1
                    cancelled_forms.append({
                        'id': form_result.id,
                        'form_name': form_result.form_name
                    })
                else:
                    # Track forms that aren't pending
                    not_pending.append({
                        'id': form_result.id,
                        'status': form_result.submission_status
                    })
            
            # --------------------------------------------------------------------
            # STEP 2: Commit if any forms were cancelled
            # --------------------------------------------------------------------
            if cancelled_count > 0:
                db.session.commit()
                logger.info(f"Cancelled {cancelled_count} forms for professional {professional_id}")
                
                result_data = {
                    'cancelled_count': cancelled_count,
                    'cancelled_forms': cancelled_forms
                }
                return True, result_data, ""
            else:
                # --------------------------------------------------------------------
                # STEP 3: Build detailed error message if nothing was cancelled
                # --------------------------------------------------------------------
                error_parts = []
                if not_found:
                    error_parts.append(f"{len(not_found)} formulário(s) não encontrado(s)")
                if wrong_owner:
                    error_parts.append(f"{len(wrong_owner)} formulário(s) não pertence(m) a você")
                if not_pending:
                    statuses = [f['status'] for f in not_pending]
                    unique_statuses = set(statuses)
                    status_list = ', '.join(unique_statuses)
                    error_parts.append(f"{len(not_pending)} formulário(s) não está(ão) pendente(s) (status: {status_list})")
                
                error_msg = "Nenhum formulário pôde ser cancelado. " + ". ".join(error_parts) if error_parts else 'Nenhum formulário encontrado para cancelar.'
                return False, {}, error_msg
                
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error cancelling forms: {str(e)}")
            return False, {}, UNEXPECTED_ERROR
    
    # ========================================================================
    # SECTION 5: DELETE FORMS
    # ========================================================================
    
    def delete_forms(self, form_ids: List[int], professional_id: int, is_admin: bool = False) -> Tuple[bool, Dict, str]:
        """
        Delete forms - permanently removes records and cleans up related data.
        
        This method permanently deletes FormResult records and all related data:
        - UserResponse records (form answers)
        - OTPCode records (one-time passwords)
        - ResultEmailLog records (email sending history)
        
        Unlike cancel_forms, this operation is irreversible. Use with caution.
        
        Workflow:
        1. Validate ownership (or admin status)
        2. Delete related data for each form
        3. Delete FormResult record
        4. Track deletion statistics
        5. Commit transaction
        
        Args:
            form_ids: List of form result IDs to delete
            professional_id: The professional's database ID
            is_admin: Whether the user is an admin (can delete any form)
            
        Returns:
            Tuple of (success: bool, result_data: Dict, error_message: str)
            - success: True if at least one form was deleted
            - result_data: Dictionary with deletion statistics (completed_count,
                          pending_cancelled_count, total_count, deleted_forms)
            - error_message: Empty string on success, error message on failure
            
        Note:
            This method tracks whether deleted forms were completed or
            pending/cancelled for reporting purposes.
        """
        try:
            from app.models import UserResponse, OTPCode, ResultEmailLog
            
            deleted_info = {
                'completed_count': 0,
                'pending_cancelled_count': 0,
                'total_count': 0,
                'deleted_forms': []
            }
            
            # --------------------------------------------------------------------
            # STEP 1: Process each form ID
            # --------------------------------------------------------------------
            for form_id in form_ids:
                form_result = db.session.get(FormResult, form_id)
                
                # Validate ownership (or admin status)
                if form_result and (str(form_result.professional_id) == str(professional_id) or is_admin):
                    
                    # Track the status before deletion (for reporting)
                    if form_result.submission_status == 'completed':
                        deleted_info['completed_count'] += 1
                    else:
                        deleted_info['pending_cancelled_count'] += 1
                    deleted_info['total_count'] += 1
                    deleted_info['deleted_forms'].append({
                        'id': form_result.id,
                        'form_name': form_result.form_name,
                        'status': form_result.submission_status
                    })
                    
                    # --------------------------------------------------------------------
                    # STEP 2: Delete related UserResponse records
                    # --------------------------------------------------------------------
                    UserResponse.query.filter_by(
                        user_identifier=form_result.user_identifier,
                        form_name=form_result.form_name,
                        professional_id=form_result.professional_id,
                        form_token=form_result.form_token
                    ).delete()
                    
                    # --------------------------------------------------------------------
                    # STEP 3: Delete related OTP codes
                    # --------------------------------------------------------------------
                    if form_result.share_id:
                        OTPCode.query.filter_by(share_id=form_result.share_id).delete()
                    
                    # --------------------------------------------------------------------
                    # STEP 4: Delete related email logs
                    # --------------------------------------------------------------------
                    ResultEmailLog.query.filter_by(result_id=form_id).delete()
                    
                    # --------------------------------------------------------------------
                    # STEP 5: Delete the form result itself
                    # --------------------------------------------------------------------
                    db.session.delete(form_result)
                    
            # --------------------------------------------------------------------
            # STEP 6: Commit if any forms were deleted
            # --------------------------------------------------------------------
            if deleted_info['total_count'] > 0:
                db.session.commit()
                logger.info(f"Deleted {deleted_info['total_count']} forms for professional {professional_id}")
                
                return True, deleted_info, ""
            else:
                return False, {}, 'Nenhum formulário encontrado para excluir.'
                
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error deleting forms: {str(e)}")
            return False, {}, UNEXPECTED_ERROR
    
    # ========================================================================
    # SECTION 6: EXPIRE AND CLEANUP OLD FORMS
    # ========================================================================
    
    def expire_old_forms(self, hours: Optional[int] = None) -> Tuple[bool, int, str]:
        """
        Cancel old forms (pending + incorrectly completed forms) based on age.
        
        This method is typically called by a scheduled task to automatically
        expire forms that are too old. It handles two scenarios:
        1. Normal expiration: Pending forms older than the cutoff time
        2. Data integrity: Completed forms with no UserResponse records
           (incorrectly marked as completed)
        
        Workflow:
        1. Calculate cutoff time (now - hours)
        2. Cancel pending forms older than cutoff
        3. Cancel incorrectly completed forms (no UserResponse data)
        4. Commit transaction
        5. Return statistics
        
        Args:
            hours: Number of hours after which forms are cancelled.
                   If None, uses FORM_LINK_EXPIRATION_HOURS from config
                   (default: 168 = 7 days)
            
        Returns:
            Tuple of (success: bool, cancelled_count: int, error_message: str)
            - success: True if operation completed successfully
            - cancelled_count: Total number of forms cancelled
            - error_message: Empty string on success, error message on failure
            
        Note:
            The incorrectly completed form check ensures data integrity by
            catching forms that were marked completed without saving answers.
            Database is the source of truth - if no UserResponse records exist,
            the form is considered invalid.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Calculate cutoff time
            # --------------------------------------------------------------------
            # Use config value if hours not provided
            if hours is None:
                hours = current_app.config.get('FORM_LINK_EXPIRATION_HOURS', 168)
            
            cutoff_time = TimeService.get_current_utc() - timedelta(hours=hours)
            
            # --------------------------------------------------------------------
            # STEP 2: Cancel pending forms (normal expiration)
            # --------------------------------------------------------------------
            pending_count = self._cancel_pending_forms(cutoff_time)
            
            # --------------------------------------------------------------------
            # STEP 3: Cancel incorrectly completed forms (cleanup/safety)
            # --------------------------------------------------------------------
            incorrect_count = self._cancel_incorrectly_completed_forms(cutoff_time)
            
            # --------------------------------------------------------------------
            # STEP 4: Commit transaction
            # --------------------------------------------------------------------
            db.session.commit()
            
            total_cancelled = pending_count + incorrect_count
            
            # Log warning if incorrectly completed forms were found
            if incorrect_count > 0:
                logger.warning(f"Fixed {incorrect_count} incorrectly completed forms (no UserResponse data)")
            
            logger.info(f"Cancelled {total_cancelled} forms: {pending_count} pending, {incorrect_count} incorrectly completed")
            return True, total_cancelled, ""
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error cancelling old forms: {str(e)}")
            return False, 0, str(e)
    
    def _normalize_cutoff_time(self, cutoff_time):
        """
        Normalize cutoff_time to naive datetime for database comparison.
        
        This helper method ensures timezone-aware datetimes are converted to
        naive UTC datetimes for consistent database queries. The database stores
        datetimes as naive UTC.
        
        Args:
            cutoff_time: Datetime object (timezone-aware or naive)
            
        Returns:
            Naive UTC datetime object
        """
        return TimeService.to_naive_utc(cutoff_time)
    
    def _cancel_pending_forms(self, cutoff_time) -> int:
        """
        Cancel pending forms older than cutoff (single responsibility method).
        
        This helper method handles the normal expiration workflow: find all
        pending forms created before the cutoff time and mark them as cancelled.
        
        Args:
            cutoff_time: Datetime cutoff (forms older than this are cancelled)
            
        Returns:
            Number of forms cancelled
        """
        cutoff_time_naive = self._normalize_cutoff_time(cutoff_time)
        expired_forms = FormResult.query.filter(
            FormResult.submission_status == 'pending',
            FormResult.created_at < cutoff_time_naive
        ).all()
        
        for form in expired_forms:
            form.submission_status = 'cancelled'
        
        return len(expired_forms)
    
    def _cancel_incorrectly_completed_forms(self, cutoff_time) -> int:
        """
        Cancel completed forms that have no UserResponse records (cleanup).
        
        This helper method ensures data integrity by catching forms that were
        incorrectly marked as completed without saving answers to the database.
        Database is the source of truth - if no UserResponse records exist,
        the form is considered invalid and is cancelled.
        
        Args:
            cutoff_time: Datetime cutoff (only check forms older than this)
            
        Returns:
            Number of incorrectly completed forms cancelled
            
        Note:
            This is a safety mechanism to catch data integrity issues. Forms
            should never be marked completed without UserResponse records.
        """
        from app.models import UserResponse
        
        cutoff_time_naive = self._normalize_cutoff_time(cutoff_time)
        old_completed = FormResult.query.filter(
            FormResult.submission_status == 'completed',
            FormResult.created_at < cutoff_time_naive
        ).all()
        
        incorrectly_completed = 0
        
        for form in old_completed:
            # Check if UserResponse records exist (database validation)
            query = UserResponse.query.filter_by(
                user_identifier=form.user_identifier,
                form_name=form.form_name,
                professional_id=form.professional_id
            )
            
            # If form has a token, filter by token for more precise matching
            if form.form_token:
                query = query.filter_by(form_token=form.form_token)
            
            # If no UserResponse records, this form is incorrectly completed
            if query.count() == 0:
                form.submission_status = 'cancelled'
                incorrectly_completed += 1
                logger.warning(
                    f"Form {form.id} ({form.form_name}) marked completed but has no UserResponse records - cancelling"
                )
        
        return incorrectly_completed
    
    def cleanup_expired_forms(self, hours: int = 48) -> Tuple[bool, int, str]:
        """
        Convert expired forms to cancelled status after specified hours.
        
        This method handles forms that are in 'expired' status and converts
        them to 'cancelled' status after a grace period. This is typically
        called by a scheduled task.
        
        Workflow:
        1. Calculate cutoff time (now - hours)
        2. Find expired forms older than cutoff
        3. Convert status from 'expired' to 'cancelled'
        4. Commit transaction
        
        Args:
            hours: Number of hours after which expired forms become cancelled
                   (default: 48 hours)
            
        Returns:
            Tuple of (success: bool, converted_count: int, error_message: str)
            - success: True if operation completed successfully
            - converted_count: Number of forms converted to cancelled
            - error_message: Empty string on success, error message on failure
            
        Note:
            This is different from expire_old_forms which cancels pending forms.
            This method converts already-expired forms to cancelled status.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Calculate cutoff time
            # --------------------------------------------------------------------
            cutoff_time = TimeService.get_current_utc() - timedelta(hours=hours)
            cutoff_time_naive = self._normalize_cutoff_time(cutoff_time)
            
            # --------------------------------------------------------------------
            # STEP 2: Find expired forms older than cutoff
            # --------------------------------------------------------------------
            expired_forms = FormResult.query.filter(
                FormResult.submission_status == 'expired',
                FormResult.created_at < cutoff_time_naive
            ).all()
            
            # --------------------------------------------------------------------
            # STEP 3: Convert status to cancelled
            # --------------------------------------------------------------------
            for form in expired_forms:
                form.submission_status = 'cancelled'
            
            # --------------------------------------------------------------------
            # STEP 4: Commit transaction
            # --------------------------------------------------------------------
            db.session.commit()
            logger.info(f"Converted {len(expired_forms)} expired forms to cancelled")
            return True, len(expired_forms), ""
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error cleaning up expired forms: {str(e)}")
            return False, 0, str(e)

    def delete_old_cancelled_forms(self, hours: int = 48) -> Tuple[bool, int, str]:
        """
        Delete cancelled forms older than specified hours.
        
        This method permanently deletes cancelled forms and all related data
        after a grace period. This is typically called by a scheduled task
        to clean up old cancelled forms and free up database space.
        
        Related data deleted:
        - UserResponse records (form answers)
        - OTPCode records (one-time passwords)
        - ResultEmailLog records (email sending history)
        - FormResult record itself
        
        Workflow:
        1. Calculate cutoff time (now - hours)
        2. Find cancelled forms older than cutoff
        3. Delete related data for each form
        4. Delete FormResult records
        5. Commit transaction
        
        Args:
            hours: Number of hours after which cancelled forms are deleted
                   (default: 48 hours)

        Returns:
            Tuple of (success: bool, deleted_count: int, error_message: str)
            - success: True if operation completed successfully
            - deleted_count: Number of forms deleted
            - error_message: Empty string on success, error message on failure
            
        Note:
            This is a permanent deletion operation. Use with caution.
            Only cancelled forms are deleted (not pending or completed).
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Calculate cutoff time
            # --------------------------------------------------------------------
            cutoff_time = TimeService.get_current_utc() - timedelta(hours=hours)

            from app.models import FormResult
            from app.models import User
            from app.models import Patient
            from app.models import ResultEmailLog
            from app.models import OTPCode
            from app.models import UserResponse

            # --------------------------------------------------------------------
            # STEP 2: Normalize cutoff time for database comparison
            # --------------------------------------------------------------------
            # Handle timezone-naive datetimes in database by normalizing cutoff_time
            cutoff_time_naive = self._normalize_cutoff_time(cutoff_time)
            
            # --------------------------------------------------------------------
            # STEP 3: Find cancelled forms older than cutoff
            # --------------------------------------------------------------------
            old_cancelled = FormResult.query.filter(
                FormResult.submission_status == 'cancelled',
                FormResult.created_at < cutoff_time_naive
            ).all()

            deleted_count = 0
            
            # --------------------------------------------------------------------
            # STEP 4: Delete related data and form records
            # --------------------------------------------------------------------
            for form_result in old_cancelled:
                # Delete related UserResponse records
                UserResponse.query.filter_by(
                    user_identifier=form_result.user_identifier,
                    form_name=form_result.form_name,
                    professional_id=form_result.professional_id,
                    form_token=form_result.form_token
                ).delete()

                # Delete related OTP codes
                if getattr(form_result, 'share_id', None):
                    OTPCode.query.filter_by(share_id=form_result.share_id).delete()

                # Delete related email logs
                ResultEmailLog.query.filter_by(result_id=form_result.id).delete()

                # Delete the form result itself
                db.session.delete(form_result)
                deleted_count += 1

            # --------------------------------------------------------------------
            # STEP 5: Commit transaction
            # --------------------------------------------------------------------
            if deleted_count > 0:
                db.session.commit()
                logger.info(f"Deleted {deleted_count} old cancelled forms (>{hours}h)")
            else:
                logger.debug("No old cancelled forms to delete")

            return True, deleted_count, ""

        except Exception as e:
            db.session.rollback()
            logger.error(f"Error deleting old cancelled forms: {str(e)}")
            return False, 0, str(e)
    
    # ========================================================================
    # SECTION 7: GET FORMS AND PROGRESS
    # ========================================================================
    
    def get_patient_forms(self, patient_id: int) -> Dict[str, List[Dict]]:
        """
        Get all forms for a patient organized by status.
        
        This method retrieves all FormResult records for a patient and organizes
        them by submission status (pending, completed, cancelled, expired).
        Each form includes its ID, form_name, form_token, and created_at timestamp.
        
        NOTE: This method is NOT cached because form data changes frequently
        (pending → completed, forms created/cancelled). Caching could lead to
        stale data showing wrong form statuses.
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            Dict with keys: 'pending', 'completed', 'cancelled', 'expired'
            Each value is a list of form instance dictionaries:
            [
                {
                    'id': form_result.id,
                    'form_name': 'form1',
                    'form_token': 'token_string',
                    'created_at': datetime object
                },
                ...
            ]
            Returns empty lists for each status if patient not found or on error.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Validate patient exists
            # --------------------------------------------------------------------
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return {'pending': [], 'completed': [], 'cancelled': [], 'expired': []}
            
            # --------------------------------------------------------------------
            # STEP 2: Get all forms for patient and organize by status
            # --------------------------------------------------------------------
            forms = patient.form_results.all()
            return {
                'pending': [{'id': f.id, 'form_name': f.form_name, 'form_token': f.form_token, 'created_at': f.created_at} for f in forms if f.submission_status == 'pending'],
                'completed': [{'id': f.id, 'form_name': f.form_name, 'form_token': f.form_token, 'created_at': f.created_at} for f in forms if f.submission_status == 'completed'],
                'cancelled': [{'id': f.id, 'form_name': f.form_name, 'form_token': f.form_token, 'created_at': f.created_at} for f in forms if f.submission_status == 'cancelled'],
                'expired': [{'id': f.id, 'form_name': f.form_name, 'form_token': f.form_token, 'created_at': f.created_at} for f in forms if f.submission_status == 'expired']
            }
            
        except Exception as e:
            logger.error(f"Error getting forms for patient {patient_id}: {str(e)}")
            return {'pending': [], 'completed': [], 'cancelled': [], 'expired': []}
    
    def get_patient_form_names(self, patient_id: int) -> Dict[str, List[str]]:
        """
        Get form names for a patient organized by status (for backward compatibility).
        
        This method is a convenience wrapper around get_patient_forms that
        returns only form names instead of full form dictionaries. It's kept
        for backward compatibility with existing code.
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            Dict with keys: 'pending', 'completed', 'cancelled', 'expired'
            Each value is a list of form names (e.g., ['form1', 'form2'])
        """
        try:
            forms = self.get_patient_forms(patient_id)
            return {
                'pending': [f['form_name'] for f in forms['pending']],
                'completed': [f['form_name'] for f in forms['completed']],
                'cancelled': [f['form_name'] for f in forms['cancelled']],
                'expired': [f['form_name'] for f in forms['expired']]
            }
        except Exception as e:
            logger.error(f"Error getting form names for patient {patient_id}: {str(e)}")
            return {'pending': [], 'completed': [], 'cancelled': [], 'expired': []}

    def mark_form_completed(self, patient_id: int, form_name: str, form_token: str = None) -> bool:
        """
        Mark a specific form instance as completed for a patient.
        
        This method updates a FormResult's submission_status from 'pending'
        to 'completed'. It supports lookup by form_token (preferred) or by
        patient_id + form_name (backward compatibility).
        
        Workflow:
        1. Find form by token (if provided) or by patient_id + form_name
        2. Verify form is in 'pending' status
        3. Update status to 'completed'
        4. Commit transaction
        
        Args:
            patient_id: The patient's database ID
            form_name: The form name to mark as completed
            form_token: The specific form instance token (optional, for backward compatibility)
            
        Returns:
            True if successful, False otherwise
            
        Note:
            Using form_token is preferred as it uniquely identifies a specific
            form instance. The patient_id + form_name fallback may match
            multiple instances if not used carefully.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Find form by token (preferred) or by patient_id + form_name
            # --------------------------------------------------------------------
            if form_token:
                # If form_token is provided, mark the specific form instance
                form_result = FormResult.query.filter_by(
                    form_token=form_token,
                    submission_status='pending'
                ).first()
            else:
                # Fallback: Find the most recent pending form (for backward compatibility)
                form_result = FormResult.query.filter_by(
                    patient_id=patient_id,
                    form_name=form_name,
                    submission_status='pending'
                ).order_by(FormResult.created_at.desc()).first()
            
            # --------------------------------------------------------------------
            # STEP 2: Update status if form found
            # --------------------------------------------------------------------
            if form_result:
                form_result.submission_status = 'completed'
                db.session.commit()
                logger.info(f"Marked form instance {form_token or form_name} as completed for patient {patient_id}")
                return True
            else:
                logger.warning(f"No pending form result found for patient {patient_id}, form {form_name}, token {form_token}")
                return False
                
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error marking form {form_name} as completed for patient {patient_id}: {str(e)}")
            return False
    
    def get_next_form(self, patient_id: int, current_form_name: str = None) -> Optional[str]:
        """
        Get the next pending form for a patient.
        
        Args:
            patient_id: The patient's database ID
            current_form_name: The current form name (optional)
            
        Returns:
            The next form name or None if no pending forms
        """
        try:
            forms = self.get_patient_forms(patient_id)
            pending_forms = forms['pending']
            
            if not pending_forms:
                return None
            
            # If current form is specified, find the next one in sequence
            if current_form_name:
                form_order = ['form1', 'form2', 'form3', 'form4']
                try:
                    current_index = form_order.index(current_form_name)
                    # Find the next form in the sequence that is pending
                    for i in range(current_index + 1, len(form_order)):
                        for pending_form in pending_forms:
                            if pending_form['form_name'] == form_order[i]:
                                return pending_form['form_name']
                except ValueError:
                    pass
            
            # Return the first pending form
            return pending_forms[0]['form_name'] if pending_forms else None
            
        except Exception as e:
            logger.error(f"Error getting next form for patient {patient_id}: {str(e)}")
            return None
    
    def get_next_professional_form(self, professional_id: int, current_form_name: str = None) -> Optional[str]:
        """
        Get the next pending form for a professional self-evaluation.
        
        This method determines which form should be shown next after completing
        the current form for self-evaluations.
        
        Logic:
        - If current_form_name is provided, finds the next form in sequence
          (form1 → form2 → form3 → form4)
        - If no current form, returns the first pending form
        - Returns None if no pending forms exist
        
        Args:
            professional_id: The professional's database ID
            current_form_name: The current form name (optional)
            
        Returns:
            The next form name (e.g., 'form2') or None if no pending forms
            
        Note:
            Form sequence order is: form1 → form2 → form3 → form4
            This method respects this sequence when determining the next form.
        """
        try:
            # Get pending self-evaluation forms
            pending_forms_result = self.query_self_evaluation_forms(
                professional_id=professional_id,
                form_names=None,  # Get all forms
                statuses=['pending'],
                order_by_created_desc=False  # Order doesn't matter here
            )
            pending_forms = [{'form_name': f.form_name} for f in pending_forms_result]
            
            if not pending_forms:
                return None
            
            # If current form is specified, find the next one in sequence
            if current_form_name:
                form_order = ['form1', 'form2', 'form3', 'form4']
                try:
                    current_index = form_order.index(current_form_name)
                    # Find the next form in the sequence that is pending
                    for i in range(current_index + 1, len(form_order)):
                        for pending_form in pending_forms:
                            if pending_form['form_name'] == form_order[i]:
                                return pending_form['form_name']
                except ValueError:
                    # Current form not in sequence, fall through to return first pending
                    pass
            
            # Return the first pending form
            return pending_forms[0]['form_name'] if pending_forms else None
            
        except Exception as e:
            logger.error(f"Error getting next professional form for professional_id={professional_id}: {str(e)}")
            return None
    
    def get_current_active_form(self, patient_id: int, professional_id: int) -> Optional[str]:
        """
        Determine which form the patient should be working on currently.
        
        This method focuses on form lifecycle logic only. It determines the
        active form based on:
        1. If only one pending form exists, return it
        2. If multiple pending forms exist, return the first one in sequence
           (form1 → form2 → form3 → form4) that hasn't been completed
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            str: The form name the patient should be working on, or None if all completed
            
        Note:
            This method does not consider session state. For session-aware
            active form determination, use FormService.get_session_aware_active_form.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Get pending forms
            # --------------------------------------------------------------------
            forms = self.get_patient_forms(patient_id)
            pending_forms = forms['pending']
            
            if not pending_forms:
                return None
            
            # --------------------------------------------------------------------
            # STEP 2: If only one pending form, return it
            # --------------------------------------------------------------------
            if len(pending_forms) == 1:
                return pending_forms[0]['form_name']
            
            # --------------------------------------------------------------------
            # STEP 3: For multiple forms, determine which one should be next based on form sequence
            # --------------------------------------------------------------------
            form_order = ['form1', 'form2', 'form3', 'form4']
            completed_forms = forms['completed']
            
            # Find the first pending form that comes after the last completed form
            for form_name in form_order:
                if form_name in [f['form_name'] for f in pending_forms]:
                    # This form is pending and should be the next one to work on
                    logger.info(f"Returning {form_name} as next form in sequence")
                    return form_name
            
            # --------------------------------------------------------------------
            # STEP 4: Fallback: return the first pending form
            # --------------------------------------------------------------------
            logger.info(f"Fallback: returning first pending form {pending_forms[0]['form_name']}")
            return pending_forms[0]['form_name']
            
        except Exception as e:
            logger.error(f"Error getting current active form for patient {patient_id}: {str(e)}")
            return None
    
    def get_form_progress(self, patient_id: int) -> Dict[str, int]:
        """
        Get form progress for a patient.
        
        This method calculates and returns counts of forms by status for a patient.
        It provides a summary view of the patient's form completion progress.
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            Dict with 'total', 'completed', 'pending', 'cancelled', 'expired' counts:
            {
                'total': 4,
                'completed': 2,
                'pending': 1,
                'cancelled': 1,
                'expired': 0
            }
        """
        try:
            forms = self.get_patient_forms(patient_id)
            
            return {
                'total': len(forms['completed']) + len(forms['pending']) + len(forms['cancelled']) + len(forms['expired']),
                'completed': len(forms['completed']),
                'pending': len(forms['pending']),
                'cancelled': len(forms['cancelled']),
                'expired': len(forms['expired'])
            }
            
        except Exception as e:
            logger.error(f"Error getting form progress for patient {patient_id}: {str(e)}")
            return {'total': 0, 'completed': 0, 'pending': 0, 'cancelled': 0, 'expired': 0}
    
    def get_session_progress(self, patient_id: int, current_form_token: str) -> Dict[str, int]:
        """
        Calculate progress for the current form session.
        
        A "session" includes:
        - All forms from the current batch (same created_at timestamp)
        - The next reachable pending form (if any exists from other batches)
        
        This provides a consistent user experience where the progress counter
        matches what the user will actually navigate through.
        
        Example:
            Batch 1: form1 (completed), form2 (pending)
            Batch 2: form3 (just completed) <- current
            
            Progress shown on form3 completion: "1/2"
            (1 completed in session, 2 total including form2 which will be shown next)
        
        Args:
            patient_id: Patient's database ID
            current_form_token: Token of the form just completed
            
        Returns:
            Dict with 'completed', 'total', 'remaining' counts for the session
        """
        try:
            from app.models import FormResult
            
            # 1. Find current form to get batch info
            current_form = FormResult.query.filter_by(
                form_token=current_form_token,
                patient_id=patient_id
            ).first()
            
            if not current_form:
                logger.warning(f"Current form not found for token {current_form_token}, using fallback")
                return {'completed': 1, 'total': 1, 'remaining': 0}
            
            # 2. Get all forms from current batch (same created_at and professional)
            batch_forms = FormResult.query.filter_by(
                patient_id=patient_id,
                professional_id=current_form.professional_id,
                created_at=current_form.created_at
            ).all()
            
            # 3. Check if there's a next form that will be shown to the user
            next_form_name = self.get_next_form(patient_id, current_form.form_name)
            
            # 4. If there's a next form, check if it's from a different batch
            next_form_in_session = None
            if next_form_name:
                # Get the pending form result for the next form
                next_form_result = FormResult.query.filter_by(
                    patient_id=patient_id,
                    form_name=next_form_name,
                    submission_status='pending'
                ).order_by(FormResult.created_at.desc()).first()
                
                # Check if it's from a different batch
                if next_form_result and next_form_result.created_at != current_form.created_at:
                    next_form_in_session = next_form_result
                    logger.info(f"Next form {next_form_name} is from different batch, including in session")
            
            # 5. Calculate session totals
            # Session = batch forms + next form from different batch (if exists)
            completed_in_batch = len([f for f in batch_forms if f.submission_status == 'completed'])
            total_in_batch = len(batch_forms)
            
            # Include next form from different batch in the total
            total_in_session = total_in_batch + (1 if next_form_in_session else 0)
            completed_in_session = completed_in_batch
            remaining_in_session = total_in_session - completed_in_session
            
            logger.info(
                f"Session progress for patient {patient_id}: "
                f"{completed_in_session}/{total_in_session} "
                f"(batch: {total_in_batch}, next from other batch: {1 if next_form_in_session else 0})"
            )
            
            return {
                'completed': completed_in_session,
                'total': total_in_session,
                'remaining': remaining_in_session
            }
            
        except Exception as e:
            logger.error(f"Error calculating session progress: {str(e)}")
            return {'completed': 1, 'total': 1, 'remaining': 0}
    
    def get_professional_session_progress(self, professional_id: int, current_form_token: str) -> Dict[str, int]:
        """
        Calculate progress for the current self-evaluation form session.
        
        A "session" includes:
        - All forms from the current batch (same created_at timestamp)
        - The next reachable pending form (if any exists from other batches)
        
        This provides a consistent user experience where the progress counter
        matches what the user will actually navigate through. For example, if
        a user completes form3 from batch 2, but form2 from batch 1 is still
        pending, the progress will include form2 in the total count.
        
        Example:
            Batch 1: form1 (completed), form2 (pending)
            Batch 2: form3 (just completed) <- current
            
            Progress shown on form3 completion: "1/2"
            (1 completed in session, 2 total including form2 which will be shown next)
        
        Workflow:
        1. Find current form to get batch info (created_at timestamp)
        2. Get all forms from current batch (same created_at)
        3. Check if there's a next form from a different batch
        4. Calculate session totals (batch forms + next form if different batch)
        
        Args:
            professional_id: Professional's database ID
            current_form_token: Token of the form just completed
            
        Returns:
            Dict with 'completed', 'total', 'remaining' counts for the session:
            {
                'completed': 1,
                'total': 2,
                'remaining': 1
            }
        """
        try:
            from app.models import FormResult
            
            # --------------------------------------------------------------------
            # STEP 1: Find current form to get batch info
            # --------------------------------------------------------------------
            # Try to find pending form first
            current_form = self.query_pending_form_by_token(
                form_token=current_form_token,
                professional_id=professional_id,
                patient_id=None  # Self-evaluations have patient_id = NULL
            )
            
            # If not found (form is completed), query regardless of status
            if not current_form:
                current_form = FormResult.query.filter_by(
                    form_token=current_form_token,
                    professional_id=str(professional_id),
                    patient_id=None
                ).first()
            
            if not current_form:
                logger.warning(f"Current form not found for token {current_form_token}, using fallback")
                return {'completed': 1, 'total': 1, 'remaining': 0}
            
            # --------------------------------------------------------------------
            # STEP 2: Get all forms from current batch (same created_at and professional)
            # --------------------------------------------------------------------
            all_self_eval_forms = self.query_self_evaluation_forms(
                professional_id=professional_id,
                form_names=None,
                statuses=None,  # Get all statuses for batch calculation
                order_by_created_desc=False
            )
            batch_forms = [f for f in all_self_eval_forms if f.created_at == current_form.created_at]
            
            # --------------------------------------------------------------------
            # STEP 3: Check if there's a next form that will be shown to the user
            # --------------------------------------------------------------------
            next_form_name = self.get_next_professional_form(professional_id, current_form.form_name)
            
            # --------------------------------------------------------------------
            # STEP 4: If there's a next form, check if it's from a different batch
            # --------------------------------------------------------------------
            next_form_in_session = None
            if next_form_name:
                # Get the pending form result for the next form
                next_form_result = self.query_pending_forms_for_next(
                    professional_id=professional_id,
                    form_name=next_form_name,
                    patient_id=None,  # Self-evaluations
                    order_by_created_desc=True
                )
                
                # Check if it's from a different batch
                if next_form_result and next_form_result.created_at != current_form.created_at:
                    next_form_in_session = next_form_result
                    logger.info(f"Next form {next_form_name} is from different batch, including in session")
            
            # --------------------------------------------------------------------
            # STEP 5: Calculate session totals
            # --------------------------------------------------------------------
            # Session = batch forms + next form from different batch (if exists)
            completed_in_batch = len([f for f in batch_forms if f.submission_status == 'completed'])
            total_in_batch = len(batch_forms)
            
            # Include next form from different batch in the total
            total_in_session = total_in_batch + (1 if next_form_in_session else 0)
            completed_in_session = completed_in_batch
            remaining_in_session = total_in_session - completed_in_session
            
            logger.info(
                f"Session progress for professional {professional_id}: "
                f"{completed_in_session}/{total_in_session} "
                f"(batch: {total_in_batch}, next from other batch: {1 if next_form_in_session else 0})"
            )
            
            return {
                'completed': completed_in_session,
                'total': total_in_session,
                'remaining': remaining_in_session
            }
            
        except Exception as e:
            logger.error(f"Error calculating professional session progress: {str(e)}")
            return {'completed': 1, 'total': 1, 'remaining': 0}
    
    # ========================================================================
    # SECTION 8: FORM ACCESS VALIDATION
    # ========================================================================
    
    def validate_form_access(self, patient_id: int, form_name: str) -> Tuple[bool, str]:
        """
        Validate if a patient can access a specific form.
        
        This method checks:
        1. Patient exists
        2. Form exists for this patient
        3. Form is in a valid state for access (pending)
        
        Args:
            patient_id: The patient's database ID
            form_name: The form name to validate access for
            
        Returns:
            Tuple of (is_valid: bool, error_message: str)
            - is_valid: True if patient can access the form
            - error_message: Empty string if valid, error message if invalid
            
        Note:
            Only pending forms can be accessed. Completed, cancelled, and
            expired forms return appropriate error messages.
        """
        try:
            # --------------------------------------------------------------------
            # STEP 1: Check if patient exists
            # --------------------------------------------------------------------
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return False, "Patient not found"
            
            # --------------------------------------------------------------------
            # STEP 2: Check if form exists for this patient
            # --------------------------------------------------------------------
            form_result = FormResult.query.filter_by(
                patient_id=patient_id,
                form_name=form_name
            ).first()
            
            if not form_result:
                return False, "Form not found for this patient"
            
            # --------------------------------------------------------------------
            # STEP 3: Check if form is in a valid state for access
            # --------------------------------------------------------------------
            if form_result.submission_status == 'completed':
                return False, "Form already completed"
            elif form_result.submission_status == 'cancelled':
                return False, "Form has been cancelled"
            elif form_result.submission_status == 'expired':
                return False, "Form has expired"
            elif form_result.submission_status == 'pending':
                return True, ""
            else:
                return False, "Form is in an invalid state"
                
        except Exception as e:
            logger.error(f"Error validating form access for patient {patient_id}, form {form_name}: {str(e)}")
            return False, "Internal error"
    
    def validate_form_instance_access(self, form_token: str) -> Tuple[bool, str, Optional[Dict]]:
        """
        Validate if a form instance can be accessed by its token.
        
        This method validates form access using the unique form_token. It handles:
        1. Token validation (form exists)
        2. Expiration check (failsafe for old pending forms)
        3. Status validation (pending forms can be accessed, completed forms
           can be accessed to show completion page, cancelled/expired cannot)
        
        Workflow:
        1. Find form by token
        2. If pending: check expiration (failsafe) and allow access
        3. If completed: allow access (for completion page)
        4. If cancelled/expired: deny access
        
        Args:
            form_token: The unique form instance token
            
        Returns:
            Tuple of (is_valid: bool, error_message: str, form_data: Dict)
            - is_valid: True if form can be accessed
            - error_message: Empty string if valid, error message if invalid
            - form_data: Dictionary with form information if valid, None if invalid:
              {
                  'form_name': 'form1',
                  'patient_id': 123,
                  'professional_id': '456',
                  'user_identifier': 'patient@example.com',
                  '_is_completed': True  # Only present if form is completed
              }
              
        Note:
            The _is_completed flag in form_data indicates the form is already
            completed, allowing handlers to redirect to completion page.
        """
        try:
            from app.models import FormResult
            
            # --------------------------------------------------------------------
            # STEP 1: Find form instance by token
            # --------------------------------------------------------------------
            form_result = FormResult.get_by_form_token(form_token)
            if not form_result:
                return False, "Link expirado ou inválido", None
            
            # --------------------------------------------------------------------
            # STEP 2: Check if form is pending (can be accessed)
            # --------------------------------------------------------------------
            if form_result.submission_status == 'pending':
                # Failsafe: if this pending form is older than expiration time, cancel it now
                try:
                    expiration_hours = current_app.config.get('FORM_LINK_EXPIRATION_HOURS', 168)
                    created_at = TimeService.to_naive_utc(form_result.created_at)
                    now = TimeService.to_naive_utc(TimeService.get_current_utc())
                    if created_at and (now - created_at) > timedelta(hours=expiration_hours):
                        form_result.submission_status = 'cancelled'
                        db.session.commit()
                        return False, "Link expirado ou inválido", None
                except Exception:
                    # If any error during time check, fall back to allowing access check below
                    pass
                
                form_data = {
                    'form_name': form_result.form_name,
                    'patient_id': form_result.patient_id,
                    'professional_id': form_result.professional_id,
                    'user_identifier': form_result.user_identifier
                }
                return True, "", form_data
            
            # --------------------------------------------------------------------
            # STEP 3: Form is completed - allow access so handler can redirect to completion page
            # --------------------------------------------------------------------
            if form_result.submission_status == 'completed':
                form_data = {
                    'form_name': form_result.form_name,
                    'patient_id': form_result.patient_id,
                    'professional_id': form_result.professional_id,
                    'user_identifier': form_result.user_identifier,
                    '_is_completed': True  # Flag for handler to check
                }
                return True, "", form_data
            elif form_result.submission_status == 'cancelled':
                return False, "Link expirado ou inválido", None
            else:
                return False, "Status do formulário inválido", None
            
        except Exception as e:
            logger.error(f"Error validating form instance access for token {form_token}: {str(e)}")
            return False, "Erro interno do sistema", None

    def validate_form_instance_access_for_completion(self, form_token: str) -> Tuple[bool, str, Optional[Dict]]:
        """
        Validate if a form instance can be accessed by its token for completion page.
        
        This method is specifically for validating access to the completion page.
        Only completed forms can access the completion page (same as patient flow).
        This prevents users from accessing the completion page for pending forms.
        
        Workflow:
        1. Find form by token
        2. Expire cached queries to ensure latest status
        3. Only allow completed forms
        4. Reject pending, cancelled, or expired forms
        
        Args:
            form_token: The unique form instance token
            
        Returns:
            Tuple of (is_valid: bool, error_message: str, form_data: Dict)
            - is_valid: True if form can access completion page
            - error_message: Empty string if valid, error message if invalid
            - form_data: Dictionary with form information if valid, None if invalid:
              {
                  'form_name': 'form1',
                  'patient_id': 123,
                  'professional_id': '456',
                  'user_identifier': 'patient@example.com',
                  '_is_completed': True
              }
              
        Note:
            In patient flow, completion page is only reached AFTER completing
            (via POST to /complete). This validation enforces that same rule.
        """
        try:
            from app.models import FormResult
            
            # --------------------------------------------------------------------
            # STEP 1: Find form instance by token
            # --------------------------------------------------------------------
            # Expire any cached queries to ensure we get the latest status
            db.session.expire_all()
            form_result = FormResult.get_by_form_token(form_token)
            if not form_result:
                return False, "Link expirado ou inválido", None
            
            logger.debug("Completion page validation: form_token=%s, status=%s", form_token[:8], form_result.submission_status)
            
            # --------------------------------------------------------------------
            # STEP 2: Only allow completed forms for completion page
            # --------------------------------------------------------------------
            # In patient flow, completion page is only reached AFTER completing (via POST to /complete)
            if form_result.submission_status == 'completed':
                # Form already completed - set flag for handler to detect
                form_data = {
                    'form_name': form_result.form_name,
                    'patient_id': form_result.patient_id,
                    'professional_id': form_result.professional_id,
                    'user_identifier': form_result.user_identifier,
                    '_is_completed': True  # Flag to indicate form is already done
                }
                return True, "", form_data
            
            # --------------------------------------------------------------------
            # STEP 3: Reject pending, cancelled, or expired forms
            # --------------------------------------------------------------------
            # Pending forms should not access completion page (same as patient flow)
            if form_result.submission_status == 'pending':
                return False, "Este formulário ainda não foi completado", None
            elif form_result.submission_status == 'cancelled':
                return False, "Link expirado ou inválido", None
            else:
                return False, "Status do formulário inválido", None
            
        except Exception as e:
            logger.error(f"Error validating form instance access for completion for token {form_token}: {str(e)}")
            return False, "Erro interno do sistema", None
    
    # ========================================================================
    # SECTION 9: SHARED QUERY HELPER METHODS
    # ========================================================================
    # These methods provide reusable query patterns used by DashboardService
    # and FormService to avoid code duplication.
    
    @staticmethod
    def query_self_evaluation_forms(
        professional_id: int,
        form_names: Optional[List[str]] = None,
        statuses: Optional[List[str]] = None,
        order_by_created_desc: bool = True
    ) -> List[FormResult]:
        """
        Query self-evaluation forms (where patient_id is NULL).
        
        This is a shared query pattern used across multiple services to avoid
        duplication. Self-evaluations are identified by patient_id being NULL.
        
        Args:
            professional_id: The professional's database ID
            form_names: Optional list of form names to filter by (e.g., ['form1', 'form2'])
            statuses: Optional list of statuses to filter by (e.g., ['pending', 'completed'])
                     If None, includes all statuses
            order_by_created_desc: If True, orders by created_at descending (newest first)
            
        Returns:
            List of FormResult objects matching the criteria
        """
        query = FormResult.query.filter(
            FormResult.professional_id == str(professional_id),
            FormResult.patient_id.is_(None)  # Self-evaluations only
        )
        
        # Apply optional filters
        if form_names:
            query = query.filter(FormResult.form_name.in_(form_names))
        
        if statuses:
            query = query.filter(FormResult.submission_status.in_(statuses))
        
        # Apply ordering
        if order_by_created_desc:
            query = query.order_by(FormResult.created_at.desc())
        
        return query.all()
    
    @staticmethod
    def query_pending_form_by_token(
        form_token: str,
        professional_id: Optional[int] = None,
        patient_id: Optional[int] = None
    ) -> Optional[FormResult]:
        """
        Query a pending form by its token, supporting both patient forms and self-evaluations.
        
        This is a shared query pattern used across multiple services to avoid duplication.
        
        Args:
            form_token: The unique form instance token
            professional_id: Optional professional ID for validation
            patient_id: Optional patient ID (None for self-evaluations)
            
        Returns:
            FormResult object if found and pending, None otherwise
        """
        query = FormResult.query.filter(
            FormResult.form_token == form_token,
            FormResult.submission_status == 'pending'
        )
        
        # Add patient_id filter if provided (for patient forms)
        if patient_id is not None:
            query = query.filter(FormResult.patient_id == patient_id)
        else:
            # For self-evaluations, patient_id must be NULL
            query = query.filter(FormResult.patient_id.is_(None))
        
        # Add professional_id validation if provided
        if professional_id is not None:
            query = query.filter(FormResult.professional_id == str(professional_id))
        
        return query.first()
    
    @staticmethod
    def query_pending_forms_for_next(
        professional_id: int,
        form_name: str,
        patient_id: Optional[int] = None,
        order_by_created_desc: bool = True
    ) -> Optional[FormResult]:
        """
        Query pending form for next form determination (used in completion flow).
        
        This is a shared query pattern used by FormService to find the next form
        to show after completion. Supports both patient forms and self-evaluations.
        
        Args:
            professional_id: The professional's database ID
            form_name: The form name to query for
            patient_id: Patient ID for patient forms, None for self-evaluations
            order_by_created_desc: If True, orders by created_at descending (newest first)
            
        Returns:
            FormResult object if found, None otherwise
        """
        query = FormResult.query.filter(
            FormResult.professional_id == str(professional_id),
            FormResult.form_name == form_name,
            FormResult.submission_status == 'pending'
        )
        
        # Add patient_id filter based on form type
        if patient_id is None:
            # Self-evaluation: patient_id must be NULL
            query = query.filter(FormResult.patient_id.is_(None))
        else:
            # Patient form: filter by patient_id
            query = query.filter(FormResult.patient_id == patient_id)
        
        # Apply ordering
        if order_by_created_desc:
            query = query.order_by(FormResult.created_at.desc())
        
        return query.first()
    
    @staticmethod
    def form_result_to_dict(form_result: FormResult, include_token: bool = True) -> Dict:
        """
        Convert FormResult object to dictionary format.
        
        This provides consistent serialization of FormResult objects across
        all services, avoiding duplication of conversion logic.
        
        Args:
            form_result: FormResult object to convert
            include_token: Whether to include form_token in the dictionary
            
        Returns:
            Dictionary with form result data:
            {
                'id': int,
                'form_name': str,
                'user_identifier': str,
                'professional_id': str,
                'submission_status': str,
                'created_at': datetime,
                'form_data': str,
                'result_data': str,
                'short_id': str,
                'form_token': str (if include_token=True)
            }
        """
        result_dict = {
            'id': form_result.id,
            'form_name': form_result.form_name,
            'user_identifier': form_result.user_identifier,
            'professional_id': form_result.professional_id,
            'submission_status': form_result.submission_status,
            'created_at': form_result.created_at,
            'form_data': form_result.form_data,
            'result_data': form_result.result_data,
            'short_id': form_result.short_id
        }
        
        if include_token:
            result_dict['form_token'] = form_result.form_token
        
        return result_dict
    
    # ========================================================================
    # SECTION 10: STATIC HELPER METHODS
    # ========================================================================
    
    @staticmethod
    def get_patient_form_state(patient_id: int, professional_id: int) -> Dict:
        """
        Get the current form state for a patient (static helper method).
        
        This method provides a comprehensive view of a patient's form state,
        including forms in progress, completed forms, current active form,
        progress statistics, and completion status.
        
        This is a static method for convenience, typically used by routes
        or other services that need a quick snapshot of patient form state.
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            Dict with form state information:
            {
                'forms_in_progress': ['form2', 'form3'],
                'forms_completed': ['form1'],
                'current_active_form': 'form2',
                'progress': {
                    'current': 1,
                    'total': 3,
                    'is_complete': False
                },
                'all_forms_completed': False
            }
            
        Note:
            This method creates a new FormStatusService instance internally.
            For better performance in loops, consider creating the service
            instance once and calling methods directly.
        """
        try:
            service = FormStatusService()
            forms = service.get_patient_forms(patient_id)
            
            # --------------------------------------------------------------------
            # STEP 1: Extract form names from each status
            # --------------------------------------------------------------------
            forms_in_progress = [f['form_name'] for f in forms['pending']]
            forms_completed = [f['form_name'] for f in forms['completed']]
            
            # --------------------------------------------------------------------
            # STEP 2: Get current active form
            # --------------------------------------------------------------------
            current_active_form = service.get_current_active_form(patient_id, professional_id)
            
            # --------------------------------------------------------------------
            # STEP 3: Get progress information
            # --------------------------------------------------------------------
            progress_data = service.get_form_progress(patient_id)
            
            # --------------------------------------------------------------------
            # STEP 4: Convert to the format expected by tests/consumers
            # --------------------------------------------------------------------
            progress = {
                'current': progress_data['completed'],
                'total': progress_data['total'],
                'is_complete': progress_data['completed'] == progress_data['total'] and progress_data['total'] > 0
            }
            
            # --------------------------------------------------------------------
            # STEP 5: Determine if all forms are completed
            # --------------------------------------------------------------------
            all_forms_completed = len(forms_in_progress) == 0 and len(forms_completed) > 0
            
            return {
                'forms_in_progress': forms_in_progress,
                'forms_completed': forms_completed,
                'current_active_form': current_active_form,
                'progress': progress,
                'all_forms_completed': all_forms_completed
            }
            
        except Exception as e:
            logger.error(f"Error getting form state for patient {patient_id}: {str(e)}")
            return {
                'forms_in_progress': [],
                'forms_completed': [],
                'current_active_form': None,
                'progress': {'current': 0, 'total': 0, 'is_complete': True},
                'all_forms_completed': True
            }
