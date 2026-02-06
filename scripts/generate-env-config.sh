#!/bin/bash
# =============================================================================
# Generate Environment Configuration for Kubernetes Deployment
# =============================================================================
# This script updates the kustomization.yaml in a given overlay directory
# with environment variables from GitHub Environment variables.
#
# Usage:
#   ./scripts/generate-env-config.sh <overlay-path>
#
# Example:
#   ./scripts/generate-env-config.sh k8s/overlays/sandbox
#
# Required Environment Variables:
#   - PYTHONUNBUFFERED
#   - LOG_LEVEL
#   - KEYCLOAK_URL
#   - KEYCLOAK_REALM
#   - OPA_URL
#   - OPA_AUTHZ_POLICY
#   - OPA_POLICY_VERSION
#   - CORS_ORIGINS
#   - ENABLE_SECURITY_HEADERS
# =============================================================================

set -e

OVERLAY_PATH=$1

if [ -z "$OVERLAY_PATH" ]; then
  echo "❌ Error: Overlay path is required"
  echo "Usage: $0 <overlay-path>"
  echo "Example: $0 k8s/overlays/sandbox"
  exit 1
fi

if [ ! -d "$OVERLAY_PATH" ]; then
  echo "❌ Error: Overlay directory does not exist: $OVERLAY_PATH"
  exit 1
fi

echo "📝 Generating environment configuration for: $OVERLAY_PATH"

# Navigate to overlay directory
cd "$OVERLAY_PATH"

# Check if kustomization.yaml exists
if [ ! -f "kustomization.yaml" ]; then
  echo "❌ Error: kustomization.yaml not found in $OVERLAY_PATH"
  exit 1
fi

# Remove existing configMapGenerator if present (to avoid duplicates)
if grep -q "configMapGenerator:" kustomization.yaml; then
  echo "🔄 Removing existing configMapGenerator..."
  # Create a backup
  cp kustomization.yaml kustomization.yaml.bak
  # Remove the configMapGenerator section (simple approach - assumes it's at the end)
  sed -i '/configMapGenerator:/,$d' kustomization.yaml
fi

echo "✅ Adding configMapGenerator with environment variables..."

# Add configMapGenerator with environment variables
cat >> kustomization.yaml << EOF

configMapGenerator:
  - name: app-config
    literals:
      - PYTHONUNBUFFERED=${PYTHONUNBUFFERED:-1}
      - LOG_LEVEL=${LOG_LEVEL:-INFO}
      - KEYCLOAK_URL=${KEYCLOAK_URL}
      - KEYCLOAK_REALM=${KEYCLOAK_REALM}
      - OPA_URL=${OPA_URL}
      - OPA_AUTHZ_POLICY=${OPA_AUTHZ_POLICY:-/v1/data/authz/v1/decision/decision}
      - OPA_POLICY_VERSION=${OPA_POLICY_VERSION:-v1.0.0}
      - CORS_ORIGINS=${CORS_ORIGINS}
      - ENABLE_SECURITY_HEADERS=${ENABLE_SECURITY_HEADERS:-true}
EOF

echo "✅ Configuration updated successfully!"
echo ""
echo "📋 Generated ConfigMap with:"
echo "  - PYTHONUNBUFFERED: ${PYTHONUNBUFFERED:-1}"
echo "  - LOG_LEVEL: ${LOG_LEVEL:-INFO}"
echo "  - KEYCLOAK_URL: ${KEYCLOAK_URL}"
echo "  - KEYCLOAK_REALM: ${KEYCLOAK_REALM}"
echo "  - OPA_URL: ${OPA_URL}"
echo "  - OPA_AUTHZ_POLICY: ${OPA_AUTHZ_POLICY:-/v1/data/authz/v1/decision/decision}"
echo "  - OPA_POLICY_VERSION: ${OPA_POLICY_VERSION:-v1.0.0}"
echo "  - CORS_ORIGINS: ${CORS_ORIGINS}"
echo "  - ENABLE_SECURITY_HEADERS: ${ENABLE_SECURITY_HEADERS:-true}"
