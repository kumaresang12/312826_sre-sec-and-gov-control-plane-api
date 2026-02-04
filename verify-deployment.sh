#!/bin/bash

# Quick verification script for deployment
# Run this to check if everything is working

set -e

NAMESPACE="default"

echo "========================================="
echo "Decision API Deployment Verification"
echo "========================================="

# Check if deployment exists
echo ""
echo "1. Checking if deployment exists..."
if kubectl get deployment decision-api -n ${NAMESPACE} &> /dev/null; then
    echo "✓ Deployment exists"
else
    echo "✗ Deployment not found"
    exit 1
fi

# Check pod status
echo ""
echo "2. Checking pod status..."
POD_STATUS=$(kubectl get pods -l app=decision-api -n ${NAMESPACE} -o jsonpath='{.items[*].status.phase}')
echo "Pod Status: ${POD_STATUS}"

if [[ "${POD_STATUS}" == *"Running"* ]]; then
    echo "✓ At least one pod is running"
else
    echo "⚠ No pods are running yet"
fi

# Check readiness
echo ""
echo "3. Checking pod readiness..."
READY_PODS=$(kubectl get pods -l app=decision-api -n ${NAMESPACE} -o jsonpath='{.items[*].status.conditions[?(@.type=="Ready")].status}')
echo "Ready Status: ${READY_PODS}"

# Check service
echo ""
echo "4. Checking service..."
if kubectl get service decision-api -n ${NAMESPACE} &> /dev/null; then
    echo "✓ Service exists"
    kubectl get service decision-api -n ${NAMESPACE}
else
    echo "✗ Service not found"
fi

# Check OPA connectivity (if port-forward is active)
echo ""
echo "5. Checking OPA connectivity (localhost:8181)..."
if curl -s http://localhost:8181/health &> /dev/null; then
    echo "✓ OPA is accessible"
else
    echo "⚠ OPA not accessible - ensure port-forward is running:"
    echo "  kubectl port-forward service/opa 8181:8181 -n opa"
fi

# Get recent logs
echo ""
echo "6. Recent logs from pods:"
echo "----------------------------------------"
kubectl logs -l app=decision-api -n ${NAMESPACE} --tail=10 --prefix=true

echo ""
echo "========================================="
echo "Verification Complete"
echo "========================================="
echo ""
echo "To test the API:"
echo "1. Port forward: kubectl port-forward service/decision-api 8003:8003 -n ${NAMESPACE}"
echo "2. Health check: curl http://localhost:8003/v1/policies/health"
echo "========================================="
