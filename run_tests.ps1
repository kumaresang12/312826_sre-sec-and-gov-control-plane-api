# Run tests with coverage report

Write-Host "=========================================" -ForegroundColor Cyan
Write-Host "Running Unit Tests with Coverage" -ForegroundColor Cyan
Write-Host "=========================================" -ForegroundColor Cyan

# Install test dependencies if not already installed
Write-Host "`nInstalling test dependencies..." -ForegroundColor Yellow
pip install -q pytest pytest-cov pytest-mock pytest-asyncio httpx

# Run tests with coverage
Write-Host "`nRunning tests..." -ForegroundColor Yellow
pytest

# Check exit code
if ($LASTEXITCODE -eq 0) {
    Write-Host "`n=========================================" -ForegroundColor Green
    Write-Host "Test Results: ALL PASSED" -ForegroundColor Green
    Write-Host "=========================================" -ForegroundColor Green
} else {
    Write-Host "`n=========================================" -ForegroundColor Red
    Write-Host "Test Results: FAILED" -ForegroundColor Red
    Write-Host "=========================================" -ForegroundColor Red
    exit 1
}

Write-Host "Coverage report generated:" -ForegroundColor Cyan
Write-Host "- HTML: htmlcov\index.html" -ForegroundColor White
Write-Host "- Terminal output above" -ForegroundColor White
Write-Host "`nTo view HTML coverage report:" -ForegroundColor Yellow
Write-Host "  Start-Process htmlcov\index.html" -ForegroundColor White
Write-Host "=========================================" -ForegroundColor Cyan
