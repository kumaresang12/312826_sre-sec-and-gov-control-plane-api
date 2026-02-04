#!/bin/bash

# Undeploy Decision API from EKS Cluster
# This script removes all Kubernetes resources for the Decision API

set -e  # Exit on error

# Configuration
EKS_CLUSTER_NAME="eks-devops03-sb-01"
AWS_REGION="us-east-1"
NAMESPACE="default"

echo "========================================="
echo "Undeploying Decision API from EKS"
echo "========================================="
echo "Cluster: ${EKS_CLUSTER_NAME}"
echo "Region: ${AWS_REGION}"
echo "Namespace: ${NAMESPACE}"
echo "========================================="

# Confirm with user
read -p "Are you sure you want to undeploy the Decision API? (yes/no): " CONFIRM
if [ "$CONFIRM" != "yes" ]; then
    echo "Undeploy cancelled."
    exit 0
fi

# Update kubeconfig for the EKS cluster
echo ""
echo "Step 1: Updating kubeconfig for EKS cluster..."
aws eks update-kubeconfig --region ${AWS_REGION} --name ${EKS_CLUSTER_NAME}

if [ $? -eq 0 ]; then
    echo "✓ Successfully updated kubeconfig"
else
    echo "✗ Failed to update kubeconfig"
    exit 1
fi

# Delete Deployment
echo ""
echo "Step 2: Deleting Deployment..."
if kubectl get deployment decision-api -n ${NAMESPACE} &> /dev/null; then
    kubectl delete deployment decision-api -n ${NAMESPACE}
    echo "✓ Deployment deleted"
else
    echo "⚠ Deployment not found, skipping..."
fi

# Delete Service
echo ""
echo "Step 3: Deleting Service..."
if kubectl get service decision-api -n ${NAMESPACE} &> /dev/null; then
    kubectl delete service decision-api -n ${NAMESPACE}
    echo "✓ Service deleted"
else
    echo "⚠ Service not found, skipping..."
fi

# Verify cleanup
echo ""
echo "Step 4: Verifying cleanup..."
REMAINING_RESOURCES=$(kubectl get deployment,service,configmap -l app=decision-api -n ${NAMESPACE} 2>/dev/null | grep -v "No resources found" | wc -l)

if [ "$REMAINING_RESOURCES" -eq 0 ]; then
    echo "✓ All resources cleaned up successfully"
else
    echo "⚠ Some resources may still exist:"
    kubectl get deployment,service,configmap -l app=decision-api -n ${NAMESPACE}
fi

# Check for any remaining pods
echo ""
echo "Step 5: Checking for remaining pods..."
PODS=$(kubectl get pods -l app=decision-api -n ${NAMESPACE} --no-headers 2>/dev/null | wc -l)

if [ "$PODS" -eq 0 ]; then
    echo "✓ No pods remaining"
else
    echo "⚠ Pods are terminating (this is normal):"
    kubectl get pods -l app=decision-api -n ${NAMESPACE}
    echo "   Pods will be fully removed in a few moments..."
fi

echo ""
echo "========================================="
echo "Undeploy Completed!"
echo "========================================="
echo ""
echo "Resources removed:"
echo "• Deployment: decision-api"
echo "• Service: decision-api"
echo ""
echo "To redeploy, run: ./deploy.sh"
echo "========================================="
