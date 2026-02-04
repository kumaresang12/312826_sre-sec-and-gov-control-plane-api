# PowerShell cleanup script for unused files and folders
# This removes test files, old config, and build artifacts

Write-Host "=========================================" -ForegroundColor Cyan
Write-Host "Cleaning Up Unused Files" -ForegroundColor Cyan
Write-Host "=========================================" -ForegroundColor Cyan

# Test coverage files
Write-Host "Removing test coverage files..." -ForegroundColor Yellow
Remove-Item -Path "htmlcov" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Path ".coverage" -Force -ErrorAction SilentlyContinue
Remove-Item -Path ".coveragerc" -Force -ErrorAction SilentlyContinue

# Old config system (replaced by app/config.py)
Write-Host "Removing old config folder..." -ForegroundColor Yellow
Remove-Item -Path "config" -Recurse -Force -ErrorAction SilentlyContinue

# Test files and folders
Write-Host "Removing test files..." -ForegroundColor Yellow
Remove-Item -Path "tests" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Path "test_authorization_api.py" -Force -ErrorAction SilentlyContinue
Remove-Item -Path "pytest.ini" -Force -ErrorAction SilentlyContinue
Remove-Item -Path "run_tests.bat" -Force -ErrorAction SilentlyContinue
Remove-Item -Path "TESTING.md" -Force -ErrorAction SilentlyContinue

# Static policy files (recreated dynamically)
Write-Host "Removing static policy files..." -ForegroundColor Yellow
Remove-Item -Path "policies\*.rego" -Force -ErrorAction SilentlyContinue

# Python cache
Write-Host "Removing Python cache..." -ForegroundColor Yellow
Remove-Item -Path "__pycache__" -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "=========================================" -ForegroundColor Green
Write-Host "Cleanup Complete!" -ForegroundColor Green
Write-Host "=========================================" -ForegroundColor Green
Write-Host ""
Write-Host "Removed:"
Write-Host "  • htmlcov/ (coverage reports)"
Write-Host "  • .coverage, .coveragerc (coverage config)"
Write-Host "  • config/ (old config system)"
Write-Host "  • tests/, test_authorization_api.py (test files)"
Write-Host "  • pytest.ini, run_tests.bat, TESTING.md (test config)"
Write-Host "  • policies/*.rego (static policy files)"
Write-Host "  • __pycache__/ (Python cache)"
Write-Host ""
Write-Host "Kept:"
Write-Host "  • app/config.py (new config system)"
Write-Host "  • policies/ folder (for dynamic policies)"
Write-Host "  • All deployment files"
Write-Host "=========================================" -ForegroundColor Cyan
