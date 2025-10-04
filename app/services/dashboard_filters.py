"""
Dashboard Filters - Type-safe filter handling for dashboard queries.
"""

from typing import Optional, List
from dataclasses import dataclass
from enum import Enum
import logging

logger = logging.getLogger(__name__)

class DateRange(Enum):
    """Enum for date range filters."""
    ALL = 'all'
    TODAY = 'today'
    WEEK = 'week'
    MONTH = 'month'

class FormStatus(Enum):
    """Enum for form status filters."""
    PENDING = 'pending'
    COMPLETED = 'completed'
    CANCELLED = 'cancelled'
    EXPIRED = 'expired'

class FormName(Enum):
    """Enum for form name filters."""
    FORM1 = 'form1'
    FORM2 = 'form2'
    FORM3 = 'form3'
    FORM4 = 'form4'

@dataclass
class DashboardFilters:
    """
    Type-safe filter container for dashboard queries.
    """
    patient_id: Optional[str] = None
    form_name: Optional[str] = None
    date_range: str = 'all'
    status: Optional[str] = None
    
    def __post_init__(self):
        """Validate filter values after initialization."""
        self._validate_filters()
    
    def _validate_filters(self):
        """Validate that filter values are within allowed ranges."""
        # Validate date_range
        if self.date_range not in [dr.value for dr in DateRange]:
            logger.warning(f"Invalid date_range '{self.date_range}', defaulting to 'all'")
            self.date_range = DateRange.ALL.value
        
        # Validate status
        if self.status and self.status not in [fs.value for fs in FormStatus]:
            logger.warning(f"Invalid status '{self.status}', defaulting to None")
            self.status = None
        
        # Validate form_name
        if self.form_name and self.form_name not in [fn.value for fn in FormName]:
            logger.warning(f"Invalid form_name '{self.form_name}', defaulting to None")
            self.form_name = None
    
    @classmethod
    def from_request_args(cls, request_args) -> 'DashboardFilters':
        """
        Create DashboardFilters from Flask request arguments.
        
        Args:
            request_args: Flask request.args object
            
        Returns:
            DashboardFilters instance
        """
        return cls(
            patient_id=request_args.get('patient_id'),
            form_name=request_args.get('form_name'),
            date_range=request_args.get('date_range', 'all'),
            status=request_args.get('status')
        )
    
    def to_dict(self) -> dict:
        """Convert filters to dictionary for template rendering."""
        return {
            'patient_id': self.patient_id,
            'form_name': self.form_name,
            'date_range': self.date_range,
            'status': self.status
        }
    
    def has_filters(self) -> bool:
        """Check if any filters are applied."""
        return any([
            self.patient_id,
            self.form_name,
            self.date_range != 'all',
            self.status
        ])
    
    def get_cache_key(self, professional_id: int) -> str:
        """
        Generate a cache key for these filters.
        
        Args:
            professional_id: The professional's database ID
            
        Returns:
            String cache key
        """
        key_parts = [
            f"dashboard:{professional_id}",
            f"patient:{self.patient_id or 'all'}",
            f"form:{self.form_name or 'all'}",
            f"date:{self.date_range}",
            f"status:{self.status or 'all'}"
        ]
        return ":".join(key_parts)
