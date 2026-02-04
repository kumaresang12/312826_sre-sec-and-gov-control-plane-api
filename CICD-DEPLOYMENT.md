# Multi-Environment CI/CD Deployment Guide

## 📋 Overview

This project supports automated deployments to three environments using GitHub Actions and Kustomize:
- **Dev** (`dev` branch) - Development environment
- **Staging** (`staging` branch) - Pre-production environment  
- **Production** (`main` branch) - Production environment

## 🏗️ Architecture

### Directory Structure
```
decision-api-poc-deployment/
├── .github/workflows/
│   ├── deploy-dev.yml       # Auto-deploy on push to dev
│   ├── deploy-staging.yml   # Auto-deploy on push to staging
│   └── deploy-prod.yml      # Auto-deploy on push to main (with approval)
├── k8s/
│   ├── base/
│   │   ├── deployment.yaml  # Base Kubernetes deployment
│   │   ├── service.yaml     # Base Kubernetes service
│   │   └── kustomization.yaml
│   └── overlays/
│       ├── dev/
│       │   └── kustomization.yaml  # Dev-specific config
│       ├── staging/
│       │   └── kustomization.yaml  # Staging-specific config
│       └── prod/
│           └── kustomization.yaml  # Prod-specific config
├── build-cicd.sh            # Enhanced build script
└── deploy-cicd.sh           # Enhanced deploy script
```

## 🌍 Environment Configurations

### Dev Environment
- **Branch**: `dev`
- **Namespace**: `dev`
- **Replicas**: 1
- **Image Tag**: `v0.0.0-alpha-{git-sha}`
- **Keycloak Realm**: `riai-poc-dev`
- **OPA URL**: `http://opa-dev.opa.svc.cluster.local:8181`
- **Log Level**: `DEBUG`
- **Cluster**: `eks-devops03-sb-01` (configurable)

### Staging Environment
- **Branch**: `staging`
- **Namespace**: `staging`
- **Replicas**: 2
- **Image Tag**: `v0.0.0-beta-{git-sha}`
- **Keycloak Realm**: `riai-poc-staging`
- **OPA URL**: `http://opa-staging.opa.svc.cluster.local:8181`
- **Log Level**: `INFO`
- **Cluster**: `eks-devops03-sb-01` (configurable)

### Production Environment
- **Branch**: `main`
- **Namespace**: `prod`
- **Replicas**: 3
- **Image Tag**: `v1.0.0` or semantic version tag
- **Keycloak Realm**: `riai-poc`
- **OPA URL**: `http://opa-prod.opa.svc.cluster.local:8181`
- **Log Level**: `INFO`
- **Resources**: Higher limits (1Gi RAM, 1 CPU)
- **Cluster**: `eks-devops03-sb-01` (configurable)
- **Manual Approval**: Required

## 🚀 Deployment Workflows

### Automatic Deployment (Dev & Staging)

1. **Push to branch**:
   ```bash
   git checkout dev
   git add .
   git commit -m "Your changes"
   git push origin dev
   ```

2. **GitHub Actions automatically**:
   - Builds Docker image with no cache
   - Tags with environment-specific version
   - Pushes to ECR
   - Deploys to EKS using Kustomize
   - Waits for rollout completion
   - Verifies deployment

### Manual Deployment (Production)

Production deployments require **manual approval** in GitHub:

1. **Push to main or create a tag**:
   ```bash
   git tag v1.0.0
   git push origin v1.0.0
   ```

2. **Approve in GitHub**:
   - Go to GitHub Actions tab
   - Find the workflow run
   - Click "Review deployments"
   - Approve the deployment

3. **Or use workflow dispatch**:
   - Go to Actions → "Deploy to Production"
   - Click "Run workflow"
   - Enter version tag (e.g., `v1.0.1`)
   - Click "Run workflow"

## 🔧 Local Testing with Kustomize

### Test Dev Configuration
```bash
# Preview what will be deployed
kubectl kustomize k8s/overlays/dev

# Apply to cluster
kubectl apply -k k8s/overlays/dev
```

### Test Staging Configuration
```bash
kubectl kustomize k8s/overlays/staging
kubectl apply -k k8s/overlays/staging
```

### Test Production Configuration
```bash
kubectl kustomize k8s/overlays/prod
kubectl apply -k k8s/overlays/prod
```

## 🛠️ Manual Build & Deploy

### Using Enhanced Scripts

**Build for environment**:
```bash
# Dev
./build-cicd.sh dev v0.0.0-alpha

# Staging
./build-cicd.sh staging v0.0.0-beta

# Production
./build-cicd.sh prod v1.0.0
```

**Deploy to environment**:
```bash
# Dev
./deploy-cicd.sh dev

# Staging
./deploy-cicd.sh staging

# Production
./deploy-cicd.sh prod
```

## 🔐 Required GitHub Secrets

Configure these in GitHub Repository Settings → Secrets and variables → Actions:

- `AWS_ACCESS_KEY_ID` - AWS access key for ECR and EKS
- `AWS_SECRET_ACCESS_KEY` - AWS secret key
- `AWS_REGION` (optional) - Defaults to `us-east-1`
- `EKS_CLUSTER_NAME` (optional) - Defaults to `eks-devops03-sb-01`

## 🎯 Semantic Versioning Strategy

### Dev Environment
- Format: `v0.0.0-alpha-{short-sha}`
- Example: `v0.0.0-alpha-a1b2c3d`
- Auto-generated from git commit SHA

### Staging Environment
- Format: `v0.0.0-beta-{short-sha}`
- Example: `v0.0.0-beta-x9y8z7w`
- Auto-generated from git commit SHA

### Production Environment
- Format: `v{major}.{minor}.{patch}`
- Example: `v1.2.3`
- Created via git tags or manual input

## 📊 Monitoring Deployments

### View Deployment Status
```bash
# Dev
kubectl get all -n dev -l app=decision-api

# Staging
kubectl get all -n staging -l app=decision-api

# Production
kubectl get all -n prod -l app=decision-api
```

### View Logs
```bash
# Dev
kubectl logs -f deployment/dev-decision-api -n dev

# Staging
kubectl logs -f deployment/staging-decision-api -n staging

# Production
kubectl logs -f deployment/prod-decision-api -n prod
```

### Port Forward for Testing
```bash
# Dev
kubectl port-forward service/dev-decision-api 8003:8003 -n dev

# Staging
kubectl port-forward service/staging-decision-api 8003:8003 -n staging

# Production
kubectl port-forward service/prod-decision-api 8003:8003 -n prod
```

## 🔄 Rollback Procedures

### Using kubectl
```bash
# View rollout history
kubectl rollout history deployment/prod-decision-api -n prod

# Rollback to previous version
kubectl rollout undo deployment/prod-decision-api -n prod

# Rollback to specific revision
kubectl rollout undo deployment/prod-decision-api -n prod --to-revision=2
```

### Re-deploy Previous Image
```bash
# Update kustomization with previous tag
cd k8s/overlays/prod
kustomize edit set image 787673060237.dkr.ecr.us-east-1.amazonaws.com/poc/security:v1.0.0
kubectl apply -k k8s/overlays/prod
```

## 📝 Environment-Specific Customization

### Update Environment Variables

Edit the respective kustomization.yaml:
- Dev: `k8s/overlays/dev/kustomization.yaml`
- Staging: `k8s/overlays/staging/kustomization.yaml`
- Production: `k8s/overlays/prod/kustomization.yaml`

Example - Change OPA URL for dev:
```yaml
patches:
  - patch: |-
      - op: replace
        path: /spec/template/spec/containers/0/env
        value:
          - name: OPA_URL
            value: "http://opa-new.opa.svc.cluster.local:8181"
          # ... other env vars
```

### Change Replica Count
```yaml
replicas:
  - name: decision-api
    count: 5  # Increase replicas
```

### Update Resource Limits
```yaml
patches:
  - patch: |-
      - op: replace
        path: /spec/template/spec/containers/0/resources
        value:
          requests:
            memory: "1Gi"
            cpu: "1000m"
          limits:
            memory: "2Gi"
            cpu: "2000m"
```

## 🎬 Promotion Strategy

### Dev → Staging
```bash
git checkout staging
git merge dev
git push origin staging
# GitHub Actions automatically deploys to staging
```

### Staging → Production
```bash
git checkout main
git merge staging
git tag v1.0.0
git push origin main
git push origin v1.0.0
# Requires manual approval in GitHub Actions
```

## ✅ Pre-requisites Checklist

- [ ] GitHub repository created
- [ ] GitHub Secrets configured (AWS credentials)
- [ ] EKS cluster accessible (`eks-devops03-sb-01`)
- [ ] Namespaces created in EKS (`dev`, `staging`, `prod`)
- [ ] OPA services running in each environment
- [ ] Keycloak realms configured (`riai-poc-dev`, `riai-poc-staging`, `riai-poc`)
- [ ] ECR repository exists (`poc/security`)
- [ ] Branches created (`dev`, `staging`, `main`)

## 🚨 Troubleshooting

### Deployment Fails
```bash
# Check deployment events
kubectl describe deployment prod-decision-api -n prod

# Check pod logs
kubectl logs -l app=decision-api -n prod --tail=100
```

### Image Pull Errors
- Verify ECR repository exists
- Check AWS credentials in GitHub Secrets
- Verify image tag exists in ECR

### OPA Connection Issues
- Verify OPA service is running in the namespace
- Check OPA URL in kustomization
- Test from pod: `kubectl exec -it <pod-name> -n <namespace> -- curl http://opa-<env>.opa.svc.cluster.local:8181/health`

### Keycloak Issues
- Verify Keycloak realm exists
- Check network connectivity from pods
- Verify realm name in environment config

## 📚 Additional Resources

- [Kustomize Documentation](https://kustomize.io/)
- [GitHub Actions Documentation](https://docs.github.com/en/actions)
- [kubectl Reference](https://kubernetes.io/docs/reference/kubectl/)
- [EKS Best Practices](https://aws.github.io/aws-eks-best-practices/)
