#!/bin/bash

# Enhanced deploy script for CI/CD environments
# Supports deploying to different environments using Kustomize

set -e

# Configuration
EKS_CLUSTER_NAME="${EKS_CLUSTER_NAME:-eks-devops03-sb-01}"
AWS_REGION="${AWS_REGION:-us-east-1}"

# Parse arguments
ENVIRONMENT="${1:-dev}"

if [ "$ENVIRONMENT" != "dev" ] && [ "$ENVIRONMENT" != "staging" ] && [ "$ENVIRONMENT" != "prod" ] && [ "$ENVIRONMENT" != "sandbox" ]; then
    echo "Error: Invalid environment. Must be dev, staging, prod, or sandbox"
    exit 1
fi

echo "========================================="
echo "Deploying Decision API to ${ENVIRONMENT}"
echo "========================================="
echo "Cluster: ${EKS_CLUSTER_NAME}"
echo "Region: ${AWS_REGION}"
echo "Environment: ${ENVIRONMENT}"
echo "========================================="

# Update kubeconfig for the EKS cluster (skip in GitHub Actions if already done)
if [ -z "$GITHUB_ACTIONS" ]; then
    echo ""
    echo "Step 1: Updating kubeconfig for EKS cluster..."
    aws eks update-kubeconfig --region ${AWS_REGION} --name ${EKS_CLUSTER_NAME}
    
    if [ $? -eq 0 ]; then
        echo "✓ Successfully updated kubeconfig"
    else
        echo "✗ Failed to update kubeconfig"
        exit 1
    fi
fi

# Verify cluster connection
echo ""
echo "Step 2: Verifying cluster connection..."
kubectl cluster-info

if [ $? -eq 0 ]; then
    echo "✓ Successfully connected to cluster"
else
    echo "✗ Failed to connect to cluster"
    exit 1
fi

# Deploy using Kustomize
echo ""
echo "Step 3: Deploying with Kustomize (${ENVIRONMENT} overlay)..."
kubectl apply -k k8s/overlays/${ENVIRONMENT}

if [ $? -eq 0 ]; then
    echo "✓ Successfully applied Kustomize overlay"
else
    echo "✗ Failed to apply deployment"
    exit 1
fi

# Wait for deployment to be ready
DEPLOYMENT_NAME="${ENVIRONMENT}-decision-api"
NAMESPACE="${ENVIRONMENT}"

echo ""
echo "Step 4: Waiting for deployment to be ready..."
kubectl rollout status deployment/${DEPLOYMENT_NAME} -n ${NAMESPACE} --timeout=300s

if [ $? -eq 0 ]; then
    echo "✓ Deployment is ready"
else
    echo "✗ Deployment failed to become ready"
    exit 1
fi

# Display deployment status
echo ""
echo "========================================="
echo "Deployment Status"
echo "========================================="
kubectl get deployment ${DEPLOYMENT_NAME} -n ${NAMESPACE}
echo ""
kubectl get pods -l app=decision-api,environment=${ENVIRONMENT} -n ${NAMESPACE}
echo ""
kubectl get svc ${DEPLOYMENT_NAME} -n ${NAMESPACE}

echo ""
echo "========================================="
echo "Deployment Completed Successfully!"
echo "========================================="
echo ""
echo "Useful commands:"
echo "• View logs: kubectl logs -f deployment/${DEPLOYMENT_NAME} -n ${NAMESPACE}"
echo "• Get pods: kubectl get pods -l app=decision-api -n ${NAMESPACE}"
echo "• Port forward: kubectl port-forward service/${DEPLOYMENT_NAME} 8003:8003 -n ${NAMESPACE}"
echo "• Describe: kubectl describe deployment ${DEPLOYMENT_NAME} -n ${NAMESPACE}"
echo ""
echo "OPA Connection: http://opa-${ENVIRONMENT}.opa.svc.cluster.local:8181"
echo "Keycloak Realm: riai-poc${ENVIRONMENT:+-}${ENVIRONMENT/prod/}"
echo "========================================="
