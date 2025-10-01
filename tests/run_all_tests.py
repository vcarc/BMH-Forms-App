#!/usr/bin/env python3
"""
Test runner for all tests.
Run this script to test everything (unit, integration, and E2E tests).
"""

import sys
import os
import pytest

# Add the app directory to the Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

def run_all_tests():
    """Run all tests."""
    print("🧪 Running All Tests...")
    print("=" * 50)
    
    # Run all tests
    result = pytest.main([
        'tests/',
        '-v',
        '--tb=short',
        '--capture=no',
        '--color=yes'
    ])
    
    if result == 0:
        print("\n✅ All tests passed!")
    else:
        print(f"\n❌ Some tests failed (exit code: {result})")
    
    return result

def run_tests_by_category():
    """Run tests by category with summary."""
    print("🧪 Running Tests by Category...")
    print("=" * 50)
    
    results = {}
    
    # Unit tests
    print("\n📋 Running Unit Tests...")
    unit_result = pytest.main(['tests/unit/', '-v', '--tb=no', '-q'])
    results['unit'] = unit_result
    
    # Integration tests
    print("\n📋 Running Integration Tests...")
    integration_result = pytest.main(['tests/integration/', '-v', '--tb=no', '-q'])
    results['integration'] = integration_result
    
    # E2E tests
    print("\n📋 Running E2E Tests...")
    e2e_result = pytest.main(['tests/e2e/', '-v', '--tb=no', '-q'])
    results['e2e'] = e2e_result
    
    # Summary
    print("\n" + "=" * 50)
    print("📊 Test Results Summary:")
    print("=" * 50)
    
    for category, result in results.items():
        status = "✅ PASSED" if result == 0 else "❌ FAILED"
        print(f"{category.upper()}: {status}")
    
    total_failed = sum(1 for result in results.values() if result != 0)
    if total_failed == 0:
        print("\n🎉 All test categories passed!")
        return 0
    else:
        print(f"\n⚠️  {total_failed} test category(ies) failed!")
        return 1

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--by-category':
        run_tests_by_category()
    else:
        run_all_tests() 