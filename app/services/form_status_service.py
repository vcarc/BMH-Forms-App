"""
Form Status Service - Handles all form lifecycle operations.
"""

from typing import List, Dict, Tuple, Optional
from datetime import datetime, timedelta
from flask import current_app
from app.services.time_service import TimeService
import logging
from app.extensions import db, cache
from app.models import Patient, FormResult, User

logger = logging.getLogger(__name__)

class FormStatusService:
    """
    Service for handling all form status operations.
    
    This service encapsulates all business logic related to form lifecycle:
    - Creating forms for patients
    - Resending cancelled forms
    - Cancelling forms
    - Deleting forms
    - Expiring old forms
    - Cleaning up expired forms
    """
    
    VALID_FORM_NAMES = ['form1', 'form2', 'form3', 'form4']
    
    def create_forms_for_patient(self, patient_id: int, form_names: List[str], professional_id: int) -> Tuple[bool, List[str], str]:
        """
        Create new form results for a patient.
        If pending forms already exist for the same patient and form names, they will be cancelled and replaced.
        
        Args:
            patient_id: The patient's database ID
            form_names: List of form names to create
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success, form_tokens, error_message)
        """
        try:
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return False, [], f"Patient with ID {patient_id} not found"
            
            # Validate form names
            for form_name in form_names:
                if form_name not in self.VALID_FORM_NAMES:
                    return False, [], f"Invalid form name: {form_name}"
            
            # Delete existing pending forms for the same patient and form names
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
                    professional_id=existing_form.professional_id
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
            
            # Create form results with individual tokens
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
            
            # Update patient timestamp
            patient.last_form_sent = TimeService.get_current_utc()
            
            db.session.commit()
            logger.info(f"Created {len(form_names)} forms for patient {patient_id} (deleted {deleted_count} replaced forms)")
            
            return True, form_tokens, ""
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating forms for patient {patient_id}: {str(e)}")
            return False, [], str(e)
    
    def resend_cancelled_forms(self, form_ids: List[int], professional_id: int) -> Tuple[bool, Dict, str]:
        """
        Resend cancelled form(s) by deleting the cancelled record and creating a fresh new pending record.
        Simple: ONE cancelled form → delete it → create ONE new pending form.
        
        Args:
            form_ids: List of form result IDs to resend (typically one cancelled form)
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success, result_data, error_message)
        """
        try:
            from app.models import UserResponse, OTPCode, ResultEmailLog
            import secrets
            
            resent_count = 0
            patient = None
            resent_forms = []
            form_tokens = []
            forms_to_delete = []  # Collect IDs and names before deletion
            
            # Step 1: Fetch the cancelled forms and collect info before deletion
            for form_id in form_ids:
                form_result = db.session.get(FormResult, form_id)
                
                if not form_result:
                    continue
                    
                if str(form_result.professional_id) != str(professional_id):
                    continue
                    
                if form_result.submission_status != 'cancelled':
                    continue
                
                # Get patient
                if patient is None:
                    patient = db.session.get(Patient, form_result.patient_id)
                    if not patient:
                        return False, {}, "Patient not found"
                
                # Collect form info for recreation
                forms_to_delete.append({
                    'id': form_result.id,
                    'form_name': form_result.form_name,
                    'user_identifier': form_result.user_identifier,
                    'share_id': form_result.share_id
                })
            
            if not forms_to_delete:
                return False, {}, "No cancelled forms found to resend"
            
            # Step 2: Delete the cancelled forms and their related data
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
                    professional_id=str(professional_id)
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
            
            # Step 3: Create NEW pending forms with new IDs and tokens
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
                db.session.flush()
                
                resent_count += 1
                form_tokens.append(form_token)
                resent_forms.append({
                    'id': new_form_result.id,
                    'form_name': form_name,
                    'form_token': form_token
                })
                
                logger.info(f"RESEND: Created NEW pending form {form_name} (ID: {new_form_result.id})")
            
            # Update patient timestamp and commit all changes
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
            return False, {}, str(e)
    
    def cancel_forms(self, form_ids: List[int], professional_id: int) -> Tuple[bool, Dict, str]:
        """
        Cancel multiple forms.
        
        Args:
            form_ids: List of form result IDs to cancel
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success, result_data, error_message)
        """
        try:
            cancelled_count = 0
            cancelled_forms = []
            not_found = []
            wrong_owner = []
            not_pending = []
            
            for form_id in form_ids:
                form_result = db.session.get(FormResult, form_id)
                if not form_result:
                    not_found.append(form_id)
                    continue
                
                if str(form_result.professional_id) != str(professional_id):
                    wrong_owner.append(form_id)
                    continue
                
                if form_result.submission_status == 'pending':
                    form_result.submission_status = 'cancelled'
                    cancelled_count += 1
                    cancelled_forms.append({
                        'id': form_result.id,
                        'form_name': form_result.form_name
                    })
                else:
                    not_pending.append({
                        'id': form_result.id,
                        'status': form_result.submission_status
                    })
            
            if cancelled_count > 0:
                db.session.commit()
                logger.info(f"Cancelled {cancelled_count} forms for professional {professional_id}")
                
                result_data = {
                    'cancelled_count': cancelled_count,
                    'cancelled_forms': cancelled_forms
                }
                return True, result_data, ""
            else:
                # Build detailed error message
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
                
                error_msg = "Nenhum formulário pôde ser cancelado. " + ". ".join(error_parts) if error_parts else "No forms found to cancel"
                return False, {}, error_msg
                
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error cancelling forms: {str(e)}")
            return False, {}, str(e)
    
    def delete_forms(self, form_ids: List[int], professional_id: int, is_admin: bool = False) -> Tuple[bool, Dict, str]:
        """
        Delete forms - removes records and cleans up related data.
        
        Args:
            form_ids: List of form result IDs to delete
            professional_id: The professional's database ID
            is_admin: Whether the user is an admin
            
        Returns:
            Tuple of (success, result_data, error_message)
        """
        try:
            from app.models import UserResponse, OTPCode, ResultEmailLog
            
            deleted_info = {
                'completed_count': 0,
                'pending_cancelled_count': 0,
                'total_count': 0,
                'deleted_forms': []
            }
            
            for form_id in form_ids:
                form_result = db.session.get(FormResult, form_id)
                if form_result and (str(form_result.professional_id) == str(professional_id) or is_admin):
                    
                    # Track the status before deletion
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
                    
                    # Delete related UserResponse records
                    UserResponse.query.filter_by(
                        user_identifier=form_result.user_identifier,
                        form_name=form_result.form_name,
                        professional_id=form_result.professional_id
                    ).delete()
                    
                    # Delete related OTP codes
                    if form_result.share_id:
                        OTPCode.query.filter_by(share_id=form_result.share_id).delete()
                    
                    # Delete related email logs
                    ResultEmailLog.query.filter_by(result_id=form_id).delete()
                    
                    # Delete the form result
                    db.session.delete(form_result)
                    
            if deleted_info['total_count'] > 0:
                db.session.commit()
                logger.info(f"Deleted {deleted_info['total_count']} forms for professional {professional_id}")
                
                return True, deleted_info, ""
            else:
                return False, {}, "No forms found to delete"
                
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error deleting forms: {str(e)}")
            return False, {}, str(e)
    
    def expire_old_forms(self, hours: Optional[int] = None) -> Tuple[bool, int, str]:
        """
        Cancel old forms (pending + incorrectly completed forms).
        
        Args:
            hours: Number of hours after which forms are cancelled.
                   If None, uses FORM_LINK_EXPIRATION_HOURS from config (default: 168 = 7 days)
            
        Returns:
            Tuple of (success, cancelled_count, error_message)
        """
        try:
            # Use config value if hours not provided
            if hours is None:
                hours = current_app.config.get('FORM_LINK_EXPIRATION_HOURS', 168)
            
            cutoff_time = TimeService.get_current_utc() - timedelta(hours=hours)
            
            # Cancel pending forms (normal expiration)
            pending_count = self._cancel_pending_forms(cutoff_time)
            
            # Cancel incorrectly completed forms (cleanup/safety)
            incorrect_count = self._cancel_incorrectly_completed_forms(cutoff_time)
            
            db.session.commit()
            
            total_cancelled = pending_count + incorrect_count
            
            if incorrect_count > 0:
                logger.warning(f"Fixed {incorrect_count} incorrectly completed forms (no UserResponse data)")
            
            logger.info(f"Cancelled {total_cancelled} forms: {pending_count} pending, {incorrect_count} incorrectly completed")
            return True, total_cancelled, ""
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error cancelling old forms: {str(e)}")
            return False, 0, str(e)
    
    def _cancel_pending_forms(self, cutoff_time) -> int:
        """Cancel pending forms older than cutoff (single responsibility)."""
        expired_forms = FormResult.query.filter(
            FormResult.submission_status == 'pending',
            FormResult.created_at < cutoff_time
        ).all()
        
        for form in expired_forms:
            form.submission_status = 'cancelled'
        
        return len(expired_forms)
    
    def _cancel_incorrectly_completed_forms(self, cutoff_time) -> int:
        """
        Cancel completed forms that have no UserResponse records (cleanup).
        
        This catches forms that were incorrectly marked as completed without
        saving answers to the database (database as source of truth).
        """
        from app.models import UserResponse
        
        old_completed = FormResult.query.filter(
            FormResult.submission_status == 'completed',
            FormResult.created_at < cutoff_time
        ).all()
        
        incorrectly_completed = 0
        
        for form in old_completed:
            # Check if UserResponse records exist (database validation)
            query = UserResponse.query.filter_by(
                user_identifier=form.user_identifier,
                form_name=form.form_name,
                professional_id=form.professional_id
            )
            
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
        
        Args:
            hours: Number of hours after which expired forms become cancelled
            
        Returns:
            Tuple of (success, converted_count, error_message)
        """
        try:
            cutoff_time = TimeService.get_current_utc() - timedelta(hours=hours)
            
            expired_forms = FormResult.query.filter(
                FormResult.submission_status == 'expired',
                FormResult.created_at < cutoff_time
            ).all()
            
            for form in expired_forms:
                form.submission_status = 'cancelled'
            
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
        Also deletes related UserResponse, OTPCode, and ResultEmailLog records.

        Args:
            hours: Number of hours after which cancelled forms are deleted

        Returns:
            Tuple of (success, deleted_count, error_message)
        """
        try:
            cutoff_time = TimeService.get_current_utc() - timedelta(hours=hours)

            from app.models import FormResult  # already imported at top, but keep reference explicit
            from app.models import User  # not used, but mirrors import style above
            from app.models import Patient  # not used here, but mirrors import style above
            from app.models import ResultEmailLog  # type: ignore
            from app.models import OTPCode  # type: ignore
            from app.models import UserResponse  # type: ignore

            old_cancelled = FormResult.query.filter(
                FormResult.submission_status == 'cancelled',
                FormResult.created_at < cutoff_time
            ).all()

            deleted_count = 0
            for form_result in old_cancelled:
                # Delete related UserResponse records
                UserResponse.query.filter_by(
                    user_identifier=form_result.user_identifier,
                    form_name=form_result.form_name,
                    professional_id=form_result.professional_id
                ).delete()

                # Delete related OTP codes
                if getattr(form_result, 'share_id', None):
                    OTPCode.query.filter_by(share_id=form_result.share_id).delete()

                # Delete related email logs
                ResultEmailLog.query.filter_by(result_id=form_result.id).delete()

                # Delete the form result itself
                db.session.delete(form_result)
                deleted_count += 1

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
    
    def get_patient_forms(self, patient_id: int) -> Dict[str, List[Dict]]:
        """
        Get all forms for a patient organized by status.
        
        NOTE: This method is NOT cached because form data changes frequently
        (pending → completed, forms created/cancelled). Caching could lead to
        stale data showing wrong form statuses.
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            Dict with keys: 'pending', 'completed', 'cancelled', 'expired'
            Each value is a list of form instance dictionaries with id, form_name, form_token, etc.
        """
        try:
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return {'pending': [], 'completed': [], 'cancelled': [], 'expired': []}
            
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
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            Dict with keys: 'pending', 'completed', 'cancelled', 'expired'
            Each value is a list of form names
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
        
        Args:
            patient_id: The patient's database ID
            form_name: The form name to mark as completed
            form_token: The specific form instance token (optional, for backward compatibility)
            
        Returns:
            True if successful, False otherwise
        """
        try:
            # If form_token is provided, mark the specific form instance
            if form_token:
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
    
    def get_current_active_form(self, patient_id: int, professional_id: int) -> Optional[str]:
        """
        Determine which form the patient should be working on currently.
        This method focuses on form lifecycle logic only.
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            str: The form name the patient should be working on, or None if all completed
        """
        try:
            # Get pending forms
            forms = self.get_patient_forms(patient_id)
            pending_forms = forms['pending']
            
            if not pending_forms:
                return None
            
            # If only one pending form, return it
            if len(pending_forms) == 1:
                return pending_forms[0]['form_name']
            
            # For multiple forms, determine which one should be next based on form sequence
            form_order = ['form1', 'form2', 'form3', 'form4']
            completed_forms = forms['completed']
            
            # Find the first pending form that comes after the last completed form
            for form_name in form_order:
                if form_name in [f['form_name'] for f in pending_forms]:
                    # This form is pending and should be the next one to work on
                    logger.info(f"Returning {form_name} as next form in sequence")
                    return form_name
            
            # Fallback: return the first pending form
            logger.info(f"Fallback: returning first pending form {pending_forms[0]['form_name']}")
            return pending_forms[0]['form_name']
            
        except Exception as e:
            logger.error(f"Error getting current active form for patient {patient_id}: {str(e)}")
            return None
    
    def get_form_progress(self, patient_id: int) -> Dict[str, int]:
        """
        Get form progress for a patient.
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            Dict with 'total', 'completed', 'pending', 'cancelled', 'expired' counts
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
    
    def validate_form_access(self, patient_id: int, form_name: str) -> Tuple[bool, str]:
        """
        Validate if a patient can access a specific form.
        
        Args:
            patient_id: The patient's database ID
            form_name: The form name to validate access for
            
        Returns:
            Tuple of (is_valid, error_message)
        """
        try:
            # Check if patient exists
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return False, "Patient not found"
            
            # Check if form exists for this patient
            form_result = FormResult.query.filter_by(
                patient_id=patient_id,
                form_name=form_name
            ).first()
            
            if not form_result:
                return False, "Form not found for this patient"
            
            # Check if form is in a valid state for access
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
        
        Args:
            form_token: The unique form instance token
            
        Returns:
            Tuple of (is_valid, error_message, form_data)
        """
        try:
            from app.models import FormResult
            
            # Find form instance by token
            form_result = FormResult.get_by_form_token(form_token)
            if not form_result:
                return False, "Link expirado ou inválido", None
            
            # Check if form is pending (can be accessed) but enforce expiration timeout as a failsafe
            if form_result.submission_status == 'pending':
                # Failsafe: if this pending form is older than expiration time, cancel it now
                try:
                    expiration_hours = current_app.config.get('FORM_LINK_EXPIRATION_HOURS', 168)
                    if form_result.created_at and (TimeService.get_current_utc() - form_result.created_at) > timedelta(hours=expiration_hours):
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
            
            # Form is completed - allow access so handler can redirect to completion page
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
        Validate if a form instance can be accessed by its token for completion purposes.
        This allows completed forms to be accessed for completion processing.
        
        Args:
            form_token: The unique form instance token
            
        Returns:
            Tuple of (is_valid, error_message, form_data)
        """
        try:
            from app.models import FormResult
            
            # Find form instance by token
            form_result = FormResult.get_by_form_token(form_token)
            if not form_result:
                return False, "Link expirado ou inválido", None
            
            # Allow pending and completed forms for completion
            if form_result.submission_status == 'pending':
                form_data = {
                    'form_name': form_result.form_name,
                    'patient_id': form_result.patient_id,
                    'professional_id': form_result.professional_id,
                    'user_identifier': form_result.user_identifier
                }
                return True, "", form_data
            elif form_result.submission_status == 'completed':
                # Form already completed - set flag for handler to detect
                form_data = {
                    'form_name': form_result.form_name,
                    'patient_id': form_result.patient_id,
                    'professional_id': form_result.professional_id,
                    'user_identifier': form_result.user_identifier,
                    '_is_completed': True  # Flag to indicate form is already done
                }
                return True, "", form_data
            
            # Reject cancelled or expired forms
            if form_result.submission_status == 'cancelled':
                return False, "Link expirado ou inválido", None
            else:
                return False, "Status do formulário inválido", None
            
        except Exception as e:
            logger.error(f"Error validating form instance access for completion for token {form_token}: {str(e)}")
            return False, "Erro interno do sistema", None
    
    @staticmethod
    def get_patient_form_state(patient_id: int, professional_id: int) -> Dict:
        """
        Get the current form state for a patient.
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            Dict with form state information including forms_in_progress, forms_completed, 
            current_active_form, progress, and all_forms_completed
        """
        try:
            service = FormStatusService()
            forms = service.get_patient_forms(patient_id)
            
            # Extract form names from each status
            forms_in_progress = [f['form_name'] for f in forms['pending']]
            forms_completed = [f['form_name'] for f in forms['completed']]
            
            # Get current active form
            current_active_form = service.get_current_active_form(patient_id, professional_id)
            
            # Get progress information
            progress_data = service.get_form_progress(patient_id)
            
            # Convert to the format expected by tests
            progress = {
                'current': progress_data['completed'],
                'total': progress_data['total'],
                'is_complete': progress_data['completed'] == progress_data['total'] and progress_data['total'] > 0
            }
            
            # Determine if all forms are completed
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
    
 