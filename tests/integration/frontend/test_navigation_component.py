"""
Test for NavigationComponent ES6 module functionality
"""
import pytest
import os
import re

class TestNavigationComponentModule:
    """Test NavigationComponent ES6 module structure and imports"""
    
    def test_navigation_component_file_exists(self):
        """Test that NavigationComponent.js file exists"""
        file_path = "app/static/js/components/NavigationComponent.js"
        assert os.path.exists(file_path), f"NavigationComponent.js file not found at {file_path}"
    
    def test_navigation_component_es6_export_structure(self):
        """Test that NavigationComponent.js has proper ES6 export structure"""
        file_path = "app/static/js/components/NavigationComponent.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 export class
        assert 'export class NavigationComponent' in content, "NavigationComponent should use ES6 export class"
        
        # Check that there's NO global window export (we removed it)
        assert 'window.NavigationComponent' not in content, "NavigationComponent should not have global window export"
    
    def test_navigation_component_imported_by_formspa(self):
        """Test that FormSPA.js imports NavigationComponent correctly"""
        file_path = "app/static/js/components/FormSPA.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 import
        assert 'import { NavigationComponent } from' in content, "FormSPA should import NavigationComponent with ES6 import"
        assert './NavigationComponent.js' in content, "FormSPA should import from correct path"
    
    def test_navigation_component_no_legacy_code(self):
        """Test that NavigationComponent.js has no leftover legacy code"""
        file_path = "app/static/js/components/NavigationComponent.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for no legacy patterns
        legacy_patterns = [
            'window.NavigationComponent',
            'module.exports',
            'typeof module',
            'typeof exports'
        ]
        
        for pattern in legacy_patterns:
            assert pattern not in content, f"NavigationComponent.js should not contain legacy pattern: {pattern}"
    
    def test_navigation_component_class_structure(self):
        """Test that NavigationComponent has expected methods"""
        file_path = "app/static/js/components/NavigationComponent.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for expected methods
        expected_methods = [
            'constructor',
            'setupEventListeners',
            'handleFormSubmit',
            'handleBackNavigation',
            'navigateToIntro',
            'navigateToQuestion',
            'updateButtonText'
        ]
        
        for method in expected_methods:
            assert method in content, f"NavigationComponent should have method: {method}" 