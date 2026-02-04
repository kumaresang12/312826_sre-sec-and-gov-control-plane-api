#!/bin/bash

# Enhanced build script for CI/CD environments
# Supports building for different environments with appropriate tagging

set -e

# Configuration
ECR_REGISTRY="787673060237.dkr.ecr.us-east-1.amazonaws.com"
ECR_REPOSITORY="poc/security"
AWS_REGION="${AWS_REGION:-us-east-1}"

# Parse arguments
ENVIRONMENT="${1:-local}"
IMAGE_TAG="${2:-latest}"

echo "========================================="
echo "Building Decision API Docker Image"
echo "========================================="
echo "ECR Registry: ${ECR_REGISTRY}"
echo "Repository: ${ECR_REPOSITORY}"
echo "Environment: ${ENVIRONMENT}"
echo "Image Tag: ${IMAGE_TAG}"
echo "AWS Region: ${AWS_REGION}"
echo "========================================="

# Authenticate Docker to ECR (skip in GitHub Actions, it's handled there)
if [ -z "$GITHUB_ACTIONS" ]; then
    echo ""
    echo "Step 1: Authenticating to ECR..."
    aws ecr get-login-password --region ${AWS_REGION} | docker login --username AWS --password-stdin ${ECR_REGISTRY}
    
    if [ $? -eq 0 ]; then
        echo "✓ Successfully authenticated to ECR"
    else
        echo "✗ Failed to authenticate to ECR"
        exit 1
    fi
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

# Also tag as environment-latest if environment is specified
if [ "$ENVIRONMENT" != "local" ]; then
    docker tag ${ECR_REPOSITORY}:${IMAGE_TAG} ${ECR_REGISTRY}/${ECR_REPOSITORY}:${ENVIRONMENT}-latest
    echo "✓ Tagged as ${ENVIRONMENT}-latest"
fi

if [ $? -eq 0 ]; then
    echo "✓ Successfully tagged image"
else
    echo "✗ Failed to tag image"
    exit 1
fi

# Push image to ECR (skip if local build)
if [ "$ENVIRONMENT" != "local" ] || [ "$3" == "--push" ]; then
    echo ""
    echo "Step 4: Pushing image to ECR..."
    docker push ${ECR_REGISTRY}/${ECR_REPOSITORY}:${IMAGE_TAG}
    
    if [ "$ENVIRONMENT" != "local" ]; then
        docker push ${ECR_REGISTRY}/${ECR_REPOSITORY}:${ENVIRONMENT}-latest
    fi
    
    if [ $? -eq 0 ]; then
        echo "✓ Successfully pushed image to ECR"
    else
        echo "✗ Failed to push image to ECR"
        exit 1
    fi
fi

echo ""
echo "========================================="
echo "Build Completed Successfully!"
echo "========================================="
echo "Image: ${ECR_REGISTRY}/${ECR_REPOSITORY}:${IMAGE_TAG}"
if [ "$ENVIRONMENT" != "local" ]; then
    echo "Also: ${ECR_REGISTRY}/${ECR_REPOSITORY}:${ENVIRONMENT}-latest"
fi
echo ""
echo "Usage examples:"
echo "  Local build:    ./build.sh"
echo "  Dev build:      ./build.sh dev v0.0.0-alpha"
echo "  Staging build:  ./build.sh staging v0.0.0-beta"
echo "  Prod build:     ./build.sh prod v1.0.0"
echo "========================================="
