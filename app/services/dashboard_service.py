"""
Dashboard Service - Business logic for dashboard operations.

This module contains the core business logic for handling dashboard data including:
- Fetching and aggregating patient form results
- Applying filters (date, status, patient, form type)
- Processing and formatting results for display
- Grouping results by patient and date
- Handling personal self-evaluation results
- Template data preparation

Single Responsibility: Handle dashboard data aggregation and presentation logic.

Key Design Decisions:
- NO CACHING: Always fetches fresh data to ensure dashboard accuracy
- Global ordering: Results sorted by creation date across all patients
- Business rules: Cancelled forms handled at database level (deleted when resent)
- Timezone handling: UTC timestamps in service layer, local time conversion in templates

"""

# ============================================================================
# IMPORTS
# ============================================================================

# Standard library imports
import json
from typing import List, Dict, Optional, Tuple
from datetime import datetime, timedelta, timezone
import logging

# Local application imports
from app.extensions import db
from app.models import User, Patient, FormResult
from app.services.time_service import TimeService
from app.services.result_template_service import ResultTemplateService
from app.services.dashboard_filters import DashboardFilters
from app.services.form_status_service import FormStatusService

# ============================================================================
# LOGGING SETUP
# ============================================================================

# Standard logger for application flow and errors
logger = logging.getLogger(__name__)


# ============================================================================
# DASHBOARD SERVICE CLASS
# ============================================================================

class DashboardService:
    """
    Main service class for dashboard business logic operations.
    
    This service orchestrates the complete dashboard data workflow from database
    queries through template rendering, handling all business rules and data
    transformations.
    
    Responsibilities:
    - Fetching patients and form results from database
    - Applying user-selected filters (date, status, patient, form type)
    - Processing results (adding display names, status text, scores)
    - Grouping results by patient and date for display
    - Handling personal self-evaluation results
    - Preparing template-ready data structures
    
    Cache Strategy:
    - NO CACHING: Always fetches fresh data from database
    - Ensures dashboard always shows current state
    - Avoids stale data issues that could mislead professionals
    """
    
    # ========================================================================
    # SECTION 1: INITIALIZATION
    # ========================================================================
    
    def __init__(self):
        """
        Initialize dashboard service with required dependencies.
        
        Dependencies:
        - TimeService: Handles timezone conversions and date formatting
        - ResultTemplateService: Provides form display names and templates
        """
        self.time_service = TimeService()
        self.result_template_service = ResultTemplateService()
    
    # ========================================================================
    # SECTION 2: PUBLIC API - MAIN DASHBOARD DATA METHODS
    # ========================================================================
    
    def get_dashboard_data(self, professional_id: int, filters: DashboardFilters) -> Dict:
        """
        Get all dashboard data with applied filters.
        
        This is the main entry point for dashboard data retrieval. It orchestrates
        the complete workflow: fetching data, applying filters, processing results,
        and preparing template data.
        
        Cache Strategy: NO CACHING - Always fetch fresh data from database.
        This ensures dashboard always shows current state, avoiding stale data issues.
        
        Args:
            professional_id: The professional's database ID
            filters: DashboardFilters instance containing filter parameters
                - date_range: 'all', 'today', 'week', 'month'
                - status: 'pending', 'completed', 'cancelled', 'expired', or None
                - patient_id: Specific patient ID to filter by, or None
                - form_name: Specific form name to filter by, or None
            
        Returns:
            Dictionary with all dashboard data for template rendering:
            - grouped_patients: List of patient data with grouped results
            - patients: List of all patients for dropdown
            - form_types: List of available form types
            - selected_*: Current filter selections
            - now: Current local time for template
            - js_files: JavaScript files needed for dashboard
        """
        try:
            # Always fetch fresh data - no caching to ensure data accuracy
            logger.debug(f"Fetching fresh dashboard data for professional {professional_id}")
            return self._fetch_dashboard_data(professional_id, filters)
            
        except Exception as e:
            logger.error(f"Error getting dashboard data for professional {professional_id}: {str(e)}", exc_info=True)
            return self._get_error_dashboard_data(filters)
    
    def get_personal_results(self, professional_id: int) -> Optional[Dict]:
        """
        Get personal self-evaluation results for a professional, grouped by date.
        
        Personal results are forms where patient_id is NULL, meaning the professional
        is evaluating themselves. This includes both completed and pending forms so
        users can see their history and continue pending evaluations.
        
        Args:
            professional_id: The professional's database ID
            
        Returns:
            Dictionary with grouped personal results (similar to patient structure):
            - name: Professional's name
            - tests: List of all personal test results
            - tests_by_date: Dictionary grouping tests by date string
            - sorted_dates: List of date strings sorted newest first
            - last_activity: Most recent result timestamp
            Returns None if no personal results exist
        """
        try:
            # Fetch self-evaluation results (patient_id is NULL)
            # Include completed, pending, and cancelled forms
            # - Completed: show for history
            # - Pending: show so users can continue them
            # - Cancelled: show so users can see what was cancelled
            # Use FormStatusService shared query helper to avoid duplication
            results = FormStatusService.query_self_evaluation_forms(
                professional_id=professional_id,
                form_names=None,  # Get all forms
                statuses=['completed', 'pending', 'cancelled'],
                order_by_created_desc=True
            )
            
            if not results:
                return None
            
            # Convert to dictionary format using shared helper method
            result_dicts = []
            for form_result in results:
                result = FormStatusService.form_result_to_dict(form_result, include_token=True)
                result_dicts.append(result)
            
            # Process results (add display names, status, scores, etc.)
            processed_results = self._process_personal_results(result_dicts, professional_id)
            
            # Group by date (similar to patient results)
            grouped_data = self._group_personal_results_by_date(processed_results, professional_id)
            
            logger.debug(f"Fetched {len(processed_results)} personal results for professional {professional_id}")
            return grouped_data
                    
        except Exception as e:
            logger.error(f"Error fetching personal results: {str(e)}", exc_info=True)
            return None
    
    # ========================================================================
    # SECTION 3: DATA FETCHING METHODS
    # ========================================================================
    
    def _fetch_dashboard_data(self, professional_id: int, filters: DashboardFilters) -> Dict:
        """
        Fetch and process dashboard data from database.
        
        This method orchestrates the complete data fetching and processing pipeline:
        1. Fetch patients for the professional
        2. Fetch form results (with optional form name filter)
        3. Apply business rules (e.g., hide cancelled forms)
        4. Apply user-selected filters (date, status, patient)
        5. Process results (add display names, status, scores)
        6. Prepare template-ready data structure
        
        Args:
            professional_id: The professional's database ID
            filters: DashboardFilters instance with filter parameters
            
        Returns:
            Dictionary with processed dashboard data ready for template rendering
        """
        # Step 1: Fetch patients
        patients = self._fetch_patients(professional_id)
        if not patients:
            # Return empty dashboard structure if no patients exist
            return self._get_empty_dashboard_data(filters)
        
        # Step 2: Fetch form results (with form name filter if specified)
        results = self._fetch_form_results(professional_id, filters.form_name)
        
        # Step 3: Apply business rules (e.g., cancelled forms handling)
        results = self._hide_cancelled_forms(results, filters.status)
        
        # Step 4: Apply user-selected filters (date, status, patient)
        filtered_results = self._apply_filters(results, filters, patients)
        
        # Step 5: Process results (add display names, status text, scores, etc.)
        processed_results = self._process_results(filtered_results, patients)
        
        # Step 6: Prepare template data (group by patient, format for rendering)
        return self._prepare_template_data(processed_results, patients, filters)
    
    def _fetch_patients(self, professional_id: int) -> List[Patient]:
        """
        Fetch all patients for a professional.
        
        Args:
            professional_id: The professional's database ID
            
        Returns:
            List of Patient objects belonging to the professional
            Returns empty list on error
        """
        try:
            patients = Patient.query.filter_by(professional_id=professional_id).all()
            logger.debug(f"Fetched {len(patients)} patients for professional {professional_id}")
            return patients
        except Exception as e:
            logger.error(f"Error fetching patients for professional {professional_id}: {str(e)}", exc_info=True)
            return []
    
    def _fetch_form_results(self, professional_id: int, form_name: Optional[str] = None) -> List[Dict]:
        """
        Fetch all form results for a professional in a single optimized query.
        
        Uses a single JOIN query to fetch both FormResult and Patient data together,
        with proper global ordering (newest first across ALL patients). This is more
        efficient than fetching results and patients separately.
        
        Args:
            professional_id: The professional's database ID
            form_name: Optional form name filter (e.g., 'form1', 'form2')
                If None, fetches results for all forms
            
        Returns:
            List of dictionaries containing form result data:
            - id: Form result ID
            - form_name: Name of the form
            - user_identifier: Patient email (used for grouping)
            - professional_id: Professional ID
            - submission_status: Status of the form
            - created_at: Creation timestamp (UTC)
            - form_data: Form response data (JSON string)
            - result_data: Calculated result data (JSON string)
            - short_id: Short identifier for the result
            Returns empty list on error
        """
        try:
            # Single query for all results with proper joins and global ordering
            # JOIN with Patient table to get patient email for grouping
            query = db.session.query(FormResult, Patient).join(
                Patient, FormResult.patient_id == Patient.id
            ).filter(
                FormResult.professional_id == str(professional_id)
            )
            
            # Apply form name filter if specified (at database level for efficiency)
            if form_name:
                query = query.filter(FormResult.form_name == form_name)
            
            # Global ordering - newest first across ALL patients
            # This ensures consistent ordering regardless of patient grouping
            results_with_patients = query.order_by(FormResult.created_at.desc()).all()
            
            # Convert to dictionary format using shared helper method
            results = []
            for form_result, patient in results_with_patients:
                # Use shared helper for consistent serialization
                result = FormStatusService.form_result_to_dict(form_result, include_token=False)
                # Override user_identifier with patient email for consistency
                result['user_identifier'] = patient.email
                # Store patient database ID for proper identification
                result['patient_id'] = patient.id
                results.append(result)
            
            logger.debug(f"Fetched {len(results)} form results in single query with global ordering")
            return results
                    
        except Exception as e:
            logger.error(f"Error fetching form results: {str(e)}", exc_info=True)
            return []
    
    # ========================================================================
    # SECTION 4: FILTERING METHODS
    # ========================================================================
    
    def _hide_cancelled_forms(self, results: List[Dict], status_filter: Optional[str] = None) -> List[Dict]:
        """
        Apply business rule for cancelled forms.
        
        Business Rule: Cancelled forms should be deleted from database when resent,
        so no filtering is needed here. This method exists for clarity and potential
        future business rule changes.
        
        Args:
            results: List of form result dictionaries
            status_filter: Optional status filter (not used here, kept for API consistency)
            
        Returns:
            Results as-is (no filtering applied)
        """
        # No filtering needed - cancelled forms should be deleted from DB when resent
        # This method exists for business rule clarity and potential future changes
        return results
    
    def _apply_filters(self, results: List[Dict], filters: DashboardFilters, patients: List[Patient]) -> List[Dict]:
        """
        Apply all user-selected filters to results.
        
        Filters are applied in sequence:
        1. Date filter (today, week, month, or all)
        2. Status filter (pending, completed, cancelled, expired, or all)
        3. Patient filter (specific patient or all)
        
        All filters must pass for a result to be included. Filters are applied
        in-memory after database fetch for flexibility.
        
        Args:
            results: List of form result dictionaries to filter
            filters: DashboardFilters instance containing filter parameters
            patients: List of Patient objects (used for patient filter lookup)
            
        Returns:
            Filtered list of results that match all filter criteria
            Returns original results on error (fail-safe)
        """
        filtered_results = []
        
        # Create lookup dictionary for efficient patient filtering
        # Key: patient email, Value: Patient object
        patients_by_email = {patient.email: patient for patient in patients}
        
        try:
            for result in results:
                # Keep UTC timestamps throughout service layer
                # Let the template handle display conversion via time_service
                
                # Apply date filter - exclude if doesn't match
                if not self._include_by_date_filter(result, filters.date_range):
                    continue
                
                # Apply status filter - exclude if doesn't match
                if not self._include_by_status_filter(result, filters.status):
                    continue
                
                # Apply patient filter - exclude if doesn't match
                if not self._include_by_patient_filter(result, filters.patient_id, patients_by_email):
                    continue
                
                # All filters passed - include this result
                filtered_results.append(result)
            
            logger.debug(f"Applied filters, {len(filtered_results)} results remaining from {len(results)}")
                
        except Exception as e:
            logger.error(f"Error applying filters: {str(e)}", exc_info=True)
            # Fail-safe: return original results on error
            return results
        
        return filtered_results
    
    def _include_by_date_filter(self, result: Dict, date_range: str) -> bool:
        """
        Check if result should be included based on date filter.
        
        Date filter options:
        - 'all': Include all results (no date filtering)
        - 'today': Include only results from today (local timezone)
        - 'week': Include results from last 7 days (UTC)
        - 'month': Include results from last 30 days (UTC)
        
        Note: 'today' uses local timezone for accurate day comparison, while
        'week' and 'month' use UTC for consistency.
        
        Args:
            result: Form result dictionary with 'created_at' timestamp
            date_range: Date filter value ('all', 'today', 'week', 'month')
            
        Returns:
            True if result should be included, False otherwise
            Returns True on error (fail-safe)
        """
        # No filter or 'all' - include everything
        if not date_range or date_range == 'all':
            return True
            
        try:
            # Get UTC timestamp from result
            created_date_utc = result['created_at']
            # MySQL DATETIME values have no timezone but are stored in UTC.
            # Normalize locally so date comparisons do not fail open.
            if created_date_utc.tzinfo is None:
                created_date_utc = created_date_utc.replace(tzinfo=timezone.utc)
            now_utc = self.time_service.get_current_utc()
            
            if date_range == 'today':
                # For "today" filter, convert both to local timezone for accurate date comparison
                # This ensures "today" means today in the user's timezone, not UTC
                created_local = self.time_service.utc_to_local(created_date_utc)
                now_local = self.time_service.get_current_local()
                return created_local.date() == now_local.date()
                
            elif date_range == 'week':
                # Compare in UTC for consistency
                # Include results from last 7 days
                return created_date_utc >= (now_utc - timedelta(days=7))
                
            elif date_range == 'month':
                # Compare in UTC for consistency
                # Include results from last 30 days
                return created_date_utc >= (now_utc - timedelta(days=30))
            
            # Unknown date_range value - include by default
            return True
            
        except Exception as e:
            logger.error(f"Error in date filter: {str(e)}", exc_info=True)
            # Fail-safe: include result on error
            return True
    
    def _include_by_status_filter(self, result: Dict, status_filter: Optional[str]) -> bool:
        """
        Check if result should be included based on status filter.
        
        Status filter options:
        - None or empty: Include all statuses
        - 'pending': Include only pending forms
        - 'completed': Include only completed forms
        - 'cancelled': Include only cancelled forms
        - 'expired': Include only expired forms
        
        Args:
            result: Form result dictionary with 'submission_status' field
            status_filter: Status filter value or None
            
        Returns:
            True if result should be included, False otherwise
            Returns True on error (fail-safe)
        """
        # No filter - include everything
        if not status_filter:
            return True
            
        try:
            # Get status from result, default to 'pending' if not set
            result_status = result.get('submission_status', 'pending')
            return result_status == status_filter
            
        except Exception as e:
            logger.error(f"Error in status filter: {str(e)}", exc_info=True)
            # Fail-safe: include result on error
            return True
    
    def _include_by_patient_filter(self, result: Dict, patient_id_filter: Optional[str], patients_by_email: Dict) -> bool:
        """
        Check if result should be included based on patient filter.
        
        Patient filter matches results by patient ID. The result's user_identifier
        (patient email) is used to look up the patient, then the patient's ID is
        compared to the filter.
        
        Args:
            result: Form result dictionary with 'user_identifier' field (patient email)
            patient_id_filter: Patient ID to filter by, or None for all patients
            patients_by_email: Dictionary mapping patient email to Patient object
            
        Returns:
            True if result should be included, False otherwise
            Returns True on error (fail-safe)
        """
        # No filter - include everything
        if not patient_id_filter:
            return True
            
        try:
            # Look up patient by email (user_identifier)
            patient = patients_by_email.get(result['user_identifier'])
            
            # Check if patient exists and ID matches filter
            return patient and str(patient.id) == patient_id_filter
            
        except Exception as e:
            logger.error(f"Error in patient filter: {str(e)}", exc_info=True)
            # Fail-safe: include result on error
            return True
    
    # ========================================================================
    # SECTION 5: RESULT PROCESSING METHODS
    # ========================================================================
    
    def _process_results(self, results: List[Dict], patients: List[Patient]) -> List[Dict]:
        """
        Process results to add display information and calculated fields.
        
        This method enriches raw result data with:
        - Form display names (human-readable form names)
        - Status display text (localized status labels)
        - Score data (for form1)
        - Patient names (for display)
        
        Args:
            results: List of raw form result dictionaries
            patients: List of Patient objects (for name lookup)
            
        Returns:
            List of processed result dictionaries with added display fields:
            - form_display_name: Human-readable form name
            - status: Normalized status value
            - status_display: Localized status text
            - score_data: Calculated scores (for form1) or None
            - patient_name: Patient's display name
            Returns original results on error (fail-safe)
        """
        processed_results = []
        
        # Create lookup dictionary for efficient patient name lookup
        patients_by_email = {patient.email: patient for patient in patients}
        
        try:
            for result in results:
                # Create a copy to avoid modifying the original
                processed_result = result.copy()
                
                # Add form display name using ResultTemplateService consistently
                # This ensures form names are displayed consistently across the app
                processed_result['form_display_name'] = self.result_template_service.get_form_display_name(
                    processed_result['form_name']
                )
                
                # Process form1 scores (only form1 has score calculation)
                if processed_result['form_name'] == 'form1' and processed_result['form_data']:
                    processed_result['score_data'] = self._calculate_form1_scores(processed_result['form_data'])
                else:
                    processed_result['score_data'] = None
                
                # Determine and set normalized status
                processed_result['status'] = self._determine_status(processed_result)
                processed_result['status_display'] = self._get_status_display_text(processed_result['status'])
                
                # Set patient name for display
                patient = patients_by_email.get(processed_result['user_identifier'])
                processed_result['patient_name'] = patient.name if patient else processed_result['user_identifier']
                
                processed_results.append(processed_result)
            
            logger.debug(f"Processed {len(processed_results)} results")
                
        except Exception as e:
            logger.error(f"Error processing results: {str(e)}", exc_info=True)
            # Fail-safe: return original results on error
            return results
        
        return processed_results
    
    def _process_personal_results(self, results: List[Dict], professional_id: int) -> List[Dict]:
        """
        Process personal self-evaluation results to add display information.
        
        Similar to _process_results but for personal evaluations. Uses professional's
        name instead of patient name.
        
        Args:
            results: List of raw personal result dictionaries
            professional_id: Professional's database ID (for name lookup)
            
        Returns:
            List of processed result dictionaries with added display fields
            Returns original results on error (fail-safe)
        """
        processed_results = []
        
        # Get professional info for name display
        professional = db.session.get(User, professional_id)
        professional_name = professional.full_name if professional and professional.full_name else "Você"
        
        try:
            for result in results:
                # Create a copy to avoid modifying the original
                processed_result = result.copy()
                
                # Add form display name using ResultTemplateService consistently
                processed_result['form_display_name'] = self.result_template_service.get_form_display_name(
                    processed_result['form_name']
                )
                
                # Process form1 scores (only form1 has score calculation)
                if processed_result['form_name'] == 'form1' and processed_result['form_data']:
                    processed_result['score_data'] = self._calculate_form1_scores(processed_result['form_data'])
                else:
                    processed_result['score_data'] = None
                
                # Determine and set normalized status
                processed_result['status'] = self._determine_status(processed_result)
                processed_result['status_display'] = self._get_status_display_text(processed_result['status'])
                
                # Set patient name (for self-evaluations, use professional name)
                processed_result['patient_name'] = professional_name
                
                processed_results.append(processed_result)
            
            logger.debug(f"Processed {len(processed_results)} personal results")
                
        except Exception as e:
            logger.error(f"Error processing personal results: {str(e)}", exc_info=True)
            # Fail-safe: return original results on error
            return results
        
        return processed_results
    
    def _calculate_form1_scores(self, form_data: str) -> Optional[Dict]:
        """
        Calculate scores for form1 using the latest scoring algorithm.
        
        Form1 (Escala de Estágios de Mudança) has a specific scoring algorithm
        that processes responses and calculates stage scores. This method delegates
        to the form1 scoring module to ensure we always use the latest algorithm.
        
        Args:
            form_data: JSON string containing form responses
            
        Returns:
            Dictionary containing calculated scores, or None on error
        """
        try:
            # Import here to avoid circular dependencies
            from app.blueprints.forms.form1.scoring import process_responses
            
            # Process responses using latest scoring algorithm
            answers = json.loads(form_data) if isinstance(form_data, str) else form_data
            latest_result_data = process_responses(answers)
            return latest_result_data['scores']
            
        except Exception as e:
            logger.error(f"Error calculating form1 scores: {str(e)}", exc_info=True)
            return None
    
    def _determine_status(self, result: Dict) -> str:
        """
        Determine the normalized status of a form result.
        
        Handles legacy records where submission_status might not be set or might
        have invalid values. Normalizes status to one of: 'pending', 'completed',
        'cancelled', 'expired'.
        
        Business Logic:
        - If submission_status is set and valid, use it
        - If submission_status is not set, infer from form_data:
          * Has form_data -> 'completed'
          * No form_data -> 'pending'
        - If submission_status is invalid, default to 'pending'
        
        Args:
            result: Form result dictionary with 'submission_status' and 'form_data'
            
        Returns:
            Normalized status string: 'pending', 'completed', 'cancelled', or 'expired'
        """
        status = result.get('submission_status')
        
        # If submission_status is not set (for older records), determine status
        if not status:
            if result.get('form_data'):  # If we have form data, it's completed
                status = 'completed'
            else:
                status = 'pending'  # Default to pending if no data
        
        # Handle legacy records where submission_status wasn't set properly
        # Ensure status is one of the valid values
        if status not in ['pending', 'completed', 'cancelled', 'expired']:
            status = 'pending'
        
        return status
    
    def _get_status_display_text(self, status: str) -> str:
        """
        Get localized display text for a status value.
        
        Args:
            status: Normalized status value ('pending', 'completed', 'cancelled', 'expired')
            
        Returns:
            Localized status text in Portuguese, or 'Pendente' as default
        """
        status_map = {
            'completed': 'Concluído',
            'cancelled': 'Cancelado',
            'expired': 'Expirado',
            'pending': 'Pendente'
        }
        return status_map.get(status, 'Pendente')
    
    # ========================================================================
    # SECTION 6: GROUPING AND AGGREGATION METHODS
    # ========================================================================
    
    def _group_results_by_patient(self, results: List[Dict]) -> List[Dict]:
        """
        Group results by patient and sort by most recent activity.
        
        This method transforms a flat list of results into a hierarchical structure
        grouped by patient. Each patient entry contains:
        - Patient information (name, ID)
        - List of all tests for that patient
        - Tests grouped by date for display
        - Last activity timestamp
        
        Business Logic:
        - Patients are sorted by most recent activity (newest first)
        - Tests within each patient are sorted by creation date (newest first)
        - Tests are grouped by date (local timezone) for display
        - Dates are sorted newest first
        
        This business logic was previously in the template but has been moved here
        to keep templates simple and maintainable.
        
        Args:
            results: List of processed form result dictionaries
            
        Returns:
            List of patient dictionaries, each containing:
            - name: Patient name
            - id: Patient identifier (email)
            - tests: List of all test results for this patient
            - tests_by_date: Dictionary grouping tests by date string
            - sorted_dates: List of date strings sorted newest first
            - last_activity: Most recent result timestamp
            Returns empty list on error
        """
        try:
            if not results:
                return []
            
            # Step 1: Group results by patient (using user_identifier/email for grouping)
            grouped_results = {}
            for result in results:
                user_identifier = result['user_identifier']
                # Use actual patient database ID (not email) for the id field
                patient_db_id = result.get('patient_id')
                
                # Initialize patient entry if first time seeing this patient
                if user_identifier not in grouped_results:
                    grouped_results[user_identifier] = {
                        'name': result['patient_name'],
                        'tests': [],
                        'last_activity': result['created_at'],
                        'id': patient_db_id if patient_db_id is not None else user_identifier  # Use database ID, fallback to email if missing
                    }
                
                # Add test to patient's list
                grouped_results[user_identifier]['tests'].append(result)
                
                # Update last activity if this result is newer
                if result['created_at'] > grouped_results[user_identifier]['last_activity']:
                    grouped_results[user_identifier]['last_activity'] = result['created_at']
            
            # Step 2: Sort tests within each patient and group by date
            for patient_data in grouped_results.values():
                # Sort tests by created_at (newest first)
                sorted_tests = sorted(
                    patient_data['tests'], 
                    key=lambda x: x['created_at'], 
                    reverse=True
                )
                patient_data['tests'] = sorted_tests
                
                # Group tests by date (newest dates first)
                tests_by_date = {}
                date_objects = {}  # Store actual date objects for accurate sorting
                
                for test in sorted_tests:
                    # Use time_service for consistent date formatting (converts to local time)
                    # This ensures dates are displayed in user's timezone
                    test_date_str = self.time_service.format_datetime(test['created_at'], 'date-full')
                    test_date_obj = self.time_service.utc_to_local(test['created_at']).date()
                    
                    # Initialize date group if first time seeing this date
                    if test_date_str not in tests_by_date:
                        tests_by_date[test_date_str] = []
                        date_objects[test_date_str] = test_date_obj
                    
                    tests_by_date[test_date_str].append(test)
                
                # Convert to list of dates sorted newest first (by actual date objects)
                # Using date objects ensures correct chronological sorting
                sorted_dates = sorted(tests_by_date.keys(), key=lambda x: date_objects[x], reverse=True)
                
                # Store the grouped and sorted data
                patient_data['tests_by_date'] = tests_by_date
                patient_data['sorted_dates'] = sorted_dates
            
            # Step 3: Convert to list and sort patients by most recent activity (newest first)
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
    
    def _group_personal_results_by_date(self, results: List[Dict], professional_id: int) -> Dict:
        """
        Group personal results by date, similar to patient results grouping.
        
        Personal results are self-evaluations, so they're grouped under a single
        "patient" (the professional themselves). The structure matches the patient
        card format for consistency in the UI.
        
        Args:
            results: List of processed personal result dictionaries
            professional_id: Professional's database ID (for name lookup)
            
        Returns:
            Dictionary with grouped data structure matching patient card format:
            - name: Professional's name
            - tests: List of all personal test results
            - tests_by_date: Dictionary grouping tests by date string
            - sorted_dates: List of date strings sorted newest first
            - last_activity: Most recent result timestamp
            Returns None if no results or on error
        """
        try:
            if not results:
                return None
            
            # Get professional info for name display
            professional = db.session.get(User, professional_id)
            professional_name = professional.full_name if professional and professional.full_name else "Você"
            
            # Sort tests by created_at (newest first)
            sorted_tests = sorted(
                results, 
                key=lambda x: x['created_at'], 
                reverse=True
            )
            
            # Group tests by date (newest dates first)
            tests_by_date = {}
            date_objects = {}  # Store actual date objects for accurate sorting
            
            for test in sorted_tests:
                # Use time_service for consistent date formatting (converts to local time)
                test_date_str = self.time_service.format_datetime(test['created_at'], 'date-full')
                test_date_obj = self.time_service.utc_to_local(test['created_at']).date()
                
                # Initialize date group if first time seeing this date
                if test_date_str not in tests_by_date:
                    tests_by_date[test_date_str] = []
                    date_objects[test_date_str] = test_date_obj
                tests_by_date[test_date_str].append(test)
            
            # Convert to list of dates sorted newest first (by actual date objects)
            sorted_dates = sorted(tests_by_date.keys(), key=lambda x: date_objects[x], reverse=True)
            
            # Get last activity (most recent result)
            last_activity = sorted_tests[0]['created_at'] if sorted_tests else None
            
            return {
                'name': professional_name,
                'tests': sorted_tests,
                'tests_by_date': tests_by_date,
                'sorted_dates': sorted_dates,
                'last_activity': last_activity
            }
            
        except Exception as e:
            logger.error(f"Error grouping personal results by date: {str(e)}", exc_info=True)
            return None
    
    # ========================================================================
    # SECTION 7: TEMPLATE DATA PREPARATION METHODS
    # ========================================================================
    
    def _prepare_template_data(self, results: List[Dict], patients: List[Patient], filters: DashboardFilters) -> Dict:
        """
        Prepare all data needed for template rendering.
        
        This method assembles the complete data structure that the dashboard template
        expects, including:
        - Grouped patient results (pre-processed for display)
        - Patient list for dropdown
        - Form types for filter dropdown
        - Current filter selections (for maintaining filter state)
        - Current time (for relative time displays)
        - JavaScript files needed for dashboard functionality
        
        Args:
            results: List of processed form result dictionaries
            patients: List of Patient objects
            filters: DashboardFilters instance with current filter selections
            
        Returns:
            Dictionary with all template data:
            - grouped_patients: Pre-processed patient data with grouped results
            - patients: List of patients for dropdown (id, name)
            - form_types: List of form types for dropdown (name, display_name)
            - selected_*: Current filter selections
            - now: Current local time (timezone-naive for template)
            - js_files: JavaScript component files needed
        """
        # Format patient list for dropdown (id, name pairs)
        patient_list = [{'id': str(p.id), 'name': p.name} for p in patients]
        
        # Get form types using ResultTemplateService consistently
        # This ensures form names are displayed consistently across the app
        form_types = [
            {'name': 'form1', 'display_name': self.result_template_service.get_form_display_name('form1')},
            {'name': 'form2', 'display_name': self.result_template_service.get_form_display_name('form2')},
            {'name': 'form3', 'display_name': self.result_template_service.get_form_display_name('form3')},
            {'name': 'form4', 'display_name': self.result_template_service.get_form_display_name('form4')}
        ]
        
        # Group and sort results by patient (Business Logic)
        # This pre-processes data so template doesn't need complex logic
        grouped_patients = self._group_results_by_patient(results)
        
        return {
            'grouped_patients': grouped_patients,  # Pre-processed data for template
            'patients': patient_list,
            'form_types': form_types,
            'selected_patient_id': filters.patient_id,
            'selected_form_name': filters.form_name,
            'date_range': filters.date_range,
            'status': filters.status,
            'now': self.time_service.get_current_local().replace(tzinfo=None),  # Timezone-naive for template
            'js_files': ['components/Search', 'components/TabToggle']
        }
    
    def _get_empty_dashboard_data(self, filters: DashboardFilters) -> Dict:
        """
        Return empty dashboard data structure when no patients exist.
        
        This ensures the template always receives a consistent data structure,
        even when there are no patients or results to display.
        
        Args:
            filters: DashboardFilters instance with current filter selections
            
        Returns:
            Dictionary with empty dashboard structure matching _prepare_template_data format
        """
        return {
            'grouped_patients': [],  # Empty list - no patients
            'patients': [],  # Empty list - no patients for dropdown
            'form_types': [
                # Still provide form types for filter dropdown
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
        """
        Return error dashboard data structure when exceptions occur.
        
        This provides a safe fallback when database errors or other exceptions
        occur. The template can display an error message while maintaining the
        filter state so users don't lose their selections.
        
        Args:
            filters: DashboardFilters instance with current filter selections
            
        Returns:
            Dictionary with error dashboard structure:
            - Empty data lists
            - Hardcoded form display names (in case ResultTemplateService fails)
            - Current filter selections (preserved)
            - Error message for display
        """
        logger.error("Returning error dashboard data due to exception")
        return {
            'grouped_patients': [],  # Empty list - error state
            'patients': [],  # Empty list - error state
            'form_types': [
                # Hardcoded fallback names in case ResultTemplateService fails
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
