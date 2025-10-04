"""
Dashboard Service - Handles all dashboard business logic and data processing.
Enhanced with caching, better error handling, and type-safe filters.
"""

from typing import List, Dict, Optional, Tuple
from datetime import datetime, timedelta
import logging
import functools
from app.extensions import db
from app.models import User, Patient, FormResult
from app.services.time_service import TimeService
from app.services.result_template_service import ResultTemplateService
from app.services.dashboard_filters import DashboardFilters
from app.services.cache_management_service import CacheManagementService

logger = logging.getLogger(__name__)

class DashboardService:
    """
    Service for handling all dashboard operations.
    
    This service encapsulates all business logic related to dashboard:
    - Fetching patients and form results
    - Applying filters (date, status, patient, form)
    - Processing and formatting results
    - Handling business rules (hiding cancelled forms)
    - Caching for performance optimization
    """
    
    def __init__(self):
        self.time_service = TimeService()
        self.result_template_service = ResultTemplateService()
        self.cache_service = CacheManagementService()
        self._cache_ttl = 300  # 5 minutes cache TTL
    
    def get_dashboard_data(self, professional_id: int, filters: DashboardFilters) -> Dict:
        """
        Get all dashboard data with applied filters.
        
        Args:
            professional_id: The professional's database ID
            filters: DashboardFilters instance containing filter parameters
            
        Returns:
            Dictionary with all dashboard data for template rendering
        """
        try:
            # Check cache first
            cache_key = filters.get_cache_key(professional_id)
            cached_data = self._get_cached_data(cache_key)
            if cached_data:
                logger.debug(f"Returning cached dashboard data for professional {professional_id}")
                return cached_data
            
            # Fetch fresh data
            dashboard_data = self._fetch_dashboard_data(professional_id, filters)
            
            # Cache the result
            self._cache_data(cache_key, dashboard_data)
            
            return dashboard_data
            
        except Exception as e:
            logger.error(f"Error getting dashboard data for professional {professional_id}: {str(e)}", exc_info=True)
            return self._get_error_dashboard_data(filters)
    
    def _fetch_dashboard_data(self, professional_id: int, filters: DashboardFilters) -> Dict:
        """Fetch fresh dashboard data from database."""
        # Fetch patients
        patients = self._fetch_patients(professional_id)
        if not patients:
            return self._get_empty_dashboard_data(filters)
        
        # Fetch form results
        results = self._fetch_form_results(professional_id, filters.form_name)
        
        # Apply business rules
        results = self._hide_cancelled_forms(results, filters.status)
        
        # Apply filters
        filtered_results = self._apply_filters(results, filters, patients)
        
        # Process results (add display names, status, etc.)
        processed_results = self._process_results(filtered_results, patients)
        
        # Prepare template data
        return self._prepare_template_data(processed_results, patients, filters)
    
    def _get_cached_data(self, cache_key: str) -> Optional[Dict]:
        """Get cached dashboard data."""
        try:
            return self.cache_service.get(cache_key)
        except Exception as e:
            logger.warning(f"Error getting cached data for key {cache_key}: {str(e)}")
            return None
    
    def _cache_data(self, cache_key: str, data: Dict) -> None:
        """Cache dashboard data."""
        try:
            self.cache_service.set(cache_key, data, ttl=self._cache_ttl)
            logger.debug(f"Cached dashboard data with key {cache_key}")
        except Exception as e:
            logger.warning(f"Error caching data for key {cache_key}: {str(e)}")
    
    def _fetch_patients(self, professional_id: int) -> List[Patient]:
        """Fetch patients for the professional."""
        try:
            patients = Patient.query.filter_by(professional_id=professional_id).all()
            logger.debug(f"Fetched {len(patients)} patients for professional {professional_id}")
            return patients
        except Exception as e:
            logger.error(f"Error fetching patients for professional {professional_id}: {str(e)}", exc_info=True)
            return []
    
    def _fetch_form_results(self, professional_id: int, form_name: Optional[str] = None) -> List[Dict]:
        """Fetch all form results for a professional in a single query with proper global ordering."""
        try:
            # Single query for all results with proper joins and global ordering
            query = db.session.query(FormResult, Patient).join(
                Patient, FormResult.patient_id == Patient.id
            ).filter(
                FormResult.professional_id == professional_id
            )
            
            # Apply form name filter if specified
            if form_name:
                query = query.filter(FormResult.form_name == form_name)
            
            # Global ordering - newest first across ALL patients
            results_with_patients = query.order_by(FormResult.created_at.desc()).all()
            
            # Convert to dictionary format
            results = []
            for form_result, patient in results_with_patients:
                result = {
                    'id': form_result.id,
                    'form_name': form_result.form_name,
                    'user_identifier': patient.email,  # Use patient email for consistency
                    'professional_id': form_result.professional_id,
                    'submission_status': form_result.submission_status,
                    'created_at': form_result.created_at,
                    'form_data': form_result.form_data,
                    'result_data': form_result.result_data,
                    'short_id': form_result.short_id
                }
                results.append(result)
            
            logger.debug(f"Fetched {len(results)} form results in single query with global ordering")
            return results
                    
        except Exception as e:
            logger.error(f"Error fetching form results: {str(e)}", exc_info=True)
            return []
    
    def _hide_cancelled_forms(self, results: List[Dict], status_filter: Optional[str] = None) -> List[Dict]:
        """
        Apply business rule: when a new pending form is sent, hide older cancelled instances
        for the same patient and form. This avoids showing both pending and cancelled together.
        """
        if status_filter == 'cancelled':
            return results
            
        try:
            # Find latest pending forms by patient and form
            latest_pending_by_key = {}
            for result in results:
                if result.get('submission_status') == 'pending':
                    key = (result.get('user_identifier'), result.get('form_name'))
                    ts = result.get('created_at')
                    if ts and (key not in latest_pending_by_key or ts > latest_pending_by_key[key]):
                        latest_pending_by_key[key] = ts
            
            if not latest_pending_by_key:
                return results
            
            # Filter out cancelled forms that have newer pending versions
            filtered_results = []
            for result in results:
                if result.get('submission_status') == 'cancelled':
                    key = (result.get('user_identifier'), result.get('form_name'))
                    if key in latest_pending_by_key:
                        result_ts = result.get('created_at')
                        if result_ts and result_ts <= latest_pending_by_key[key]:
                            continue  # Skip this cancelled form
                
                filtered_results.append(result)
            
            logger.debug(f"Filtered out cancelled forms, {len(filtered_results)} results remaining")
            return filtered_results
            
        except Exception as e:
            logger.error(f"Error hiding cancelled forms: {str(e)}", exc_info=True)
            return results
    
    def _apply_filters(self, results: List[Dict], filters: DashboardFilters, patients: List[Patient]) -> List[Dict]:
        """Apply date, status, and patient filters."""
        filtered_results = []
        
        # Create lookup dictionaries for patients
        patients_by_email = {patient.email: patient for patient in patients}
        
        try:
            for result in results:
                # Keep UTC timestamps throughout service layer
                # Let the template handle display conversion via time_service
                
                # Apply date filter
                if not self._include_by_date_filter(result, filters.date_range):
                    continue
                
                # Apply status filter
                if not self._include_by_status_filter(result, filters.status):
                    continue
                
                # Apply patient filter
                if not self._include_by_patient_filter(result, filters.patient_id, patients_by_email):
                    continue
                
                filtered_results.append(result)
            
            logger.debug(f"Applied filters, {len(filtered_results)} results remaining")
                
        except Exception as e:
            logger.error(f"Error applying filters: {str(e)}", exc_info=True)
            return results
        
        return filtered_results
    
    def _include_by_date_filter(self, result: Dict, date_range: str) -> bool:
        """Check if result should be included based on date filter."""
        if not date_range or date_range == 'all':
            return True
            
        try:
            # Get UTC timestamp from result
            created_date_utc = result['created_at']
            now_utc = self.time_service.get_current_utc()
            
            if date_range == 'today':
                # For "today" filter, convert both to local timezone for date comparison
                created_local = self.time_service.utc_to_local(created_date_utc)
                now_local = self.time_service.get_current_local()
                return created_local.date() == now_local.date()
            elif date_range == 'week':
                # Compare in UTC
                return created_date_utc >= (now_utc - timedelta(days=7))
            elif date_range == 'month':
                # Compare in UTC
                return created_date_utc >= (now_utc - timedelta(days=30))
            
            return True
            
        except Exception as e:
            logger.error(f"Error in date filter: {str(e)}", exc_info=True)
            return True
    
    def _include_by_status_filter(self, result: Dict, status_filter: Optional[str]) -> bool:
        """Check if result should be included based on status filter."""
        if not status_filter:
            return True
            
        try:
            result_status = result.get('submission_status', 'pending')
            return result_status == status_filter
            
        except Exception as e:
            logger.error(f"Error in status filter: {str(e)}", exc_info=True)
            return True
    
    def _include_by_patient_filter(self, result: Dict, patient_id_filter: Optional[str], patients_by_email: Dict) -> bool:
        """Check if result should be included based on patient filter."""
        if not patient_id_filter:
            return True
            
        try:
            patient = patients_by_email.get(result['user_identifier'])
            return patient and str(patient.id) == patient_id_filter
            
        except Exception as e:
            logger.error(f"Error in patient filter: {str(e)}", exc_info=True)
            return True
    
    def _process_results(self, results: List[Dict], patients: List[Patient]) -> List[Dict]:
        """Process results to add display names, status text, scores, etc."""
        processed_results = []
        patients_by_email = {patient.email: patient for patient in patients}
        
        try:
            for result in results:
                # Create a copy of the result to avoid modifying the original
                processed_result = result.copy()
                
                # Add form display name using ResultTemplateService consistently
                processed_result['form_display_name'] = self.result_template_service.get_form_display_name(processed_result['form_name'])
                
                # Process form1 scores
                if processed_result['form_name'] == 'form1' and processed_result['form_data']:
                    processed_result['score_data'] = self._calculate_form1_scores(processed_result['form_data'])
                else:
                    processed_result['score_data'] = None
                
                # Determine and set status
                processed_result['status'] = self._determine_status(processed_result)
                processed_result['status_display'] = self._get_status_display_text(processed_result['status'])
                
                # Set patient name
                patient = patients_by_email.get(processed_result['user_identifier'])
                processed_result['patient_name'] = patient.name if patient else processed_result['user_identifier']
                
                processed_results.append(processed_result)
            
            logger.debug(f"Processed {len(processed_results)} results")
                
        except Exception as e:
            logger.error(f"Error processing results: {str(e)}", exc_info=True)
            return results
        
        return processed_results
    
    def _calculate_form1_scores(self, form_data: str) -> Optional[Dict]:
        """Calculate scores for form1 using the latest algorithm."""
        try:
            from app.blueprints.forms.form1.scoring import process_responses
            latest_result_data = process_responses(form_data)
            return latest_result_data['scores']
        except Exception as e:
            logger.error(f"Error calculating form1 scores: {str(e)}", exc_info=True)
            return None
    
    def _determine_status(self, result: Dict) -> str:
        """Determine the status of a form result."""
        status = result.get('submission_status')
        
        # If submission_status is not set (for older records), determine status
        if not status:
            if result.get('form_data'):  # If we have form data, it's completed
                status = 'completed'
            else:
                status = 'pending'  # Default to pending if no data
        
        # Handle legacy records where submission_status wasn't set properly
        if status not in ['pending', 'completed', 'cancelled', 'expired']:
            status = 'pending'
        
        return status
    
    def _get_status_display_text(self, status: str) -> str:
        """Get display text for status."""
        status_map = {
            'completed': 'Concluído',
            'cancelled': 'Cancelado',
            'expired': 'Expirado',
            'pending': 'Pendente'
        }
        return status_map.get(status, 'Pendente')
    
    def _group_results_by_patient(self, results: List[Dict]) -> List[Dict]:
        """
        Group results by patient and sort patients by most recent activity.
        This is business logic that was previously in the template.
        """
        try:
            if not results:
                return []
            
            # Group results by patient
            grouped_results = {}
            for result in results:
                user_identifier = result['user_identifier']
                
                if user_identifier not in grouped_results:
                    grouped_results[user_identifier] = {
                        'name': result['patient_name'],
                        'tests': [],
                        'last_activity': result['created_at'],
                        'id': user_identifier
                    }
                
                # Add test to patient's list
                grouped_results[user_identifier]['tests'].append(result)
                
                # Update last activity if this result is newer
                if result['created_at'] > grouped_results[user_identifier]['last_activity']:
                    grouped_results[user_identifier]['last_activity'] = result['created_at']
            
            # Sort tests within each patient by created_at (newest first) and group by date
            for patient_data in grouped_results.values():
                # Sort tests by created_at (newest first)
                sorted_tests = sorted(
                    patient_data['tests'], 
                    key=lambda x: x['created_at'], 
                    reverse=True
                )
                
                # Group tests by date (newest dates first)
                tests_by_date = {}
                date_objects = {}  # Store actual date objects for sorting
                
                for test in sorted_tests:
                    # Use time_service for consistent date formatting (converts to local time)
                    test_date_str = self.time_service.format_datetime(test['created_at'], 'date-full')
                    test_date_obj = self.time_service.utc_to_local(test['created_at']).date()
                    
                    if test_date_str not in tests_by_date:
                        tests_by_date[test_date_str] = []
                        date_objects[test_date_str] = test_date_obj
                    tests_by_date[test_date_str].append(test)
                
                # Convert to list of dates sorted newest first (by actual date objects)
                sorted_dates = sorted(tests_by_date.keys(), key=lambda x: date_objects[x], reverse=True)
                
                # Store the grouped and sorted data
                patient_data['tests_by_date'] = tests_by_date
                patient_data['sorted_dates'] = sorted_dates
            
            # Convert to list and sort patients by most recent activity (newest first)
            sorted_patients = sorted(
                grouped_results.values(),
                key=lambda x: x['last_activity'],
                reverse=True
            )
            
            logger.debug(f"Grouped {len(results)} results into {len(sorted_patients)} patients")
            return sorted_patients
            
        except Exception as e:
            logger.error(f"Error grouping results by patient: {str(e)}", exc_info=True)
            return []
    
    def _prepare_template_data(self, results: List[Dict], patients: List[Patient], filters: DashboardFilters) -> Dict:
        """Prepare all data needed for template rendering."""
        # Format patient list for dropdown
        patient_list = [{'id': str(p.id), 'name': p.name} for p in patients]
        
        # Get form types using ResultTemplateService consistently
        form_types = [
            {'name': 'form1', 'display_name': self.result_template_service.get_form_display_name('form1')},
            {'name': 'form2', 'display_name': self.result_template_service.get_form_display_name('form2')},
            {'name': 'form3', 'display_name': self.result_template_service.get_form_display_name('form3')},
            {'name': 'form4', 'display_name': self.result_template_service.get_form_display_name('form4')}
        ]
        
        # Group and sort results by patient (Business Logic)
        grouped_patients = self._group_results_by_patient(results)
        
        return {
            'grouped_patients': grouped_patients,  # Pre-processed data for template
            'patients': patient_list,
            'form_types': form_types,
            'selected_patient_id': filters.patient_id,
            'selected_form_name': filters.form_name,
            'date_range': filters.date_range,
            'status': filters.status,
            'now': self.time_service.get_current_local().replace(tzinfo=None),
            'js_files': ['components/Search', 'components/TabToggle']
        }
    
    def _get_empty_dashboard_data(self, filters: DashboardFilters) -> Dict:
        """Return empty dashboard data when no patients exist."""
        return {
            'grouped_patients': [],  # Pre-processed data for template
            'patients': [],
            'form_types': [
                {'name': 'form1', 'display_name': self.result_template_service.get_form_display_name('form1')},
                {'name': 'form2', 'display_name': self.result_template_service.get_form_display_name('form2')},
                {'name': 'form3', 'display_name': self.result_template_service.get_form_display_name('form3')},
                {'name': 'form4', 'display_name': self.result_template_service.get_form_display_name('form4')}
            ],
            'selected_patient_id': filters.patient_id,
            'selected_form_name': filters.form_name,
            'date_range': filters.date_range,
            'status': filters.status,
            'now': self.time_service.get_current_local().replace(tzinfo=None),
            'js_files': ['components/Search', 'components/TabToggle']
        }
    
    def _get_error_dashboard_data(self, filters: DashboardFilters) -> Dict:
        """Return error dashboard data when exceptions occur."""
        logger.error("Returning error dashboard data due to exception")
        return {
            'grouped_patients': [],  # Pre-processed data for template
            'patients': [],
            'form_types': [
                {'name': 'form1', 'display_name': 'Escala de Estágios de Mudança'},
                {'name': 'form2', 'display_name': 'Roda da Saúde'},
                {'name': 'form3', 'display_name': 'Rastreamento Metabólico'},
                {'name': 'form4', 'display_name': 'DASS-21'}
            ],
            'selected_patient_id': filters.patient_id,
            'selected_form_name': filters.form_name,
            'date_range': filters.date_range,
            'status': filters.status,
            'now': self.time_service.get_current_local().replace(tzinfo=None),
            'js_files': ['components/Search', 'components/TabToggle'],
            'error': 'Erro ao carregar dados do dashboard. Tente novamente.'
        }
    
    def invalidate_cache(self, professional_id: int) -> None:
        """
        Invalidate all cached dashboard data for a professional.
        Call this when form results are updated.
        
        Args:
            professional_id: The professional's database ID
        """
        try:
            # Get all possible cache keys for this professional
            cache_pattern = f"dashboard:{professional_id}:*"
            self.cache_service.delete_pattern(cache_pattern)
            logger.info(f"Invalidated dashboard cache for professional {professional_id}")
        except Exception as e:
            logger.error(f"Error invalidating cache for professional {professional_id}: {str(e)}", exc_info=True)