"""
Patient Deletion Service - Handles patient deletion and cleanup operations.
Single responsibility: Manage patient deletion and associated data cleanup.
"""

import logging
from typing import Tuple, List
from app.extensions import db
from app.models import Patient, FormResult, UserResponse, OTPCode, ResultEmailLog
from app.services.cache_management_service import CacheManagementService

logger = logging.getLogger(__name__)

class PatientDeletionService:
    """
    Service for handling patient deletion and cleanup operations.
    
    This service encapsulates all business logic related to patient deletion:
    - Deleting individual patients
    - Deleting all patients for a professional
    - Cleaning up associated data (forms, responses, etc.)
    - Invalidating related caches
    """
    
    def delete_patient(self, patient_id: int, professional_id: int) -> Tuple[bool, str]:
        """
        Delete a single patient and all associated data.
        
        Args:
            patient_id: The patient's database ID
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success, error_message)
        """
        try:
            # Get the patient
            patient = db.session.get(Patient, patient_id)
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
            
            # Invalidate patient caches (dashboard cache removed - no longer cached)
            cache_service = CacheManagementService()
            cache_service.invalidate_patient_caches(professional_id)
            
            logger.info(f"Patient {patient_name} (ID: {patient_id}) deleted successfully with {form_result_count} form results")
            
            return True, f"Patient {patient_name} and {form_result_count} form results deleted successfully"
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error deleting patient {patient_id}: {str(e)}")
            return False, f"Error deleting patient: {str(e)}"
    
    def delete_patients_for_professional(self, professional_id: int) -> Tuple[bool, int, str]:
        """
        Delete all patients for a professional.
        
        Args:
            professional_id: The professional's database ID
            
        Returns:
            Tuple of (success, patient_count, error_message)
        """
        try:
            # Get the professional
            from app.models import User
            professional = db.session.get(User, professional_id)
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
            
            # Invalidate patient caches (dashboard cache removed - no longer cached)
            cache_service = CacheManagementService()
            cache_service.invalidate_patient_caches(professional_id)
            
            logger.info(f"Deleted {patient_count} patients and {total_form_results} form results for professional {professional.full_name}")
            
            return True, patient_count, f"Deleted {patient_count} patients and {total_form_results} form results"
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error deleting patients for professional {professional_id}: {str(e)}")
            return False, 0, f"Error deleting patients: {str(e)}"
    
    def delete_patient_data_cascade(self, patient_id: int) -> bool:
        """
        Delete all associated data for a patient (forms, responses, etc.).
        
        Args:
            patient_id: The patient's database ID
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Delete UserResponse records
            UserResponse.query.filter_by(
                user_identifier=patient.email if patient else None
            ).delete()
            
            # Delete form results
            FormResult.query.filter_by(patient_id=patient_id).delete()
            
            # Delete OTP codes and email logs
            form_results = FormResult.query.filter_by(patient_id=patient_id).all()
            for result in form_results:
                if result.share_id:
                    OTPCode.query.filter_by(share_id=result.share_id).delete()
                ResultEmailLog.query.filter_by(result_id=result.id).delete()
            
            db.session.commit()
            return True
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error in delete_patient_data_cascade for patient {patient_id}: {str(e)}")
            return False
    
    def invalidate_related_caches(self, professional_id: int) -> None:
        """
        Invalidate all caches related to the professional's patients.
        
        Args:
            professional_id: The professional's database ID
        """
        try:
            cache_service = CacheManagementService()
            cache_service.invalidate_patient_caches(professional_id)
            logger.info(f"Related caches invalidated for professional {professional_id}")
        except Exception as e:
            logger.error(f"Error invalidating related caches for professional {professional_id}: {str(e)}")
    
    def cleanup_orphaned_records(self) -> int:
        """
        Clean up orphaned records that reference deleted patients.
        
        Returns:
            int: Number of orphaned records cleaned up
        """
        try:
            # Find orphaned form results (patient_id exists but patient doesn't)
            orphaned_form_results = db.session.query(FormResult).outerjoin(
                Patient, FormResult.patient_id == Patient.id
            ).filter(Patient.id.is_(None)).all()
            
            orphaned_count = len(orphaned_form_results)
            
            # Delete orphaned form results
            for result in orphaned_form_results:
                if result.share_id:
                    OTPCode.query.filter_by(share_id=result.share_id).delete()
                ResultEmailLog.query.filter_by(result_id=result.id).delete()
                db.session.delete(result)
            
            db.session.commit()
            
            logger.info(f"Cleaned up {orphaned_count} orphaned form result records")
            return orphaned_count
            
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error cleaning up orphaned records: {str(e)}")
            return 0



