#!/bin/bash

# Cleanup build artifacts and temporary files
# This removes coverage reports, cache files, and build artifacts
# PRESERVES: tests/, pytest.ini, and all test-related configuration

echo "========================================="
echo "Cleaning Up Build Artifacts & Cache"
echo "========================================="

# Test coverage reports (NOT test files themselves)
echo "Removing coverage reports..."
rm -rf htmlcov/
rm -f .coverage
rm -f coverage.xml

# Old config system (replaced by app/config.py)
echo "Removing old config folder..."
rm -rf config/

# Only remove old standalone test file (NOT the tests/ folder)
echo "Removing obsolete test files..."
rm -f test_authorization_api.py
rm -f run_tests.bat

# Static policy files (recreated dynamically)
echo "Removing static policy files..."
rm -f policies/*.rego

# Python cache directories
echo "Removing Python cache..."
find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find . -type f -name "*.pyc" -delete 2>/dev/null || true
rm -rf .pytest_cache/

# Build artifacts
echo "Removing build artifacts..."
rm -rf dist/
rm -rf build/
rm -rf *.egg-info

echo ""
echo "========================================="
echo "Cleanup Complete!"
echo "========================================="
echo ""
echo "Removed:"
echo "  • htmlcov/, coverage.xml (coverage reports)"
echo "  • .coverage (coverage data)"
echo "  • config/ (old config system)"
echo "  • test_authorization_api.py (obsolete test file)"
echo "  • policies/*.rego (static policy files)"
echo "  • __pycache__/, *.pyc (Python cache)"
echo "  • .pytest_cache/ (pytest cache)"
echo "  • dist/, build/, *.egg-info (build artifacts)"
echo ""
echo "Preserved:"
echo "  • tests/ (unit tests - DO NOT DELETE)"
echo "  • pytest.ini (pytest configuration)"
echo "  • app/config.py (configuration system)"
echo "  • policies/ folder (for dynamic policies)"
echo "  • All deployment files"
echo "========================================="
