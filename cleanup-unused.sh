#!/bin/bash

# Cleanup unused files and folders
# This removes test files, old config, and build artifacts

echo "========================================="
echo "Cleaning Up Unused Files"
echo "========================================="

# Test coverage files
echo "Removing test coverage files..."
rm -rf htmlcov/
rm -f .coverage
rm -f .coveragerc

# Old config system (replaced by app/config.py)
echo "Removing old config folder..."
rm -rf config/

# Test files and folders
echo "Removing test files..."
rm -rf tests/
rm -f test_authorization_api.py
rm -f pytest.ini
rm -f run_tests.bat
rm -f TESTING.md

# Static policy files (recreated dynamically)
echo "Removing static policy files..."
rm -f policies/*.rego

# Python cache
echo "Removing Python cache..."
rm -rf __pycache__/

echo ""
echo "========================================="
echo "Cleanup Complete!"
echo "========================================="
echo ""
echo "Removed:"
echo "  • htmlcov/ (coverage reports)"
echo "  • .coverage, .coveragerc (coverage config)"
echo "  • config/ (old config system)"
echo "  • tests/, test_authorization_api.py (test files)"
echo "  • pytest.ini, run_tests.bat, TESTING.md (test config)"
echo "  • policies/*.rego (static policy files)"
echo "  • __pycache__/ (Python cache)"
echo ""
echo "Kept:"
echo "  • app/config.py (new config system)"
echo "  • policies/ folder (for dynamic policies)"
echo "  • All deployment files"
echo "========================================="
