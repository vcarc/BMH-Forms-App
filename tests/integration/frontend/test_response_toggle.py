"""
Test for ResponseToggle ES6 module functionality
"""
import pytest
import os
import re

class TestResponseToggleModule:
    """Test ResponseToggle ES6 module structure and imports"""
    
    def test_response_toggle_file_exists(self):
        """Test that ResponseToggle.js file exists"""
        file_path = "app/static/js/components/ResponseToggle.js"
        assert os.path.exists(file_path), f"ResponseToggle.js file not found at {file_path}"
    
    def test_response_toggle_es6_export_structure(self):
        """Test that ResponseToggle.js has proper ES6 export structure"""
        file_path = "app/static/js/components/ResponseToggle.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 export class
        assert 'export class ResponseToggle' in content, "ResponseToggle should use ES6 export class"
        
        # Check for default export
        assert 'export default ResponseToggle' in content, "ResponseToggle should have default export"
        
        # Check that there's NO global window export (we removed it)
        assert 'window.ResponseToggle' not in content, "ResponseToggle should not have global window export"
    
    def test_response_toggle_template_imports(self):
        """Test that templates use ES6 import for ResponseToggle"""
        template_files = [
            "app/templates/results/form2/view_result.html",
            "app/templates/results/form3/view_result.html", 
            "app/templates/results/form4/view_result.html"
        ]
        
        for template_file in template_files:
            if os.path.exists(template_file):
                with open(template_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                
                # Check for ES6 import
                assert 'import ResponseToggle from' in content, f"{template_file} should use ES6 import"
                assert 'type="module"' in content, f"{template_file} should use type='module'"
    
    def test_response_toggle_no_legacy_code(self):
        """Test that ResponseToggle.js has no leftover legacy code"""
        file_path = "app/static/js/components/ResponseToggle.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for no legacy patterns
        legacy_patterns = [
            'window.ResponseToggle',
            'module.exports',
            'typeof module',
            'typeof exports'
        ]
        
        for pattern in legacy_patterns:
            assert pattern not in content, f"ResponseToggle.js should not contain legacy pattern: {pattern}" 