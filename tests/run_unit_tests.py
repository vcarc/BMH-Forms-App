#!/usr/bin/env python3
"""
Test runner for unit tests.
Run this script to test all unit functionality (fast tests).
"""

import sys
import os
import pytest

# Add the app directory to the Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

def run_unit_tests():
    """Run all unit tests."""
    print("🧪 Running Unit Tests...")
    print("=" * 50)
    
    # Run unit tests
    result = pytest.main([
        'tests/unit/',
        '-v',
        '--tb=short',
        '--capture=no',
        '--color=yes',
        '-m', 'unit'
    ])
    
    if result == 0:
        print("\n✅ All unit tests passed!")
    else:
        print(f"\n❌ Some unit tests failed (exit code: {result})")
    
    return result

if __name__ == '__main__':
    run_unit_tests() 