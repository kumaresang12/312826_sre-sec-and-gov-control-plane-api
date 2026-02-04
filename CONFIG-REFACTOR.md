# Configuration Refactoring - Summary

## What Changed?

The application has been refactored to eliminate external config file dependencies and use environment variables instead. This makes it more suitable for containerized deployments.

## Changes Made

### 1. New Config Module
- **File**: `app/config.py`
- Configuration is now defined in code with environment variable overrides
- No more `config.json` or `jwt-mapper.json` file loading
- All settings can be configured via environment variables

### 2. Updated Files
- `app/main.py` - Now imports from `app.config` instead of `config.loadConfig`
- `service/authorizationService.py` - Updated to use new config module
- `data/opaAdapter.py` - Updated to use new config module

### 3. Simplified Dockerfile
- Only copies necessary application directories
- No need to copy config files
- Smaller, cleaner builds

### 4. Updated Kubernetes Deployment
- **Removed**: ConfigMap resource
- **Updated**: Uses environment variables for all configuration
- **Benefit**: Easier to modify settings without rebuilding

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `LOG_LEVEL` | `INFO` | Application log level |
| `KEYCLOAK_URL` | `https://reinventionai-sandbox.accenture.com/keycloak` | Keycloak server URL |
| `KEYCLOAK_REALM` | `riai-poc` | Keycloak realm name |
| `OPA_URL` | `http://opa.opa.svc.cluster.local:8181` | OPA server URL |
| `OPA_AUTHZ_POLICY` | `/v1/data/authz/v1/decision/decision` | OPA authorization policy path |
| `OPA_POLICY_VERSION` | `v1.0.0` | Policy version identifier |
| `CORS_ORIGINS` | `["http://localhost:3000", "http://127.0.0.1:3000"]` | Allowed CORS origins (JSON array) |
| `ENABLE_SECURITY_HEADERS` | `true` | Enable/disable security headers |

## Benefits

✅ **No Module Import Errors** - All config is part of the application package  
✅ **Environment-based Configuration** - Standard 12-factor app pattern  
✅ **Easier Testing** - Can override config with env vars  
✅ **Simpler Deployment** - No ConfigMap management needed  
✅ **Faster Builds** - Fewer files to copy and process  

## OPA Configuration Note

The OPA URL is now set to use the cluster service DNS:
```
http://opa.opa.svc.cluster.local:8181
```

This means your pods will connect directly to the OPA service in the cluster. **You no longer need port-forwarding** for the application to work.

If you still want to test locally with port-forwarding, you can:
1. Set `OPA_URL=http://localhost:8181` in your environment
2. Run the app locally: `uvicorn app.main:app --port 8003`
3. Use your port-forward: `kubectl port-forward service/opa 8181:8181 -n opa`

## Next Steps

1. Rebuild the Docker image: `./build.sh`
2. Deploy to Kubernetes: `./deploy.sh`
3. Verify deployment: `./verify-deployment.sh`

The application should now start without any config loading errors!
