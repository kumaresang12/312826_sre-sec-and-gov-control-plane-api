# Authorization Decision API

A JWT-based authorization API that evaluates access decisions using configurable claims mapping and OPA policies.

## Features

- **JWT Claims Mapping**: Configurable mapping of JWT claims to OPA request input
- **OPA Policy Evaluation**: Authorization decisions via Open Policy Agent
- **Health Monitoring**: Service health check with dependency status
- **Security Headers**: Optional response security headers middleware
- **Evidence Pack Streaming**: Stream evidence pack ZIP files to AWS S3 for compliance audits

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run the service
uvicorn app.main:app --reload --port 8003
```

## API Endpoints

### Documentation
- `GET /docs` - Swagger UI backed by the OpenAPI spec
- `GET /openapi.yaml` - Raw OpenAPI spec file (`api-spec.yaml`)

### Authorization
- `POST /v1/policies/decide` - Evaluate authorization decision
- `GET /v1/policies/health` - Health check for authorization service

### Authorization Examples

**Evaluate Authorization Decision**
```bash
curl -X POST "http://localhost:8003/v1/policies/decide" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "x-trace-id: 550e8400-e29b-41d4-a716-446655440000" \
  -H "x-request-id: 7c9e6679-7425-40de-944b-e07fc1f90ae7" \
  -d '{
    "data": {
      "api": {
        "uri": "/api/v1/users/12345",
        "verb": "GET"
      }
    }
  }'
```

**Evaluate Authorization Decision — with `access_context`**

Optional fine-grained RBAC. `category` and `action` are always required. Role handling depends on category: non-workspace requires `role` (string); `workspaces` category requires `roles` (array) and `id`.

**Non-workspace category example:**
```bash
curl -X POST "http://localhost:8003/v1/policies/decide" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "x-trace-id: 550e8400-e29b-41d4-a716-446655440000" \
  -H "x-request-id: 7c9e6679-7425-40de-944b-e07fc1f90ae7" \
  -d '{
    "data": {
      "api": {
        "uri": "/api/v1/canvas/projects/prj-1234",
        "verb": "GET"
      },
      "access_context": {
        "category": "project",
        "action": "project.metadata.view",
        "role": "owner"
      }
    }
  }'
```

**Workspace category example:**
```bash
curl -X POST "http://localhost:8003/v1/policies/decide" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "x-trace-id: 550e8400-e29b-41d4-a716-446655440000" \
  -H "x-request-id: 7c9e6679-7425-40de-944b-e07fc1f90ae7" \
  -d '{
    "data": {
      "api": {
        "uri": "/api/v1/canvas/projects/prj-1234",
        "verb": "DELETE"
      },
      "access_context": {
        "category": "workspaces",
        "id": "workspace_finance",
        "action": "workspace.projects.delete",
        "roles": ["admin"]
      }
    }
  }'
```

| Field | Type | Required | Description |
|---|---|---|---|
| `category` | string (max 100) | Yes (when `access_context` present) | Resource category (e.g. `project`, `workspaces`) |
| `action` | string (max 100) | Yes (when `access_context` present) | Action being performed (e.g. `project.metadata.view`) |
| `role` | string (max 100) | Non-workspace categories | Role the caller holds (e.g. `owner`, `viewer`). Not forwarded to OPA for `workspaces` category. |
| `roles` | string[] (each max 100) | `workspaces` category | Roles the caller holds. Required when `category` is `workspaces`. |
| `id` | string (max 100) | `workspaces` category | Workspace instance identifier. Required when `category` is `workspaces`. Not forwarded to OPA for other categories. |

> `access_context` is **optional** — omitting it is fully backwards compatible. If provided, OPA evaluates it against `data.data.v1.tenants[tenant_id].product_rules[product].access_context[category]`.

**Health Check**
```bash
curl "http://localhost:8003/v1/policies/health"
```

## Configuration

### JWT Mapper Settings
- `config/jwt-mapper.json`: Configurable JWT claims mapping
  - `claimMappings`: Maps JWT claims to OPA input fields
  - `requiredClaims`: List of required JWT claims for authorization

### OPA Settings
- `url`: OPA server URL for policy enforcement
- `authzPolicy`: Authorization policy path
- `policyVersion`: Policy version identifier

### Keycloak Settings
- `url`: Keycloak server URL
- `realm`: Keycloak realm name

## Local AWS Setup

Before running features that interact with AWS (e.g. S3 evidence pack streaming), ensure your local AWS credentials and config are refreshed and correctly set.

> **Reminder:** Update the bucket name and region in your config as needed for your target environment.
> Check `app/config.py` (or the relevant config file) for the `aws.s3.bucket` and `aws.s3.region` values and confirm they match your intended environment before running locally.

### 1. Re-login / Refresh Credentials

#### WSL / Bash
```bash
# Re-login to refresh your SSO session
aws login --profile my-profile

# Export fresh credentials into the current shell session
eval "$(aws configure export-credentials --profile my-profile --format env)"
```

#### PowerShell
```powershell
# Re-login to refresh your SSO session
aws login --profile my-profile

# Export fresh credentials into the current PowerShell session
aws configure export-credentials --profile my-profile --format powershell | Invoke-Expression
```

---

### 2. Set AWS Profile for the Session

#### WSL / Bash
```bash
export AWS_PROFILE=my-profile
```

#### PowerShell
```powershell
$env:AWS_PROFILE = "my-profile"
```

---

### 3. Verify AWS Environment Variables

Use these commands to confirm your credentials and profile are set correctly.

#### WSL / Bash
```bash
env | grep AWS_
```

#### PowerShell
```powershell
Get-ChildItem Env: | Where-Object { $_.Name -like "AWS_*" }
```

---

## Evidence Pack Streaming

This service includes functionality for streaming evidence pack ZIP files to AWS S3. Evidence packs contain compliance audit data organized by control sets and control IDs.

**Supported Formats:**
- **CSV**: Audit log exports for compliance verification
- **JSON**: Machine-readable evidence for integration with external GRC tools  
- **PDF**: Customer-facing compliance reports and documentation

**Quick Example:**
```python
from app.config import get_config
from data.storage.s3 import S3StorageAdapter

config = get_config()
storage = S3StorageAdapter(config["aws"]["s3"])

# Upload CSV audit log
url = storage.zipUploadStreaming(
    pack_id="c8e6d9e4-d96c-4f11-95d0-366a3010d84c",
    file_path="control-AC-01/audit_events.csv",
    file_content=b"timestamp,user,action\n..."
)

# Upload JSON for GRC tools
url = storage.zipUploadStreaming(
    pack_id="c8e6d9e4-d96c-4f11-95d0-366a3010d84c",
    file_path="control-AC-01/evidence.json",
    file_content=b'{"type": "audit_event", "pattern": "policy.decision.made"}'
)

# Upload PDF compliance report
url = storage.zipUploadStreaming(
    pack_id="c8e6d9e4-d96c-4f11-95d0-366a3010d84c",
    file_path="control-AC-01/report.pdf",
    file_content=pdf_bytes
)
```

📖 **[Complete Evidence Pack Streaming Documentation](docs/evidence-pack-streaming.md)**

## Documentation

- [Evidence Pack Streaming Guide](docs/evidence-pack-streaming.md) - Complete guide for S3 streaming
- [Bruno Collection Local Testing](docs/bruno-collection-local-testing.md) - API testing guide
