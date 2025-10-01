#!/usr/bin/env python3
"""
Test runner for E2E tests.
Run this script to test all end-to-end functionality (slow, comprehensive tests).
"""

import sys
import os
import pytest

# Add the app directory to the Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

def run_e2e_tests():
    """Run all E2E tests."""
    print("🧪 Running E2E Tests...")
    print("=" * 50)
    
    # Run E2E tests
    result = pytest.main([
        'tests/e2e/',
        '-v',
        '--tb=short',
        '--capture=no',
        '--color=yes',
        '-m', 'e2e'
    ])
    
    if result == 0:
        print("\n✅ All E2E tests passed!")
    else:
        print(f"\n❌ Some E2E tests failed (exit code: {result})")
    
    return result

if __name__ == '__main__':
    run_e2e_tests() 