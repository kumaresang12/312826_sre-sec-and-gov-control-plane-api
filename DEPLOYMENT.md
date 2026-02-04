# Decision API - EKS Deployment Guide

## Prerequisites

- AWS CLI configured with appropriate credentials
- kubectl installed and configured
- WSL (Windows Subsystem for Linux) with Docker
- Access to EKS cluster: `eks-devops03-sb-01`
- ECR repository: `787673060237.dkr.ecr.us-east-1.amazonaws.com/poc/security`

## Quick Start

### 1. Ensure OPA Port Forwarding is Active

The application connects to OPA via `localhost:8181`. Keep this running in a separate terminal:

```bash
kubectl port-forward service/opa 8181:8181 -n opa
```

### 2. Build and Push Docker Image (from WSL)

```bash
# Make scripts executable
chmod +x build.sh deploy.sh

# Build with default 'latest' tag (no cache)
./build.sh

# Or build with specific tag
./build.sh v1.0.0
```

The build script will:
- Authenticate to ECR
- Build Docker image with `--no-cache` flag (clean build)
- Tag the image
- Push to ECR

### 3. Deploy to EKS

```bash
./deploy.sh
```

The deploy script will:
- Update kubeconfig for the EKS cluster
- Apply ConfigMap with configuration
- Apply Deployment (2 replicas)
- Apply Service (ClusterIP)
- Wait for rollout to complete
- Display deployment status

## Files Created

### Docker & Build
- `Dockerfile` - Multi-stage production-ready container
- `.dockerignore` - Excludes unnecessary files from build
- `build.sh` - WSL build script with no caching

### Kubernetes
- `k8s-deployment.yaml` - Deployment + ConfigMap
- `k8s-service.yaml` - Service definition
- `deploy.sh` - WSL deployment script

## Configuration

### Application Settings

Configuration is managed via ConfigMap in `k8s-deployment.yaml`:

- **Keycloak**: `https://reinventionai-sandbox.accenture.com/keycloak`
- **OPA**: `http://localhost:8181` (via port-forward)
- **Log Level**: `INFO` (change in ConfigMap)

### Resource Limits

```yaml
requests:
  memory: "256Mi"
  cpu: "250m"
limits:
  memory: "512Mi"
  cpu: "500m"
```

### Health Checks

- **Liveness**: `/v1/policies/health` every 10s
- **Readiness**: `/v1/policies/health` every 5s

## Important Notes

### OPA Connection

⚠️ **CRITICAL**: The application expects OPA at `http://localhost:8181`

Since you're using port-forwarding, ensure:
1. Port-forward is running BEFORE deploying
2. Keep it active while the application runs
3. If OPA is in the same cluster, consider updating config to use service DNS instead

**Alternative (if OPA is in cluster)**:
```json
"opa": {
  "url": "http://opa.opa.svc.cluster.local:8181",
  ...
}
```

### Keycloak JWT Verification

The application fetches Keycloak's public key at startup from:
```
https://reinventionai-sandbox.accenture.com/keycloak/realms/riai-poc
```

Ensure the cluster has outbound internet access for this.

## Useful Commands

### View Logs
```bash
kubectl logs -f deployment/decision-api -n default
```

### Get Pods
```bash
kubectl get pods -l app=decision-api -n default
```

### Port Forward to Test Locally
```bash
kubectl port-forward service/decision-api 8003:8003 -n default
```

### Restart Deployment
```bash
kubectl rollout restart deployment/decision-api -n default
```

### Update Image
```bash
# After building new image
kubectl set image deployment/decision-api decision-api=787673060237.dkr.ecr.us-east-1.amazonaws.com/poc/security:v1.0.1 -n default
```

### Scale Replicas
```bash
kubectl scale deployment/decision-api --replicas=3 -n default
```

## Troubleshooting

### Pod Not Starting

```bash
# Check pod status
kubectl describe pod <pod-name> -n default

# Check logs
kubectl logs <pod-name> -n default
```

Common issues:
- Image pull errors: Check ECR authentication
- Health check failures: Check OPA connectivity
- Config errors: Verify ConfigMap is applied

### OPA Connection Issues

1. Verify OPA is running:
   ```bash
   kubectl get pods -n opa
   ```

2. Test OPA connectivity:
   ```bash
   curl http://localhost:8181/health
   ```

3. Check port-forward is active

### Keycloak Connection Issues

1. Test from within pod:
   ```bash
   kubectl exec -it <pod-name> -n default -- curl https://reinventionai-sandbox.accenture.com/keycloak/realms/riai-poc
   ```

2. Check network policies allowing outbound traffic

## Testing the Deployment

```bash
# Port forward the service
kubectl port-forward service/decision-api 8003:8003 -n default

# Test health endpoint
curl http://localhost:8003/v1/policies/health

# Test authorization (requires valid JWT)
curl -X POST "http://localhost:8003/v1/policies/decide" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "data": {
      "api": {
        "uri": "/api/v1/users/12345",
        "verb": "GET"
      }
    }
  }'
```

## Security Considerations

1. **Non-root User**: Container runs as `appuser` (UID 1000)
2. **Security Headers**: Enabled via middleware
3. **Resource Limits**: Prevents resource exhaustion
4. **Read-only Config**: ConfigMap mounted as read-only
5. **Image Pull Policy**: Always pulls latest image

## Clean Build Process

The `build.sh` script uses `--no-cache` flag to ensure:
- No cached layers are used
- Fresh installation of all dependencies
- Clean build every time
- Consistent reproducible builds

## Production Recommendations

1. **Use specific image tags** instead of `latest`
2. **Set up OPA as a service** in the cluster (avoid port-forward)
3. **Use Secrets** for sensitive data instead of ConfigMap
4. **Configure HPA** (Horizontal Pod Autoscaler) for auto-scaling
5. **Set up monitoring** with Prometheus/Grafana
6. **Configure Ingress** for external access
7. **Implement network policies** for pod-to-pod communication
