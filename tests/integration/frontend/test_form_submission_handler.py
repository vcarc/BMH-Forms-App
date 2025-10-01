"""
Test for FormSubmissionHandler ES6 module functionality
"""
import pytest
import os
import re

class TestFormSubmissionHandlerModule:
    """Test FormSubmissionHandler ES6 module structure and imports"""
    
    def test_form_submission_handler_file_exists(self):
        """Test that formSubmissionHandler.js file exists"""
        file_path = "app/static/js/utils/formSubmissionHandler.js"
        assert os.path.exists(file_path), f"formSubmissionHandler.js file not found at {file_path}"
    
    def test_form_submission_handler_es6_export_structure(self):
        """Test that formSubmissionHandler.js has proper ES6 export structure"""
        file_path = "app/static/js/utils/formSubmissionHandler.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 export class
        assert 'export class FormSubmissionHandler' in content, "FormSubmissionHandler should use ES6 export class"
        
        # Check that there's NO global window export (we removed it)
        assert 'window.FormSubmissionHandler' not in content, "FormSubmissionHandler should not have global window export"
    
    def test_form_submission_handler_imported_by_templates(self):
        """Test that templates import FormSubmissionHandler correctly"""
        template_files = [
            "app/templates/auth/reset_password.html",
            "app/templates/auth/criar_conta.html",
            "app/templates/auth/forgot_password.html",
            "app/templates/auth/login.html"
        ]
        
        for template_file in template_files:
            if os.path.exists(template_file):
                with open(template_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                
                # Check for ES6 import
                assert 'import { FormSubmissionHandler } from' in content, f"{template_file} should use ES6 import"
                assert 'type="module"' in content, f"{template_file} should use type='module'"
    
    def test_form_submission_handler_no_legacy_code(self):
        """Test that formSubmissionHandler.js has no leftover legacy code"""
        file_path = "app/static/js/utils/formSubmissionHandler.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for no legacy patterns
        legacy_patterns = [
            'window.FormSubmissionHandler',
            'module.exports',
            'typeof module',
            'typeof exports'
        ]
        
        for pattern in legacy_patterns:
            assert pattern not in content, f"formSubmissionHandler.js should not contain legacy pattern: {pattern}"
    
    def test_form_submission_handler_class_structure(self):
        """Test that FormSubmissionHandler has expected methods"""
        file_path = "app/static/js/utils/formSubmissionHandler.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for expected methods
        expected_methods = [
            'constructor',
            'init',
            'attachEventListener',
            'handleSubmit',
            'setLoadingState',
            'setFallbackTimeout',
            'reset',
            'setLoading',
            'isFormProcessing',
            'getFormData',
            'destroy'
        ]
        
        for method in expected_methods:
            assert method in content, f"FormSubmissionHandler should have method: {method}"
    
    def test_form_submission_handler_static_methods(self):
        """Test that FormSubmissionHandler has expected static methods"""
        file_path = "app/static/js/utils/formSubmissionHandler.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for expected static methods
        expected_static_methods = [
            'setupLoginForm',
            'setupRegistrationForm',
            'setupPasswordResetForm',
            'setupAjaxForm'
        ]
        
        for method in expected_static_methods:
            assert f'static {method}' in content, f"FormSubmissionHandler should have static method: {method}"
    
    def test_form_submission_handler_auto_initialization(self):
        """Test that FormSubmissionHandler has auto-initialization logic"""
        file_path = "app/static/js/utils/formSubmissionHandler.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for auto-initialization
        assert 'DOMContentLoaded' in content, "FormSubmissionHandler should have DOMContentLoaded event listener"
        assert 'data-form-handler' in content, "FormSubmissionHandler should handle data-form-handler attribute" 