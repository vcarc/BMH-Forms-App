"""
Admin Services - Business logic specific to admin operations.
Single responsibility: Handle admin-specific operations like patient deletion and cache management.
"""

import logging
from typing import Tuple, List, Dict, Optional
from app.extensions import db, cache
from app.models import Patient, FormResult, UserResponse, OTPCode, ResultEmailLog, User

logger = logging.getLogger(__name__)

class AdminCacheService:
    """
    Admin-specific cache management service.
    
    Single responsibility: Handle cache operations specific to admin functionality.
    """
    
    def invalidate_patient_caches(self, professional_id: Optional[int] = None) -> None:
        """
        Invalidate patient-related caches used by admin routes.
        
        Args:
            professional_id: Optional professional ID to invalidate specific caches
        """
        try:
            # Clear the main patients data cache (admin-specific)
            from app.blueprints.admin.routes import get_cached_patients_data
            cache.delete_memoized(get_cached_patients_data)
            
            # Clear cache keys with patterns
            cache.delete_many('bmh_cache:get_cached_patients_data*')
            
            logger.info(f"Admin patient caches invalidated for professional_id: {professional_id}")
        except Exception as e:
            logger.error(f"Error invalidating admin patient caches: {str(e)}")
    
    def invalidate_user_caches(self, user_id: Optional[int] = None) -> None:
        """
        Invalidate user-related caches used by admin routes.
        
        Args:
            user_id: Optional user ID to invalidate specific caches
        """
        try:
            # Clear member-related caches (admin-specific)
            from app.blueprints.admin.routes import get_cached_members_data, get_cached_member_counts
            cache.delete_memoized(get_cached_members_data)
            cache.delete_memoized(get_cached_member_counts)
            
            # Clear cache keys with patterns
            cache.delete_many('bmh_cache:get_cached_members_data*')
            cache.delete_many('bmh_cache:get_cached_member_counts*')
            
            logger.info(f"Admin user caches invalidated for user_id: {user_id}")
        except Exception as e:
            logger.error(f"Error invalidating admin user caches: {str(e)}")
    
    def invalidate_all_admin_caches(self, professional_id: Optional[int] = None, user_id: Optional[int] = None) -> None:
        """
        Invalidate all admin-related caches.
        
        Args:
            professional_id: Optional professional ID
            user_id: Optional user ID
        """
        try:
            self.invalidate_patient_caches(professional_id)
            self.invalidate_user_caches(user_id)
            
            logger.info(f"All admin caches invalidated for professional_id: {professional_id}, user_id: {user_id}")
        except Exception as e:
            logger.error(f"Error invalidating all admin caches: {str(e)}")
    
    def clear_all_admin_caches(self) -> None:
        """Clear all admin-related caches."""
        try:
            # Clear all caches since admin operations affect the entire system
            cache.clear()
            logger.info("All admin caches cleared")
        except Exception as e:
            logger.error(f"Error clearing admin caches: {str(e)}")


class AdminPatientService:
    """
    Admin-specific patient management service.
    
    Single responsibility: Handle patient operations specific to admin functionality.
    """
    
    def __init__(self):
        self.cache_service = AdminCacheService()
    
    def delete_patient(self, patient_id: int, professional_id: int) -> Tuple[bool, str]:
        """
        Delete a single patient and all associated data (admin operation).
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success, error_message)
        """
        try:
            # Get the patient
            patient = Patient.query.get(patient_id)
            if not patient:
                return False, f"Patient with ID {patient_id} not found"
            
            patient_name = patient.name
            
            # Delete associated form results using new patient_id relationship
            form_results = FormResult.query.filter_by(
                patient_id=patient_id,
                professional_id=professional_id
            ).all()
            
            form_result_count = len(form_results)
            
            # Delete associated OTP codes and email logs first
            for result in form_results:
                if result.share_id:
                    OTPCode.query.filter_by(share_id=result.share_id).delete()
                ResultEmailLog.query.filter_by(result_id=result.id).delete()
            
            # Delete the form results
            FormResult.query.filter_by(
                patient_id=patient_id,
                professional_id=professional_id
            ).delete()
            
            # Delete patient record
            db.session.delete(patient)
            db.session.commit()
            
            # Invalidate admin caches
            self.cache_service.invalidate_patient_caches(professional_id)
            
            logger.info(f"Admin deleted patient {patient_name} (ID: {patient_id}) with {form_result_count} form results")
            
            return True, f"Patient {patient_name} and {form_result_count} form results deleted successfully"
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error in admin patient deletion {patient_id}: {str(e)}")
            return False, f"Error deleting patient: {str(e)}"
    
    def delete_patients_for_professional(self, professional_id: int) -> Tuple[bool, int, str]:
        """
        Delete all patients for a professional (admin operation).
        
        Args:
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success, patient_count, error_message)
        """
        try:
            # Get the professional
            professional = User.query.get(professional_id)
            if not professional:
                return False, 0, f"Professional with ID {professional_id} not found"
            
            # Get all patients for this professional
            patients = Patient.query.filter_by(professional_id=professional_id).all()
            patient_count = len(patients)
            
            if patient_count == 0:
                return True, 0, "No patients found for this professional"
            
            total_form_results = 0
            
            # Delete all form results for all patients of this professional
            for patient in patients:
                form_results = FormResult.query.filter_by(
                    patient_id=patient.id,
                    professional_id=professional_id
                ).all()
                
                total_form_results += len(form_results)
                
                # Delete associated OTP codes and email logs first
                for result in form_results:
                    if result.share_id:
                        OTPCode.query.filter_by(share_id=result.share_id).delete()
                    ResultEmailLog.query.filter_by(result_id=result.id).delete()
                
                # Delete the form results
                FormResult.query.filter_by(
                    patient_id=patient.id,
                    professional_id=professional_id
                ).delete()
            
            # Delete all patients for this professional
            Patient.query.filter_by(professional_id=professional_id).delete()
            db.session.commit()
            
            # Invalidate admin caches
            self.cache_service.invalidate_patient_caches(professional_id)
            
            logger.info(f"Admin deleted {patient_count} patients and {total_form_results} form results for professional {professional.full_name}")
            
            return True, patient_count, f"Deleted {patient_count} patients and {total_form_results} form results"
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error in admin bulk patient deletion for professional {professional_id}: {str(e)}")
            return False, 0, f"Error deleting patients: {str(e)}"


class AdminDataValidationService:
    """
    Admin-specific data validation service.
    
    Single responsibility: Validate and repair data integrity issues for admin operations.
    """
    
    def validate_patient_data_integrity(self) -> List[str]:
        """
        Check for orphaned records and data inconsistencies (admin operation).
        
        Returns:
            List of error messages describing integrity issues found
        """
        issues = []
        
        try:
            # Check for orphaned form results (patient_id exists but patient doesn't)
            orphaned_form_results = db.session.query(FormResult).outerjoin(
                Patient, FormResult.patient_id == Patient.id
            ).filter(Patient.id.is_(None)).all()
            
            if orphaned_form_results:
                issues.append(f"Found {len(orphaned_form_results)} orphaned form results with invalid patient_id")
            
            # Check for orphaned form results (professional_id exists but user doesn't)
            orphaned_professional_results = db.session.query(FormResult).outerjoin(
                User, FormResult.professional_id == User.id
            ).filter(User.id.is_(None)).all()
            
            if orphaned_professional_results:
                issues.append(f"Found {len(orphaned_professional_results)} orphaned form results with invalid professional_id")
            
            # Check for orphaned patients (professional_id exists but user doesn't)
            orphaned_patients = db.session.query(Patient).outerjoin(
                User, Patient.professional_id == User.id
            ).filter(User.id.is_(None)).all()
            
            if orphaned_patients:
                issues.append(f"Found {len(orphaned_patients)} orphaned patients with invalid professional_id")
            
            # Check for orphaned user responses (user_identifier doesn't match any patient)
            orphaned_user_responses = db.session.query(UserResponse).outerjoin(
                Patient, UserResponse.user_identifier == Patient.email
            ).filter(Patient.email.is_(None)).all()
            
            if orphaned_user_responses:
                issues.append(f"Found {len(orphaned_user_responses)} orphaned user responses with invalid user_identifier")
            
            # Check for orphaned OTP codes (share_id exists but form_result doesn't)
            orphaned_otp_codes = db.session.query(OTPCode).outerjoin(
                FormResult, OTPCode.share_id == FormResult.share_id
            ).filter(FormResult.share_id.is_(None)).all()
            
            if orphaned_otp_codes:
                issues.append(f"Found {len(orphaned_otp_codes)} orphaned OTP codes with invalid share_id")
            
            # Check for orphaned email logs (result_id exists but form_result doesn't)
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
        """
        Repair common data inconsistencies (admin operation).
        
        Returns:
            Dictionary with counts of repaired records by type
        """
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
            ).filter(Patient.id.is_(None)).all()
            
            for result in orphaned_form_results:
                # Delete associated OTP codes and email logs first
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
            ).filter(Patient.email.is_(None)).all()
            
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
        """
        Generate a comprehensive data integrity report (admin operation).
        
        Returns:
            Dictionary containing integrity report data
        """
        try:
            issues = self.validate_patient_data_integrity()
            
            # Get counts for report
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



