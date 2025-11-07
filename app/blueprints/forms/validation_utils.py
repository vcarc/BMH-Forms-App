"""
Validation utilities for form answers.

This module provides form-aware validation that reads validation rules
directly from each form's questions module (single source of truth).

Instead of hardcoding validation ranges, we dynamically import each form's
MIN_ANSWER and MAX_ANSWER constants, ensuring consistency across the application.
"""

import importlib
import logging
from typing import Tuple, Optional

logger = logging.getLogger(__name__)


def get_form_validation_range(form_name: str) -> Tuple[Optional[int], Optional[int]]:
    """
    Get validation range from form's questions module.
    
    This function dynamically imports the form's questions module and reads
    the MIN_ANSWER and MAX_ANSWER constants that define the valid answer range.
    
    Args:
        form_name: Name of the form (e.g., 'form1', 'form2', etc.)
        
    Returns:
        Tuple of (min_value, max_value) or (None, None) if not found
        
    Examples:
        >>> get_form_validation_range('form1')
        (1, 5)
        >>> get_form_validation_range('form3')
        (0, 4)
    """
    try:
        # Dynamically import the form's questions module
        questions_module = importlib.import_module(f'app.blueprints.forms.{form_name}.questions')
        
        # Get validation range from module constants
        min_value = getattr(questions_module, 'MIN_ANSWER', None)
        max_value = getattr(questions_module, 'MAX_ANSWER', None)
        
        if min_value is None or max_value is None:
            logger.error(
                f"Missing MIN_ANSWER or MAX_ANSWER in {form_name}/questions.py. "
                f"Please add these constants to define the valid answer range."
            )
            return None, None
            
        return min_value, max_value
        
    except ImportError as e:
        logger.error(f"Could not import questions module for {form_name}: {e}")
        return None, None
    except Exception as e:
        logger.error(f"Unexpected error loading validation config for {form_name}: {e}")
        return None, None


def validate_answer(form_name: str, answer: int) -> Tuple[bool, Optional[str]]:
    """
    Validate an answer for a specific form.
    
    This is the main validation function that should be used throughout the application
    when validating user answers. It ensures that the answer falls within the valid
    range defined in the form's questions module.
    
    Args:
        form_name: Name of the form
        answer: Answer value to validate (should be an integer)
        
    Returns:
        Tuple of (is_valid, error_message)
        - is_valid: True if answer is valid, False otherwise
        - error_message: None if valid, descriptive error string if invalid
        
    Examples:
        >>> validate_answer('form1', 3)
        (True, None)
        >>> validate_answer('form1', 0)
        (False, 'Invalid answer 0 for form1. Expected range: 1-5')
        >>> validate_answer('form1', 6)
        (False, 'Invalid answer 6 for form1. Expected range: 1-5')
    """
    min_val, max_val = get_form_validation_range(form_name)
    
    if min_val is None or max_val is None:
        return False, f"Validation config not found for {form_name}"
    
    if answer < min_val or answer > max_val:
        return False, (
            f"Invalid answer {answer} for {form_name}. "
            f"Expected range: {min_val}-{max_val}"
        )
    
    return True, None


def is_valid_answer(form_name: str, answer: int) -> bool:
    """
    Quick boolean check if answer is valid for a form.
    
    This is a convenience function for cases where you only need to know
    if the answer is valid or not, without needing the error message.
    
    Args:
        form_name: Name of the form
        answer: Answer value to validate
        
    Returns:
        bool: True if answer is valid, False otherwise
        
    Examples:
        >>> is_valid_answer('form1', 3)
        True
        >>> is_valid_answer('form1', 0)
        False
    """
    is_valid, _ = validate_answer(form_name, answer)
    return is_valid


def get_form_scale_description(form_name: str) -> str:
    """
    Get a human-readable description of the form's answer scale.
    
    Args:
        form_name: Name of the form
        
    Returns:
        str: Description of the scale (e.g., "1-5" or "0-4")
    """
    min_val, max_val = get_form_validation_range(form_name)
    
    if min_val is None or max_val is None:
        return "Unknown scale"
    
    return f"{min_val}-{max_val}"

