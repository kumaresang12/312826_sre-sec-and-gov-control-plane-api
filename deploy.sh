#!/bin/bash

# Deploy Decision API to EKS Cluster
# This script deploys the application to your EKS cluster

set -e  # Exit on error

# Configuration
EKS_CLUSTER_NAME="eks-devops03-sb-01"
AWS_REGION="us-east-1"
NAMESPACE="default"

echo "========================================="
echo "Deploying Decision API to EKS"
echo "========================================="
echo "Cluster: ${EKS_CLUSTER_NAME}"
echo "Region: ${AWS_REGION}"
echo "Namespace: ${NAMESPACE}"
echo "========================================="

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

# Apply ConfigMap and Deployment
echo ""
echo "Step 3: Applying Kubernetes Deployment..."
kubectl apply -f k8s-deployment.yaml -n ${NAMESPACE}

if [ $? -eq 0 ]; then
    echo "✓ Successfully applied deployment"
else
    echo "✗ Failed to apply deployment"
    exit 1
fi

# Apply Service
echo ""
echo "Step 4: Applying Service..."
kubectl apply -f k8s-service.yaml -n ${NAMESPACE}

if [ $? -eq 0 ]; then
    echo "✓ Successfully applied service"
else
    echo "✗ Failed to apply service"
    exit 1
fi

# Wait for deployment to be ready
echo ""
echo "Step 5: Waiting for deployment to be ready..."
kubectl rollout status deployment/decision-api -n ${NAMESPACE} --timeout=300s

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
kubectl get deployment decision-api -n ${NAMESPACE}
echo ""
kubectl get pods -l app=decision-api -n ${NAMESPACE}
echo ""
kubectl get svc decision-api -n ${NAMESPACE}

echo ""
echo "========================================="
echo "Deployment Completed Successfully!"
echo "========================================="
echo ""
echo "Useful commands:"
echo "• View logs: kubectl logs -f deployment/decision-api -n ${NAMESPACE}"
echo "• Get pods: kubectl get pods -l app=decision-api -n ${NAMESPACE}"
echo "• Port forward: kubectl port-forward service/decision-api 8003:8003 -n ${NAMESPACE}"
echo "• Describe deployment: kubectl describe deployment decision-api -n ${NAMESPACE}"
echo ""
echo "Remember to keep OPA port forwarding active:"
echo "  kubectl port-forward service/opa 8181:8181 -n opa"
echo "========================================="
