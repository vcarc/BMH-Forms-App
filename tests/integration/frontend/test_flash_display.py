"""
Test for FlashDisplay ES6 module functionality
"""
import pytest
import os
import re

class TestFlashDisplayModule:
    """Test FlashDisplay ES6 module structure and imports"""
    
    def test_flash_display_file_exists(self):
        """Test that flashDisplay.js file exists"""
        file_path = "app/static/js/utils/flashDisplay.js"
        assert os.path.exists(file_path), f"flashDisplay.js file not found at {file_path}"
    
    def test_flash_display_es6_export_structure(self):
        """Test that flashDisplay.js has proper ES6 export structure"""
        file_path = "app/static/js/utils/flashDisplay.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 export class
        assert 'export class FlashDisplay' in content, "FlashDisplay should use ES6 export class"
        
        # Check that there's NO global window export (we removed it)
        assert 'window.FlashDisplay' not in content, "FlashDisplay should not have global window export"
    
    def test_flash_display_imported_by_formspa(self):
        """Test that FormSPA.js imports FlashDisplay correctly"""
        file_path = "app/static/js/components/FormSPA.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for ES6 import
        assert 'import { FlashDisplay } from' in content, "FormSPA should import FlashDisplay with ES6 import"
        assert '../utils/flashDisplay.js' in content, "FormSPA should import from correct path"
    
    def test_flash_display_imported_by_templates(self):
        """Test that templates import FlashDisplay correctly"""
        template_files = [
            "app/templates/test_flash_display.html",
            "app/templates/shared_results/verify_share.html"
        ]
        
        for template_file in template_files:
            if os.path.exists(template_file):
                with open(template_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                
                # Check for ES6 import
                assert 'import { FlashDisplay } from' in content, f"{template_file} should use ES6 import"
                assert 'type="module"' in content, f"{template_file} should use type='module'"
    
    def test_flash_display_no_legacy_code(self):
        """Test that flashDisplay.js has no leftover legacy code"""
        file_path = "app/static/js/utils/flashDisplay.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for no legacy patterns
        legacy_patterns = [
            'window.FlashDisplay',
            'module.exports',
            'typeof module',
            'typeof exports'
        ]
        
        for pattern in legacy_patterns:
            assert pattern not in content, f"flashDisplay.js should not contain legacy pattern: {pattern}"
    
    def test_flash_display_class_structure(self):
        """Test that FlashDisplay has expected methods"""
        file_path = "app/static/js/utils/flashDisplay.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for expected methods
        expected_methods = [
            'show',
            'clear',
            'isAvailable',
            'ensureAnimationStyles'
        ]
        
        for method in expected_methods:
            assert f'static {method}' in content, f"FlashDisplay should have static method: {method}"
    
    def test_flash_display_animation_styles(self):
        """Test that FlashDisplay includes animation styles"""
        file_path = "app/static/js/utils/flashDisplay.js"
        
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Check for animation keyframes
        assert '@keyframes fadeIn' in content, "FlashDisplay should include fadeIn animation"
        assert '@keyframes fadeOut' in content, "FlashDisplay should include fadeOut animation" 