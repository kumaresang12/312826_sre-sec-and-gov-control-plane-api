# Pre-Deployment Checklist

## ✅ Files Created

### Docker & Build Files
- [x] `Dockerfile` - Production-ready container image
- [x] `.dockerignore` - Optimizes build by excluding unnecessary files
- [x] `build.sh` - WSL build script with `--no-cache` flag

### Kubernetes Files
- [x] `k8s-deployment.yaml` - Deployment + ConfigMap for app configuration
- [x] `k8s-service.yaml` - ClusterIP service definition
- [x] `deploy.sh` - WSL deployment script
- [x] `verify-deployment.sh` - Post-deployment verification

### Documentation
- [x] `DEPLOYMENT.md` - Comprehensive deployment guide

## ⚠️ Important Configuration Details

### OPA Connection
**Current Setup**: Port-forwarding to `localhost:8181`

```bash
# Keep this running during deployment
kubectl port-forward service/opa 8181:8181 -n opa
```

**Note**: Since pods use `localhost:8181` in config, and port-forward is on your local machine, you have two options:

#### Option 1: Network Access (Recommended for Production)
Update the OPA URL in `k8s-deployment.yaml` ConfigMap:
```json
"opa": {
  "url": "http://opa.opa.svc.cluster.local:8181",
  ...
}
```

#### Option 2: Keep Port-Forward (For Testing)
If you want to test with port-forward from your machine:
1. Deploy the app
2. Port-forward the decision-api service to your machine
3. Access it locally
4. The app won't work inside the cluster without proper OPA service URL

**ACTION REQUIRED**: Decide which approach you want before deploying.

### ECR Configuration
- Registry: `787673060237.dkr.ecr.us-east-1.amazonaws.com`
- Repository: `poc/security`
- Region: `us-east-1`

### EKS Configuration
- Cluster: `eks-devops03-sb-01`
- Namespace: `default`
- Service Type: `ClusterIP` (internal only)

## 🔍 Code Review Summary

### ✅ Code Quality Checks
- [x] JWT verification properly configured
- [x] Health check endpoint implemented
- [x] Error handling in place
- [x] Logging configured
- [x] OPA adapter properly handles errors
- [x] Configuration loading works correctly

### ✅ Security Checks
- [x] Non-root user in container (UID 1000)
- [x] Security headers middleware enabled
- [x] JWT token verification required
- [x] Resource limits defined
- [x] Health checks configured
- [x] Config mounted as read-only

### ✅ Docker Best Practices
- [x] Multi-stage approach (base + app)
- [x] `.dockerignore` excludes unnecessary files
- [x] No cache flag in build script
- [x] Health check defined
- [x] Proper working directory
- [x] Dependencies installed before code copy

### ✅ Kubernetes Best Practices
- [x] Resource requests and limits set
- [x] Liveness and readiness probes configured
- [x] Configuration via ConfigMap
- [x] Labels for service selection
- [x] Replica count set (2 pods)
- [x] Namespace specified

## 📋 Pre-Deployment Steps

### 1. Check Prerequisites
```bash
# From WSL terminal
which aws
which kubectl
which docker

# Verify AWS credentials
aws sts get-caller-identity

# Verify kubectl access
kubectl cluster-info
```

### 2. Verify OPA is Running
```bash
kubectl get pods -n opa
kubectl get service opa -n opa
```

### 3. Decide on OPA Connection Method
- [ ] Update ConfigMap in `k8s-deployment.yaml` if using cluster service
- [ ] Or keep current config if using port-forward for testing

### 4. Review Configuration
- [ ] Check Keycloak URL in ConfigMap
- [ ] Verify CORS origins if needed
- [ ] Adjust resource limits if necessary
- [ ] Review log level (currently INFO)

## 🚀 Deployment Steps

### Step 1: Make Scripts Executable
```bash
cd /mnt/c/Users/harry.m.reynoso/Desktop/ReinventionAIPOC_Security/decision-api-poc-deployment
chmod +x build.sh deploy.sh verify-deployment.sh
```

### Step 2: Build Docker Image
```bash
./build.sh
# or with tag
./build.sh v1.0.0
```

### Step 3: Deploy to EKS
```bash
./deploy.sh
```

### Step 4: Verify Deployment
```bash
./verify-deployment.sh
```

### Step 5: Test the Application
```bash
# Port forward to access locally
kubectl port-forward service/decision-api 8003:8003 -n default

# In another terminal, test health endpoint
curl http://localhost:8003/v1/policies/health
```

## 🐛 Known Issues & Considerations

### 1. OPA Localhost Issue
**Issue**: Pods cannot access `localhost:8181` from within the cluster.

**Solution**: Update ConfigMap to use OPA service DNS:
```json
"url": "http://opa.opa.svc.cluster.local:8181"
```

### 2. Keycloak Public Key Fetch
**Requirement**: Pods need outbound internet access to fetch Keycloak's public key.

**Check**: Ensure cluster security groups allow HTTPS egress.

### 3. Image Pull Authentication
**First Time**: ECR authentication expires after 12 hours.

**Solution**: Re-authenticate before building:
```bash
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 787673060237.dkr.ecr.us-east-1.amazonaws.com
```

## 📊 Expected Results

### Successful Deployment
- 2 pods running with status `Running`
- Both pods showing `READY 1/1`
- Service created with ClusterIP
- Health check returns `{"status": "healthy"}`

### Logs Should Show
```
INFO: Started server process
INFO: Waiting for application startup.
INFO: Application startup complete.
INFO: Uvicorn running on http://0.0.0.0:8003
```

## 🔧 Troubleshooting Commands

```bash
# Check pod status
kubectl get pods -l app=decision-api -n default

# View logs
kubectl logs -f deployment/decision-api -n default

# Describe pod for events
kubectl describe pod -l app=decision-api -n default

# Check if ConfigMap is applied
kubectl get configmap decision-api-config -n default -o yaml

# Restart deployment
kubectl rollout restart deployment/decision-api -n default

# Check OPA connectivity from pod
kubectl exec -it <pod-name> -n default -- curl http://localhost:8181/health
```

## ✅ Final Checklist

Before running build and deploy:
- [ ] WSL with Docker is working
- [ ] AWS CLI configured and authenticated
- [ ] kubectl connected to EKS cluster
- [ ] OPA service is running in the cluster
- [ ] Decided on OPA connection method (update config if needed)
- [ ] Scripts have execute permissions
- [ ] Reviewed and understood the deployment process

After deployment:
- [ ] Pods are running
- [ ] Health check passes
- [ ] Logs show no errors
- [ ] Can access service via port-forward
- [ ] Authorization endpoint works with valid JWT

## 📞 Quick Reference

**Build**: `./build.sh [tag]`  
**Deploy**: `./deploy.sh`  
**Verify**: `./verify-deployment.sh`  
**Logs**: `kubectl logs -f deployment/decision-api -n default`  
**Scale**: `kubectl scale deployment/decision-api --replicas=3 -n default`  
**Update**: After new build, deployment will auto-update with `imagePullPolicy: Always`
