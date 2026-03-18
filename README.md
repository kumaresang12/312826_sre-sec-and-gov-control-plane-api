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
    control_set_name="SOC",
    control_id="AC-01",
    file_name="audit_events.csv",
    file_content=b"timestamp,user,action\n..."
)

# Upload JSON for GRC tools
url = storage.zipUploadStreaming(
    pack_id="c8e6d9e4-d96c-4f11-95d0-366a3010d84c",
    control_set_name="SOC",
    control_id="AC-01",
    file_name="evidence.json",
    file_content=b'{"type": "audit_event", "pattern": "policy.decision.made"}'
)

# Upload PDF compliance report
url = storage.zipUploadStreaming(
    pack_id="c8e6d9e4-d96c-4f11-95d0-366a3010d84c",
    control_set_name="SOC",
    control_id="AC-01",
    file_name="report.pdf",
    file_content=pdf_bytes
)
```

📖 **[Complete Evidence Pack Streaming Documentation](docs/evidence-pack-streaming.md)**

## Documentation

- [Evidence Pack Streaming Guide](docs/evidence-pack-streaming.md) - Complete guide for S3 streaming
- [Bruno Collection Local Testing](docs/bruno-collection-local-testing.md) - API testing guide
