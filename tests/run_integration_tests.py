#!/usr/bin/env python3
"""
Test runner for integration tests.
Run this script to test all integration functionality (medium speed tests).
"""

import sys
import os
import pytest

# Add the app directory to the Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

def run_integration_tests():
    """Run all integration tests."""
    print("🧪 Running Integration Tests...")
    print("=" * 50)
    
    # Run integration tests
    result = pytest.main([
        'tests/integration/',
        '-v',
        '--tb=short',
        '--capture=no',
        '--color=yes',
        '-m', 'integration'
    ])
    
    if result == 0:
        print("\n✅ All integration tests passed!")
    else:
        print(f"\n❌ Some integration tests failed (exit code: {result})")
    
    return result

if __name__ == '__main__':
    run_integration_tests() 