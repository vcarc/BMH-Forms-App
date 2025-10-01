"""
Test for ProgressTracker ES6 module functionality
"""
import pytest
import os
import re

class TestProgressTrackerModule:
    """Test ProgressTracker ES6 module structure and imports"""
    
    def test_progress_tracker_file_exists(self):
        """Test that progressTracker.js file exists"""
        file_path = "app/static/js/progressTracker.js"
        assert os.path.exists(file_path), f"progressTracker.js file not found at {file_path}"
    
    def test_progress_tracker_es6_export_structure(self):
        """Test that progressTracker.js has proper ES6 export structure"""
        file_path = "app/static/js/progressTracker.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 export class
        assert 'export class ProgressTracker' in content, "ProgressTracker should use ES6 export class"
        
        # Check that there's NO global window export (we removed it)
        assert 'window.ProgressTracker' not in content, "ProgressTracker should not have global window export"
    
    def test_progress_tracker_imported_by_formspa(self):
        """Test that FormSPA.js imports ProgressTracker correctly"""
        file_path = "app/static/js/components/FormSPA.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 import
        assert 'import { ProgressTracker } from' in content, "FormSPA should import ProgressTracker with ES6 import"
        assert '../progressTracker.js' in content, "FormSPA should import from correct path"
    
    def test_progress_tracker_no_legacy_code(self):
        """Test that progressTracker.js has no leftover legacy code"""
        file_path = "app/static/js/progressTracker.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for no legacy patterns
        legacy_patterns = [
            'window.ProgressTracker',
            'module.exports',
            'typeof module',
            'typeof exports'
        ]
        
        for pattern in legacy_patterns:
            assert pattern not in content, f"progressTracker.js should not contain legacy pattern: {pattern}"
    
    def test_progress_tracker_class_structure(self):
        """Test that ProgressTracker has expected methods"""
        file_path = "app/static/js/progressTracker.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for expected methods
        expected_methods = [
            'constructor',
            'updateProgress',
            'isLastQuestionCheck',
            'getCurrentQuestion',
            'getTotalQuestions',
            'getPercentageComplete'
        ]
        
        for method in expected_methods:
            assert method in content, f"ProgressTracker should have method: {method}"
    
    def test_progress_tracker_constructor_logic(self):
        """Test that ProgressTracker constructor has expected logic"""
        file_path = "app/static/js/progressTracker.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for expected constructor elements
        expected_elements = [
            'progress-bar',
            'progress-percentage',
            'total-questions',
            'current-question',
            'is-last-question'
        ]
        
        for element in expected_elements:
            assert f"getElementById('{element}')" in content, f"ProgressTracker should look for element: {element}" 