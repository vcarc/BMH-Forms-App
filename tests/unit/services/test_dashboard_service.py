"""
Unit tests for DashboardService.
"""

import pytest
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime, timezone
from app.services.dashboard_service import DashboardService
from app.services.dashboard_filters import DashboardFilters, DateRange, FormStatus, FormName


class TestDashboardService:
    """Test cases for DashboardService."""
    
    def setup_method(self):
        """Set up test fixtures."""
        self.service = DashboardService()
        self.professional_id = 1
        self.filters = DashboardFilters()
    
    def test_init(self):
        """Test service initialization."""
        assert self.service.time_service is not None
        assert self.service.result_template_service is not None
        assert self.service.cache_service is not None
        assert self.service._cache_ttl == 300
    
    def test_get_dashboard_data_with_empty_patients(self):
        """Test dashboard data when no patients exist."""
        with patch.object(self.service, '_fetch_patients', return_value=[]):
            result = self.service.get_dashboard_data(self.professional_id, self.filters)
            
            assert result['results'] == []
            assert result['patients'] == []
            assert 'form_types' in result
            assert 'now' in result
            assert 'js_files' in result
    
    def test_get_dashboard_data_with_cached_data(self):
        """Test dashboard data when cached data exists."""
        cached_data = {'results': [], 'patients': [], 'form_types': []}
        
        with patch.object(self.service, '_get_cached_data', return_value=cached_data):
            result = self.service.get_dashboard_data(self.professional_id, self.filters)
            
            assert result == cached_data
    
    def test_fetch_patients_success(self):
        """Test successful patient fetching."""
        mock_patient1 = Mock()
        mock_patient1.id = 1
        mock_patient1.name = "Patient 1"
        
        mock_patient2 = Mock()
        mock_patient2.id = 2
        mock_patient2.name = "Patient 2"
        
        mock_patients = [mock_patient1, mock_patient2]
        
        with patch('app.services.dashboard_service.Patient') as mock_patient_model:
            mock_patient_model.query.filter_by.return_value.all.return_value = mock_patients
            
            result = self.service._fetch_patients(self.professional_id)
            
            assert len(result) == 2
            assert result[0].name == "Patient 1"
            assert result[1].name == "Patient 2"
    
    def test_fetch_patients_error(self):
        """Test patient fetching with error."""
        with patch('app.services.dashboard_service.Patient') as mock_patient_model:
            mock_patient_model.query.filter_by.side_effect = Exception("Database error")
            
            result = self.service._fetch_patients(self.professional_id)
            
            assert result == []
    
    def test_include_by_date_filter_today(self):
        """Test date filter for today."""
        now = datetime.now(timezone.utc)
        result = {
            'created_at': now,
            'form_name': 'form1'
        }
        
        with patch.object(self.service.time_service, 'get_current_local', return_value=now):
            assert self.service._include_by_date_filter(result, 'today') == True
    
    def test_include_by_date_filter_week(self):
        """Test date filter for week."""
        from datetime import timedelta
        now = datetime.now(timezone.utc)
        week_ago = now - timedelta(days=7)
        result = {
            'created_at': week_ago,
            'form_name': 'form1'
        }
        
        with patch.object(self.service.time_service, 'get_current_local', return_value=now):
            assert self.service._include_by_date_filter(result, 'week') == True
    
    def test_include_by_status_filter(self):
        """Test status filter."""
        result = {'submission_status': 'completed'}
        
        assert self.service._include_by_status_filter(result, 'completed') == True
        assert self.service._include_by_status_filter(result, 'pending') == False
        assert self.service._include_by_status_filter(result, None) == True
    
    def test_include_by_patient_filter(self):
        """Test patient filter."""
        result = {'user_identifier': 'patient@example.com'}
        patients_by_email = {
            'patient@example.com': Mock(id=1),
            'other@example.com': Mock(id=2)
        }
        
        assert self.service._include_by_patient_filter(result, '1', patients_by_email) == True
        assert self.service._include_by_patient_filter(result, '2', patients_by_email) == False
        assert self.service._include_by_patient_filter(result, None, patients_by_email) == True
    
    def test_determine_status_completed(self):
        """Test status determination for completed forms."""
        result = {'submission_status': 'completed', 'form_data': 'some data'}
        assert self.service._determine_status(result) == 'completed'
    
    def test_determine_status_pending(self):
        """Test status determination for pending forms."""
        result = {'submission_status': 'pending', 'form_data': None}
        assert self.service._determine_status(result) == 'pending'
    
    def test_determine_status_legacy_completed(self):
        """Test status determination for legacy completed forms."""
        result = {'submission_status': None, 'form_data': 'some data'}
        assert self.service._determine_status(result) == 'completed'
    
    def test_determine_status_legacy_pending(self):
        """Test status determination for legacy pending forms."""
        result = {'submission_status': None, 'form_data': None}
        assert self.service._determine_status(result) == 'pending'
    
    def test_get_status_display_text(self):
        """Test status display text mapping."""
        assert self.service._get_status_display_text('completed') == 'Concluído'
        assert self.service._get_status_display_text('pending') == 'Pendente'
        assert self.service._get_status_display_text('cancelled') == 'Cancelado'
        assert self.service._get_status_display_text('expired') == 'Expirado'
        assert self.service._get_status_display_text('unknown') == 'Pendente'


class TestDashboardFilters:
    """Test cases for DashboardFilters."""
    
    def test_init_default(self):
        """Test default filter initialization."""
        filters = DashboardFilters()
        assert filters.patient_id is None
        assert filters.form_name is None
        assert filters.date_range == 'all'
        assert filters.status is None
    
    def test_init_with_values(self):
        """Test filter initialization with values."""
        filters = DashboardFilters(
            patient_id='1',
            form_name='form1',
            date_range='today',
            status='completed'
        )
        assert filters.patient_id == '1'
        assert filters.form_name == 'form1'
        assert filters.date_range == 'today'
        assert filters.status == 'completed'
    
    def test_validation_invalid_date_range(self):
        """Test validation with invalid date range."""
        filters = DashboardFilters(date_range='invalid')
        assert filters.date_range == 'all'  # Should default to 'all'
    
    def test_validation_invalid_status(self):
        """Test validation with invalid status."""
        filters = DashboardFilters(status='invalid')
        assert filters.status is None  # Should default to None
    
    def test_validation_invalid_form_name(self):
        """Test validation with invalid form name."""
        filters = DashboardFilters(form_name='invalid')
        assert filters.form_name is None  # Should default to None
    
    def test_from_request_args(self):
        """Test creating filters from request args."""
        mock_args = Mock()
        mock_args.get.side_effect = lambda key, default=None: {
            'patient_id': '1',
            'form_name': 'form1',
            'date_range': 'today',
            'status': 'completed'
        }.get(key, default)
        
        filters = DashboardFilters.from_request_args(mock_args)
        
        assert filters.patient_id == '1'
        assert filters.form_name == 'form1'
        assert filters.date_range == 'today'
        assert filters.status == 'completed'
    
    def test_to_dict(self):
        """Test converting filters to dictionary."""
        filters = DashboardFilters(
            patient_id='1',
            form_name='form1',
            date_range='today',
            status='completed'
        )
        
        result = filters.to_dict()
        
        assert result == {
            'patient_id': '1',
            'form_name': 'form1',
            'date_range': 'today',
            'status': 'completed'
        }
    
    def test_has_filters(self):
        """Test checking if filters are applied."""
        # No filters
        filters = DashboardFilters()
        assert not filters.has_filters()
        
        # With filters
        filters = DashboardFilters(patient_id='1')
        assert filters.has_filters()
        
        filters = DashboardFilters(form_name='form1')
        assert filters.has_filters()
        
        filters = DashboardFilters(date_range='today')
        assert filters.has_filters()
        
        filters = DashboardFilters(status='completed')
        assert filters.has_filters()
    
    def test_get_cache_key(self):
        """Test cache key generation."""
        filters = DashboardFilters(
            patient_id='1',
            form_name='form1',
            date_range='today',
            status='completed'
        )
        
        cache_key = filters.get_cache_key(123)
        
        assert cache_key == "dashboard:123:patient:1:form:form1:date:today:status:completed"
