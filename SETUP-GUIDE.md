# Decision API - Quick Setup Guide

## ✅ CI/CD Multi-Environment Setup Complete!

Your project now supports automated deployments to **Dev**, **Staging**, and **Production** environments using GitHub Actions and Kustomize.

## 🎯 What Was Created

### Kustomize Structure
```
k8s/
├── base/                    # Base Kubernetes manifests
│   ├── deployment.yaml
│   ├── service.yaml
│   └── kustomization.yaml
└── overlays/               # Environment-specific overlays
    ├── dev/
    ├── staging/
    └── prod/
```

### GitHub Actions Workflows
- `.github/workflows/deploy-dev.yml` - Auto-deploy on push to `dev`
- `.github/workflows/deploy-staging.yml` - Auto-deploy on push to `staging`
- `.github/workflows/deploy-prod.yml` - Deploy to `main` (requires approval)

### Enhanced Scripts
- `build-cicd.sh` - Build for specific environments
- `deploy-cicd.sh` - Deploy using Kustomize overlays

## 🚀 Quick Start

### 1. Configure GitHub Secrets

Go to your GitHub repository → Settings → Secrets → Actions, and add:

- `AWS_ACCESS_KEY_ID`
- `AWS_SECRET_ACCESS_KEY`

### 2. Create Branches

```bash
# Create dev branch
git checkout -b dev
git push origin dev

# Create staging branch
git checkout -b staging
git push origin staging

# Main branch already exists
```

### 3. Create Namespaces in EKS

```bash
kubectl create namespace dev
kubectl create namespace staging
kubectl create namespace prod
```

### 4. Deploy!

**Option A: Automatic (Push to branch)**
```bash
git checkout dev
git add .
git commit -m "Initial deployment"
git push origin dev
# GitHub Actions automatically deploys to dev environment
```

**Option B: Manual (Using scripts)**
```bash
./build-cicd.sh dev v0.0.0-alpha
./deploy-cicd.sh dev
```

## 📊 Environment Summary

| Environment | Branch | Namespace | Replicas | Version Format | Approval |
|------------|--------|-----------|----------|----------------|----------|
| Dev | `dev` | `dev` | 1 | `v0.0.0-alpha-{sha}` | No |
| Staging | `staging` | `staging` | 2 | `v0.0.0-beta-{sha}` | No |
| Production | `main` | `prod` | 3 | `v1.0.0` | **Yes** |

## 🔍 Verify Deployment

```bash
# Check dev
kubectl get all -n dev -l app=decision-api

# Check staging
kubectl get all -n staging -l app=decision-api

# Check production
kubectl get all -n prod -l app=decision-api
```

## 📚 Documentation

See [CICD-DEPLOYMENT.md](CICD-DEPLOYMENT.md) for complete documentation including:
- Detailed environment configurations
- Rollback procedures
- Troubleshooting guide
- Customization options

## 🎬 Promotion Flow

```
dev branch → Dev Environment (auto)
    ↓
staging branch → Staging Environment (auto)
    ↓
main branch + tag → Production (manual approval required)
```

## ⚙️ Customize Environments

Edit environment-specific settings in:
- `k8s/overlays/dev/kustomization.yaml`
- `k8s/overlays/staging/kustomization.yaml`
- `k8s/overlays/prod/kustomization.yaml`

## 🎉 You're All Set!

Your multi-environment CI/CD pipeline is ready. Push to any branch to trigger automatic deployments!

For detailed information, see [CICD-DEPLOYMENT.md](CICD-DEPLOYMENT.md).
