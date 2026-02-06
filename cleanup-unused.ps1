# PowerShell cleanup script for build artifacts and temporary files
# This removes coverage reports, cache files, and build artifacts
# PRESERVES: tests/, pytest.ini, and all test-related configuration

Write-Host "=========================================" -ForegroundColor Cyan
Write-Host "Cleaning Up Build Artifacts & Cache" -ForegroundColor Cyan
Write-Host "=========================================" -ForegroundColor Cyan

# Test coverage reports (NOT test files themselves)
Write-Host "Removing coverage reports..." -ForegroundColor Yellow
Remove-Item -Path "htmlcov" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Path ".coverage" -Force -ErrorAction SilentlyContinue
Remove-Item -Path "coverage.xml" -Force -ErrorAction SilentlyContinue

# Old config system (replaced by app/config.py)
Write-Host "Removing old config folder..." -ForegroundColor Yellow
Remove-Item -Path "config" -Recurse -Force -ErrorAction SilentlyContinue

# Only remove old standalone test file (NOT the tests/ folder)
Write-Host "Removing obsolete test files..." -ForegroundColor Yellow
Remove-Item -Path "test_authorization_api.py" -Force -ErrorAction SilentlyContinue
Remove-Item -Path "run_tests.bat" -Force -ErrorAction SilentlyContinue

# Static policy files (recreated dynamically)
Write-Host "Removing static policy files..." -ForegroundColor Yellow
Remove-Item -Path "policies\*.rego" -Force -ErrorAction SilentlyContinue

# Python cache directories
Write-Host "Removing Python cache..." -ForegroundColor Yellow
Get-ChildItem -Path . -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path . -Recurse -File -Filter "*.pyc" | Remove-Item -Force -ErrorAction SilentlyContinue
Remove-Item -Path ".pytest_cache" -Recurse -Force -ErrorAction SilentlyContinue

# Build artifacts
Write-Host "Removing build artifacts..." -ForegroundColor Yellow
Remove-Item -Path "dist" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Path "build" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Path "*.egg-info" -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "=========================================" -ForegroundColor Green
Write-Host "Cleanup Complete!" -ForegroundColor Green
Write-Host "=========================================" -ForegroundColor Green
Write-Host ""
Write-Host "Removed:"
Write-Host "  • htmlcov/, coverage.xml (coverage reports)"
Write-Host "  • .coverage (coverage data)"
Write-Host "  • config/ (old config system)"
Write-Host "  • test_authorization_api.py (obsolete test file)"
Write-Host "  • policies/*.rego (static policy files)"
Write-Host "  • __pycache__/, *.pyc (Python cache)"
Write-Host "  • .pytest_cache/ (pytest cache)"
Write-Host "  • dist/, build/, *.egg-info (build artifacts)"
Write-Host ""
Write-Host "Preserved:"
Write-Host "  • tests/ (unit tests - DO NOT DELETE)"
Write-Host "  • pytest.ini (pytest configuration)"
Write-Host "  • app/config.py (configuration system)"
Write-Host "  • policies/ folder (for dynamic policies)"
Write-Host "  • All deployment files"
Write-Host "=========================================" -ForegroundColor Cyan
