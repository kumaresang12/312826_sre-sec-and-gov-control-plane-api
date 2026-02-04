#!/bin/bash

# Build and Push Docker Image to ECR
# This script builds with no cache and pushes to your ECR repository

set -e  # Exit on error

# Configuration
ECR_REGISTRY="787673060237.dkr.ecr.us-east-1.amazonaws.com"
ECR_REPOSITORY="poc/security"
AWS_REGION="us-east-1"
IMAGE_TAG="${1:-latest}"  # Use first argument as tag, default to 'latest'

echo "========================================="
echo "Building Decision API Docker Image"
echo "========================================="
echo "ECR Registry: ${ECR_REGISTRY}"
echo "Repository: ${ECR_REPOSITORY}"
echo "Image Tag: ${IMAGE_TAG}"
echo "AWS Region: ${AWS_REGION}"
echo "========================================="

# Authenticate Docker to ECR
echo ""
echo "Step 1: Authenticating to ECR..."
aws ecr get-login-password --region ${AWS_REGION} | docker login --username AWS --password-stdin ${ECR_REGISTRY}

if [ $? -eq 0 ]; then
    echo "✓ Successfully authenticated to ECR"
else
    echo "✗ Failed to authenticate to ECR"
    exit 1
fi

# Build Docker image with no cache
echo ""
echo "Step 2: Building Docker image (no cache)..."
docker build --no-cache -t ${ECR_REPOSITORY}:${IMAGE_TAG} .

if [ $? -eq 0 ]; then
    echo "✓ Successfully built Docker image"
else
    echo "✗ Failed to build Docker image"
    exit 1
fi

# Tag the image for ECR
echo ""
echo "Step 3: Tagging image for ECR..."
docker tag ${ECR_REPOSITORY}:${IMAGE_TAG} ${ECR_REGISTRY}/${ECR_REPOSITORY}:${IMAGE_TAG}

if [ $? -eq 0 ]; then
    echo "✓ Successfully tagged image"
else
    echo "✗ Failed to tag image"
    exit 1
fi

# Push image to ECR
echo ""
echo "Step 4: Pushing image to ECR..."
docker push ${ECR_REGISTRY}/${ECR_REPOSITORY}:${IMAGE_TAG}

if [ $? -eq 0 ]; then
    echo "✓ Successfully pushed image to ECR"
else
    echo "✗ Failed to push image to ECR"
    exit 1
fi

echo ""
echo "========================================="
echo "Build and Push Completed Successfully!"
echo "========================================="
echo "Image: ${ECR_REGISTRY}/${ECR_REPOSITORY}:${IMAGE_TAG}"
echo ""
echo "Next steps:"
echo "1. Ensure OPA port forwarding is active:"
echo "   kubectl port-forward service/opa 8181:8181 -n opa"
echo "2. Deploy to Kubernetes:"
echo "   ./deploy.sh"
echo "========================================="
