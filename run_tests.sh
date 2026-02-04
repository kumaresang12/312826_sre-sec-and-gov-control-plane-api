#!/bin/bash

# Run tests with coverage report

set -e

echo "========================================="
echo "Running Unit Tests with Coverage"
echo "========================================="

# Install test dependencies if not already installed
echo "Installing test dependencies..."
pip install -q pytest pytest-cov pytest-mock pytest-asyncio httpx

# Run tests with coverage
echo ""
echo "Running tests..."
pytest

# Display summary
echo ""
echo "========================================="
echo "Test Results"
echo "========================================="
echo "Coverage report generated:"
echo "- HTML: htmlcov/index.html"
echo "- Terminal output above"
echo ""
echo "To view HTML coverage report:"
echo "  Open: htmlcov/index.html in your browser"
echo "========================================="
