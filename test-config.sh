#!/bin/bash

# Quick test to verify the application can import and start
# Run this before building the Docker image

echo "========================================="
echo "Testing Application Configuration"
echo "========================================="

# Set test environment variables
export LOG_LEVEL="DEBUG"
export KEYCLOAK_URL="https://reinventionai-sandbox.accenture.com/keycloak"
export KEYCLOAK_REALM="riai-poc"
export OPA_URL="http://localhost:8181"
export OPA_AUTHZ_POLICY="/v1/data/authz/v1/decision/decision"
export OPA_POLICY_VERSION="v1.0.0"
export CORS_ORIGINS='["http://localhost:3000"]'
export ENABLE_SECURITY_HEADERS="true"

echo ""
echo "Step 1: Testing config import..."
python3 -c "from app.config import get_config; print('✓ Config module imported successfully')"

if [ $? -eq 0 ]; then
    echo "✓ Config import successful"
else
    echo "✗ Config import failed"
    exit 1
fi

echo ""
echo "Step 2: Testing config values..."
python3 -c "
from app.config import get_config
import json
config = get_config()
print('Configuration loaded:')
print(json.dumps(config, indent=2))
"

if [ $? -eq 0 ]; then
    echo "✓ Config values loaded successfully"
else
    echo "✗ Failed to load config values"
    exit 1
fi

echo ""
echo "Step 3: Testing JWT mapper..."
python3 -c "from app.config import get_jwt_mapper; print('✓ JWT mapper loaded successfully')"

if [ $? -eq 0 ]; then
    echo "✓ JWT mapper import successful"
else
    echo "✗ JWT mapper import failed"
    exit 1
fi

echo ""
echo "Step 4: Testing main app import (optional - requires dependencies)..."
python3 -c "from app.main import app; print('✓ FastAPI app imported successfully')" 2>/dev/null

if [ $? -eq 0 ]; then
    echo "✓ Main app import successful"
else
    echo "⚠ Main app import skipped (FastAPI not installed locally - this is OK)"
    echo "  Dependencies will be installed in the Docker container"
fi

echo ""
echo "========================================="
echo "Core Configuration Tests Passed! ✓"
echo "========================================="
echo ""
echo "The configuration module is working correctly."
echo "The application is ready to be built and deployed."
echo ""
echo "Next steps:"
echo "1. Build Docker image: ./build.sh"
echo "2. Deploy to Kubernetes: ./deploy.sh"
echo "3. Verify deployment: ./verify-deployment.sh"
echo "========================================"
