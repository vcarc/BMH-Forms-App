"""
Data Validation Service - Validates data integrity and handles inconsistencies.
Single responsibility: Check for data integrity issues and repair inconsistencies.
"""

import logging
from typing import List, Dict, Tuple
from app.extensions import db
from app.models import Patient, FormResult, User, UserResponse, OTPCode, ResultEmailLog

logger = logging.getLogger(__name__)

class DataValidationService:
    """
    Service for validating data integrity and handling inconsistencies.
    
    This service encapsulates all business logic related to data validation:
    - Checking for orphaned records
    - Validating referential integrity
    - Repairing data inconsistencies
    - Cleaning up invalid data
    """
    
    def validate_patient_data_integrity(self) -> List[str]:
        """
        Check for orphaned records and data inconsistencies.
        
        Returns:
            List of error messages describing integrity issues found
        """
        issues = []
        
        try:
            # Check for orphaned form results (patient_id exists but patient doesn't)
            orphaned_form_results = db.session.query(FormResult).outerjoin(
                Patient, FormResult.patient_id == Patient.id
            ).filter(Patient.id.is_(None), FormResult.patient_id.isnot(None)).all()
            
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
            ).outerjoin(
                User, UserResponse.user_identifier == User.email
            ).filter(Patient.id.is_(None), User.id.is_(None)).all()
            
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
            
            logger.info(f"Data integrity validation completed. Found {len(issues)} issues")
            return issues
            
        except Exception as e:
            logger.error(f"Error during data integrity validation: {str(e)}")
            return [f"Error during validation: {str(e)}"]
    
    def repair_data_inconsistencies(self) -> Dict[str, int]:
        """
        Repair common data inconsistencies.
        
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
            ).filter(Patient.id.is_(None), FormResult.patient_id.isnot(None)).all()
            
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
            logger.info(f"Data inconsistencies repaired. Total records fixed: {total_repaired}")
            
            return repair_counts
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error repairing data inconsistencies: {str(e)}")
            return repair_counts
    
    def cleanup_orphaned_records(self) -> int:
        """
        Remove orphaned records that reference deleted entities.
        
        Returns:
            int: Number of orphaned records cleaned up
        """
        try:
            repair_counts = self.repair_data_inconsistencies()
            total_cleaned = sum(repair_counts.values())
            
            logger.info(f"Cleaned up {total_cleaned} orphaned records")
            return total_cleaned
            
        except Exception as e:
            logger.error(f"Error cleaning up orphaned records: {str(e)}")
            return 0
    
    def validate_patient_form_consistency(self, patient_id: int) -> List[str]:
        """
        Validate consistency between patient and their form results.
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            List of consistency issues found
        """
        issues = []
        
        try:
            patient = db.session.get(Patient, patient_id)
            if not patient:
                return [f"Patient with ID {patient_id} not found"]
            
            # Check if form results exist for this patient
            form_results = FormResult.query.filter_by(patient_id=patient_id).all()
            
            # Check for form results with mismatched professional_id
            mismatched_results = FormResult.query.filter_by(
                patient_id=patient_id
            ).filter(FormResult.professional_id != str(patient.professional_id)).all()
            
            if mismatched_results:
                issues.append(f"Found {len(mismatched_results)} form results with mismatched professional_id")
            
            # Check for form results with mismatched user_identifier
            mismatched_identifiers = FormResult.query.filter_by(
                patient_id=patient_id
            ).filter(FormResult.user_identifier != patient.email).all()
            
            if mismatched_identifiers:
                issues.append(f"Found {len(mismatched_identifiers)} form results with mismatched user_identifier")
            
            return issues
            
        except Exception as e:
            logger.error(f"Error validating patient form consistency for patient {patient_id}: {str(e)}")
            return [f"Error during validation: {str(e)}"]
    
    def get_data_integrity_report(self) -> Dict[str, any]:
        """
        Generate a comprehensive data integrity report.
        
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
            
            logger.info(f"Data integrity report generated. Status: {report['status']}")
            return report
            
        except Exception as e:
            logger.error(f"Error generating data integrity report: {str(e)}")
            return {
                'timestamp': db.func.now(),
                'error': str(e),
                'status': 'error'
            }



